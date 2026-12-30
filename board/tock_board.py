"""Run TOCK from the Tiny Tapeout demo board (MicroPython on its RP2350).

Copy this file and the .json images from make_image.py to the board, then:

    from tock_board import Tock, select_tock
    select_tock()                # pick TOCK on the chip, 60 MHz clock, reset
    t = Tock()
    t.load("uart_tx.json")       # program and settings into engine 0, read back and compared
    t.start(0)
    t.put(0, 0x55)               # one byte leaves uo[4]

Pin numbers are the RP2350 pins of demo board v3: ui[0] SCK, ui[1] MOSI, ui[2] CSn, uo[7] MISO.
Host port: docs/isa.md section 6.
"""
import json
import time

from machine import Pin, SoftSPI

CTRL, STATUS, ERR, ID = 0x00, 0x01, 0x02, 0x04
ENG = (0x20, 0x40)                          # first register of each engine; TX and RX FIFO
FSTAT, FAULT_AT, FAULT_CTL = 0x01, 0x16, 0x17
LATE, FLIP, MUTE, STOP = 0, 1, 2, 3         # fault kinds, isa.md section 4b


def select_tock(clock_hz=60000000):
    from ttboard.demoboard import DemoBoard
    tt = DemoBoard.get()
    if not tt.shuttle.tt_um_khushsj30_tock.enable():
        raise OSError("the SDK did not select TOCK")
    tt.clock_project_PWM(clock_hz)
    tt.reset_project(True)
    time.sleep_ms(1)
    tt.reset_project(False)
    return tt


class Tock:
    def __init__(self, sck=17, mosi=18, cs=19, miso=40, baudrate=1000000):
        self.cs = Pin(cs, Pin.OUT, value=1)
        self.spi = SoftSPI(baudrate=baudrate, polarity=0, phase=0, sck=Pin(sck), mosi=Pin(mosi), miso=Pin(miso))
        chip = self.read(ID)[0]
        if chip != 0x70C0:
            raise OSError("no TOCK: ID reads 0x%04x, not 0x70c0" % chip)

    # -- registers ------------------------------------------------------------------------------
    def write(self, addr, *words):
        """Write words to addr, addr + 1, ..."""
        frame = bytearray([0x80, addr])
        for w in words:
            frame += bytes([w >> 8, w & 0xFF])
        self.cs(0)
        self.spi.write(frame)
        self.cs(1)

    def read(self, addr, n=1):
        """Read n words from addr on. Reading a FIFO address removes a word."""
        self.cs(0)
        self.spi.write(bytes([0, addr]))
        b = self.spi.read(2 * n)
        self.cs(1)
        return [b[i] << 8 | b[i + 1] for i in range(0, 2 * n, 2)]

    # -- programs -------------------------------------------------------------------------------
    def _running(self):
        return self.read(STATUS)[0] & 3

    def load(self, path):
        """Load an image. Its engine stops and stays stopped; the other one keeps running."""
        with open(path) as f:
            image = json.load(f)
        e = image["engine"]
        self.write(CTRL, self._running() & ~(1 << e))
        for addr, words in image["writes"]:
            self.write(addr, *words)
        for addr, words in image["writes"]:
            if self.read(addr, len(words)) != words:
                raise OSError("read back differs at 0x%02x" % addr)
        self.write(CTRL, self._running() | 4 << e)        # restart: PC 0, FIFOs and fault slot empty
        return e

    # A STOP fault clears an engine's run bit by itself. load(), start() and stop() read the run bits and write
    # both back, so one that lands in between starts the stopped engine again. With a STOP fault armed, start both
    # engines in one call, start(0, 1), and then use none of the three until the fault has been checked.
    def start(self, *engines):
        self.write(CTRL, self._running() | sum(1 << e for e in engines))

    def stop(self, e):
        self.write(CTRL, self._running() & ~(1 << e))

    def fault(self, e, pc, skip=0, kind=FLIP, arg=0):
        """Break one instruction once: the one at pc, after it ran `skip` times. Call before start()."""
        self.write(ENG[e] + FAULT_AT, skip << 8 | pc)
        self.write(ENG[e] + FAULT_CTL, arg << 8 | 0x80 | kind)

    # -- data -----------------------------------------------------------------------------------
    def put(self, e, word, timeout_ms=100):
        """Send one word to the engine; waits while its FIFO is full."""
        end = time.ticks_add(time.ticks_ms(), timeout_ms)
        while self.read(ENG[e] + FSTAT)[0] & 7 == 4:
            if time.ticks_diff(end, time.ticks_ms()) < 0:
                raise OSError("engine %d takes no data" % e)
        self.write(ENG[e], word)

    def get(self, e):
        """One word from the engine, or None if there is none."""
        if self.read(ENG[e] + FSTAT)[0] >> 3 & 7:
            return self.read(ENG[e])[0]
        return None

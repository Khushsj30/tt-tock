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
CAP_CTRL, CAP_MASK, CAP_DT, CAP_PINS = 0x08, 0x09, 0x0A, 0x0B
ENG = (0x20, 0x40)                          # first register of each engine; TX and RX FIFO
FSTAT, FAULT_AT, FAULT_CTL = 0x01, 0x16, 0x17
LATE, FLIP, MUTE, STOP = 0, 1, 2, 3         # fault kinds, isa.md section 4b
SCK, MOSI, CS, MISO = 17, 18, 19, 40        # RP2350 pins, demo board v3


def select_tock(clock_hz=60000000):
    from ttboard.demoboard import DemoBoard
    tt = DemoBoard.get()
    if not tt.shuttle.tt_um_khushsj30_tock.enable():
        raise OSError("the SDK did not select TOCK")
    Pin(CS, Pin.OUT, value=1)               # isa.md 6.5: CSn high and SCK low while the reset ends
    Pin(SCK, Pin.OUT, value=0)
    tt.clock_project_PWM(clock_hz)
    tt.reset_project(True)
    time.sleep_ms(1)
    tt.reset_project(False)
    return tt


def run_bits(*engines):
    """The CTRL bits of the engines: 1 for engine 0, 2 for engine 1."""
    bits = 0
    for e in engines:
        if e not in (0, 1):
            raise ValueError("no engine %r: use 0 or 1" % (e,))
        bits |= 1 << e
    return bits


def base(e):
    return ENG[run_bits(e) - 1]


class Tock:
    def __init__(self, sck=SCK, mosi=MOSI, cs=CS, miso=MISO, baudrate=1000000):
        self.cs = Pin(cs, Pin.OUT, value=1)
        self.spi = SoftSPI(baudrate=baudrate, polarity=0, phase=0, sck=Pin(sck), mosi=Pin(mosi), miso=Pin(miso))
        chip = self.read(ID)[0]
        if chip != 0x70C0:
            raise OSError("no TOCK: ID reads 0x%04x, not 0x70c0" % chip)

    # -- registers ------------------------------------------------------------------------------
    def write(self, addr, *words):
        """Write words to addr, addr + 1, ... A write past 0xFF would go on at CTRL, so it is refused."""
        if addr < 0 or addr + len(words) > 0x100:
            raise ValueError("no such registers: 0x%02x, %d words" % (addr, len(words)))
        frame = bytearray([0x80, addr])
        for w in words:
            frame += bytes([w >> 8, w & 0xFF])
        self.cs(0)
        try:
            self.spi.write(frame)
        finally:
            self.cs(1)                      # also after an error or Ctrl-C, or the next frame is misread

    def read(self, addr, n=1):
        """Read n words from addr on. Reading a FIFO address removes a word.

        The chip always fetches the word after the last one too (isa.md 6.2). Reads that would remove a
        word nobody sees are refused."""
        fetched = addr + n
        if n < 1 or addr < 0 or fetched > 0x100:
            raise ValueError("no such registers: 0x%02x, %d words" % (addr, n))
        if any(addr < fifo <= fetched for fifo in ENG):
            raise ValueError("this read would run into an RX FIFO")
        if addr < CAP_DT and fetched >= CAP_PINS or addr == CAP_DT and n < 2:
            raise ValueError("this read would remove a capture record: use record()")
        self.cs(0)
        try:
            self.spi.write(bytes([0, addr]))
            b = self.spi.read(2 * n)
        finally:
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
        self.write(CTRL, self._running() & ~run_bits(e))
        for addr, words in image["writes"]:
            self.write(addr, *words)
        for addr, words in image["writes"]:
            if self.read(addr, len(words)) != words:
                raise OSError("read back differs at 0x%02x" % addr)
        self.write(CTRL, self._running() | run_bits(e) << 2)   # restart: PC 0, FIFOs and fault slot empty
        return e

    # A STOP fault clears an engine's run bit by itself. load(), start(), stop() and release() read the run bits and write
    # both back, so one that lands in between starts the stopped engine again. With a STOP fault armed, start both
    # engines in one call, start(0, 1), and then use none of the four until the fault has been checked.
    def start(self, *engines):
        self.write(CTRL, self._running() | run_bits(*engines))

    def stop(self, e):
        """Freeze the engine. Its pins stay as they are: a line that it holds low stays low."""
        self.write(CTRL, self._running() & ~run_bits(e))

    def release(self, e):
        """Stop and restart: lets go of the engine's uio pins. Its uo pins go to 0.

        Program and settings stay. Words in its FIFOs and an armed fault are gone."""
        self.write(CTRL, self._running() & ~run_bits(e) | run_bits(e) << 2)

    def fault(self, e, pc, skip=0, kind=FLIP, arg=0):
        """Break one instruction once: the one at pc, after it ran `skip` times. Call before start()."""
        if not (0 <= pc < 64 and 0 <= skip < 256 and 0 <= kind < 4 and 0 <= arg < 256):
            raise ValueError("fault out of range: pc 0-63, skip 0-255, kind 0-3, arg 0-255")
        self.write(base(e) + FAULT_AT, skip << 8 | pc)
        self.write(base(e) + FAULT_CTL, arg << 8 | 0x80 | kind)

    # -- data -----------------------------------------------------------------------------------
    def put(self, e, word, timeout_ms=100):
        """Send one word to the engine; waits while its FIFO is full."""
        fifo = base(e)
        end = time.ticks_add(time.ticks_ms(), timeout_ms)
        while self.read(fifo + FSTAT)[0] & 7 == 4:
            if time.ticks_diff(end, time.ticks_ms()) < 0:
                raise OSError("engine %d takes no data" % e)
        self.write(fifo, word)

    def get(self, e):
        """One word from the engine, or None if there is none."""
        if self.read(base(e) + FSTAT)[0] >> 3 & 7:
            return self.read(base(e))[0]
        return None

    def record(self):
        """The oldest record of the capture unit as [clks since the last one, pins and fault marks], or None."""
        if self.read(CAP_CTRL)[0] >> 8 & 31:
            return self.read(CAP_DT, 2)
        return None

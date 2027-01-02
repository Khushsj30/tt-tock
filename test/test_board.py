"""board/tock_board.py, the demo board's loader, unchanged, against the chip.

The loader runs as normal blocking Python in a thread. Its `machine` module is replaced: every
SoftSPI and Pin call moves the chip's pins, clock by clock, at 5 MHz SCK."""
import importlib
import json
import os
import sys
import time
import types

import cocotb
from cocotb.task import bridge, resume

import bench as B
from protocol_models import UartMonitor, UartSender

BOARD = os.path.join(B.ROOT, "board")
sys.path.insert(0, BOARD)
import make_image  # noqa: E402

HALF = 6                                              # clks per SCK half period
BIT = 1e12 / B.CLK_PS / 115200
BREAK = (0, False)                                    # uo[4] is low until the program drives it (docs/info.md)
PINS = {17: "sck", 18: "mosi", 19: "cs", 40: "miso"}  # RP2350 pin -> role, demo board v3


class Board:
    """The wires between the RP2350 and the chip, plus a UART on each side."""

    def __init__(self, dut):
        self.b = B.Bench(dut)
        self.level = {"sck": 0, "mosi": 0, "cs": 1}
        self.b._next_spi = lambda: (self.level["sck"], self.level["mosi"], self.level["cs"], False)
        self.uart, self.sender = UartMonitor(BIT), None

    async def clocks(self, n):
        for _ in range(n):
            self.b.ui_hi = (self.sender.step() if self.sender else 1) << 3
            await self.b.tick()
            self.uart.step(self.b.pads[0] >> 4 & 1)

    async def bit(self, v):
        self.level["mosi"] = v
        await self.clocks(HALF)
        self.level["sck"] = 1
        miso = self.b.dut.uo_out.value.to_unsigned() >> 7
        await self.clocks(HALF)
        self.level["sck"] = 0
        return miso


def fake_machine(board):
    class Pin:
        OUT = 1

        def __init__(self, n, mode=None, value=None):
            self.role = PINS[n]
            if value is not None:
                self(value)

        def __call__(self, v):
            board.level[self.role] = v
            wait(HALF)

    @resume
    async def wait(n):
        await board.clocks(n)

    @resume
    async def byte(v):
        out = 0
        for i in range(7, -1, -1):
            out = out << 1 | await board.bit(v >> i & 1)
        return out

    class SoftSPI:
        def __init__(self, baudrate, polarity, phase, sck, mosi, miso):
            assert (polarity, phase, sck.role, mosi.role, miso.role) == (0, 0, "sck", "mosi", "miso")

        def write(self, buf):
            for v in buf:
                byte(v)

        def read(self, n):
            return bytes(byte(0) for _ in range(n))

    m = types.ModuleType("machine")
    m.Pin, m.SoftSPI = Pin, SoftSPI
    return m


def loader(board):
    """tock_board.py as the board would import it."""
    sys.modules["machine"] = fake_machine(board)
    time.ticks_ms = lambda: board.b.cycle // 60000     # simulated time
    time.ticks_add, time.ticks_diff = lambda a, b: a + b, lambda a, b: a - b
    sys.modules.pop("tock_board", None)
    return importlib.import_module("tock_board")


def save(name, engine):
    path = os.path.join(B.ROOT, "test", "sim_build", f"{name}{engine}.json")
    with open(path, "w") as f:
        json.dump(make_image.image(name, engine), f)
    return path


async def run(dut, script):
    board = Board(dut)
    await board.b.start()
    await bridge(script)(board, loader(board))
    return board


@cocotb.test()
async def test_board_loader(dut):
    """Transmit on engine 0, then load a receiver into engine 1 while engine 0 is busy."""
    def script(board, tb):
        t = tb.Tock()
        assert t.load(save("uart_tx", 0)) == 0 and t.get(0) is None
        t.start(0)
        for v in b"TOCK":                             # leaves over the next 350 us
            t.put(0, v)
        t.load(save("uart_rx", 1))
        t.start(1)
        resume(board.clocks)(int(30 * BIT))
        board.sender = UartSender([0x00, 0xA5, 0xFF], BIT, 0)
        got = []
        while len(got) < 3:
            v = t.get(1)
            if v is not None:
                got.append(v >> 8)
        assert got == [0x00, 0xA5, 0xFF]
        assert t.read(tb.STATUS)[0] & 3 == 3 and t.read(tb.ERR) == [0]
        t.stop(0)
        assert t.read(tb.STATUS)[0] & 3 == 2
    board = await run(dut, script)
    assert board.uart.bytes == [BREAK] + [(v, True) for v in b"TOCK"]


@cocotb.test()
async def test_board_fault(dut):
    """The stop bit of the second byte is inverted, so the line stays low until the third byte's first 1.
    The receiver takes the last 0 of that byte (0x7E) for a start bit and reports 0xFF."""
    def script(board, tb):
        t = tb.Tock()
        t.load(save("uart_tx", 0))
        t.fault(0, pc=6, skip=1, kind=tb.FLIP)
        t.start(0)
        for v in (0xA5, 0x3C, 0x7E, 0x55):
            t.put(0, v)
            resume(board.clocks)(int(25 * BIT))
    board = await run(dut, script)
    assert board.uart.bytes == [BREAK, (0xA5, True), (0x3C, False), (0xFF, True), (0x55, True)]


@cocotb.test()
async def test_board_reload(dut):
    """Loading again leaves nothing of the old program: PC, FIFOs, fault slot and settings."""
    def script(board, tb):
        t = tb.Tock()
        t.load(save("uart_tx", 0))
        t.fault(0, pc=6, skip=9)
        t.start(0)
        for v in range(6):
            t.put(0, v)
        assert t.read(0x32)[0] != 0                   # stopped by load() in the middle of a byte
        t.load(save("uart_rx", 0))
        assert t.read(0x32) == [0] and t.read(0x21) == [0]                 # PC, FIFO levels
        assert t.read(0x38) == [0] and t.read(0x2D) == [0]                 # fault slot, OWN
        assert t.read(tb.STATUS)[0] & 3 == 0
    await run(dut, script)


@cocotb.test()
async def test_board_release_and_record(dut):
    """An engine that STOP froze while it drove a pin lets go, and the capture unit shows when."""
    def script(board, tb):
        t = tb.Tock()
        board.b.uio = 0xFF                            # bus pull-ups; SCL is not looped back
        t.load(save("i2c", 0))
        t.write(tb.CAP_MASK, 0x0C)
        t.write(tb.CAP_CTRL, 1)
        assert t.record() is not None and t.record() is None
        t.fault(0, pc=12, skip=1, kind=tb.STOP)
        t.start(0)
        t.put(0, 0x8000 | 0x5A << 6)
        resume(board.clocks)(3000)
        assert board.b.pads[2] >> 2 & 1 == 1 and t.read(tb.STATUS)[0] & 1 == 0
        t.stop(0)
        assert board.b.pads[2] >> 2 & 1 == 1          # frozen: SCL is still driven
        t.release(0)
        assert board.b.pads[2] == 0
    await run(dut, script)


@cocotb.test()
async def test_board_errors(dut):
    """A wrong chip, a word that did not arrive and a full FIFO are all reported."""
    def script(board, tb):
        def fails(text, f, *a):
            try:
                f(*a)
            except OSError as e:
                assert text in str(e), e
            else:
                raise AssertionError(f"no error: {text}")
        t = tb.Tock()
        path = save("uart_tx", 0)
        good = t.spi.write
        t.spi.write = lambda f: good(f if len(f) < 60 else f[:50] + bytes([f[50] ^ 1]) + f[51:])
        fails("read back differs at 0x80", t.load, path)
        t.spi.write = good
        t.load(path)                                  # not started: four words fit, the fifth does not
        for v in range(4):
            t.put(0, v)
        fails("takes no data", t.put, 0, 4, 1)
        t.write(tb.CTRL, 4)
        t.put(0, 4, 1)
        tb.ID = 0x05                                  # an address that reads 0
        fails("no TOCK", tb.Tock)
    await run(dut, script)

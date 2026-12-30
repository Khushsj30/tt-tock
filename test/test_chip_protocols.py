"""Layer 4 on the RTL or the netlist: example programs, loaded over the host SPI,
against the same device models the ISS tests use (protocol_models.py)."""
import cocotb

import bench as B
import protocols as P
from protocol_models import (I2cTarget, I2cTimingChecker, OpenDrainLine, SpiTarget, UartMonitor, UartSender)

CLK = 1e12 / B.CLK_PS


async def start(dut, *setups):
    """setups: functions f(w) that write the config. Load, then return a running bench."""
    b, writes = B.Bench(dut), []
    for f in setups:
        f(lambda a, v: writes.append((a, v)))
    await b.start()
    await b.load(writes)
    return b


class FifoHost:
    """Feeds and drains one engine's FIFOs over SPI by polling its level register."""

    def __init__(self, bench, e, words=()):
        self.b, self.base, self.todo, self.got = bench, P.ENG[e], list(words), []

    def poll(self):
        if self.b.host_idle:
            self.b.read(self.base + P.FSTAT, self._status)

    def _status(self, v):
        for _ in range(v >> 3 & 7):
            self.b.read(self.base + P.FIFO, self.got.append)
        for _ in range(min(len(self.todo), 4 - (v & 7))):
            self.b.write(self.base + P.FIFO, self.todo.pop(0))


async def uart_tx(dut, baud, data):
    b = await start(dut, lambda w: P.setup_uart_tx(w, 0, CLK, baud))
    host, mon, bit = FifoHost(b, 0, data), UartMonitor(CLK / baud), CLK / baud
    b.write(P.CTRL, 1)
    for t in range(int((len(data) + 2) * 10.5 * bit) + 3000):
        await b.tick()
        if t > 1000:                                  # the program has driven idle high by now
            mon.step(b.pads[0] >> 4 & 1)
            host.poll()
    assert mon.bytes == [(x, True) for x in data]


async def uart_rx(dut, baud, data):
    b = await start(dut, lambda w: P.setup_uart_rx(w, 0, CLK, baud))
    b.ui_hi = 8
    b.write(P.CTRL, 1)
    tx, host = UartSender(data, CLK / baud, 1000), FifoHost(b, 0)
    for _ in range(int(tx.end + CLK / baud) + 2000):
        b.ui_hi = tx.step() << 3
        await b.tick()
        host.poll()
    assert [w >> 8 for w in host.got] == data


async def spi(dut, mode, div):
    tx, miso = [[0x9F, 0x00, 0xFF, 0x5A], [0xC3]], [0x12, 0xEF, 0x40, 0x18]
    b = await start(dut, lambda w: P.setup_spi(w, 0, mode, div))
    dev = SpiTarget(mode, miso, miso_delay=1)
    host = FifoHost(b, 0, [w for f in tx for w in P.spi_words(f)])
    pull = 1 | (mode >> 1) << 3
    b.uio = pull
    b.write(P.CTRL, 1)
    m = 1
    for _ in range(30000):
        await b.tick()
        _, out, oe = b.pads
        pins = out & oe | pull & ~oe
        m = dev.step(pins & 1, pins >> 3 & 1, pins >> 1 & 1)
        b.uio = pins & 0b1011 | m << 2                # the bench answers 1 clk late: extra MISO delay
        host.poll()
        if len(host.got) == 5 and len(dev.frames) == 2 and b.host_idle:
            break
    assert dev.errors == [] and dev.frames == tx
    assert host.got == miso[:4] + miso[:1]            # the target restarts its data at each CS
    assert min(dev.periods) == 4 * div


async def i2c(dut, bus_hz, stretch):
    w = P.i2c_word
    words = [w(0xA0, start=True), w(0x10), w(0xDE, stop=True),
             w(0xA0, start=True), w(0x10), w(0xA1, start=True), w(ack=0), w(ack=1, stop=True),
             w(0x42, start=True, stop=True)]
    b = await start(dut, lambda wr: P.setup_i2c(wr, 0, CLK, bus_hz))
    dev, chk = I2cTarget(0x50, {0x11: 0x81}, stretch=stretch), I2cTimingChecker(CLK)
    scl_l, sda_l, host = OpenDrainLine(3), OpenDrainLine(3), FifoHost(b, 0, words)
    b.uio, drv, tail = 0b1100, (False, False), int(3 * CLK / bus_hz)
    b.write(P.CTRL, 1)
    for _ in range(int(120 * (CLK / bus_hz + stretch))):
        await b.tick()
        _, out, oe = b.pads
        assert not out & 0b1100
        scl, sda = scl_l.step(oe >> 2 & 1, drv[0]), sda_l.step(oe >> 3 & 1, drv[1])
        drv = dev.step(scl, sda)
        chk.step(scl, sda)
        b.uio = scl << 2 | sda << 3
        host.poll()
        tail -= len(host.got) == len(words)
        if not tail:
            break
    res = [P.i2c_result(x) for x in host.got]
    assert res == [(0xA0, True), (0x10, True), (0xDE, True), (0xA0, True), (0x10, True), (0xA1, True),
                   (0xDE, True), (0x81, False), (0x42, False)]
    assert dev.mem == {0x10: 0xDE, 0x11: 0x81} and chk.violations(bus_hz) == []


@cocotb.test()
async def test_uart_tx_115200(dut):
    await uart_tx(dut, 115200, [0x55, 0xA3, 0x00, 0xFF])


@cocotb.test()
async def test_uart_tx_9600(dut):
    await uart_tx(dut, 9600, [0xA3])


@cocotb.test()
async def test_uart_rx_115200(dut):
    await uart_rx(dut, 115200, [0x55, 0xA3, 0x00, 0xFF, 0x80, 0x01])


@cocotb.test()
async def test_uart_rx_9600(dut):
    await uart_rx(dut, 9600, [0xA3])


@cocotb.test()
@cocotb.parametrize(mode=[0, 1, 2, 3], div=[3, 15])
async def test_spi(dut, mode, div):
    await spi(dut, mode, div)


@cocotb.test()
@cocotb.parametrize(bus_hz=[100e3, 400e3], stretch=[0, 700])
async def test_i2c(dut, bus_hz, stretch):
    await i2c(dut, bus_hz, stretch)


@cocotb.test()
async def test_ws2812(dut):
    """Every pulse of two LEDs: 25 or 50 clks high, 75 clks from one to the next."""
    pixels = [(255, 0, 165), (60, 128, 1)]
    b = await start(dut, lambda w: P.setup_ws2812(w, 0, CLK))
    host = FifoHost(b, 0, P.ws2812_words(pixels))
    b.write(P.CTRL, 1)
    last, rises, highs = 0, [], []
    for t in range(6000):
        await b.tick()
        host.poll()
        v = b.pads[0] >> 4 & 1
        if v > last:
            rises.append(t)
        elif v < last:
            highs.append(t - rises[-1])
        last = v
    want = [v >> i & 1 for r, g, bl in pixels for v in (g, r, bl) for i in range(7, -1, -1)]
    assert highs == [50 if v else 25 for v in want]
    assert {b - a for a, b in zip(rises, rises[1:])} == {75}

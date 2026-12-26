"""TOCK as the device: spi_target.tasm and i2c_target.tasm against controller models that see
only pins (protocol_models.py), and against TOCK's own controller programs on the other engine.

Every run is also compared with the simulator, every clk.
"""
import cocotb

import bench as B
import protocols as P
from protocol_models import I2cController, I2cTimingChecker, OpenDrainLine, SpiController
from test_chip_protocols import CLK, FifoHost

FAULT_AT, FAULT_CTL, FLIP = 0x16, 0x17, 1
ADDR = 0x53


async def start(dut, *setups, run):
    b, writes = B.Bench(dut), []
    for f in setups:
        f(lambda a, v: writes.append((a, v)))
    await b.start()
    b.uio = dut.uio_in.value = 0xFF                          # every line idles high
    await b.load(writes)
    b.lockstep(writes)
    b.write(P.CTRL, run)
    while not b.host_idle:
        await b.tick()
    return b


def pc_of(name, text):
    """Address of the only instruction of a program whose source line starts with `text`."""
    import os
    n, found = 0, []
    with open(os.path.join(P.HERE, name + ".tasm")) as f:
        for line in f:
            code = line.split(";")[0].strip()
            if code and not code.startswith(".") and not code.endswith(":"):
                if code.startswith(text):
                    found.append(n)
                n += 1
    assert len(found) == 1, found
    return found[0]


def arm(e, pc, skip, kind=FLIP):
    return lambda w: (w(P.ENG[e] + FAULT_AT, skip << 8 | pc), w(P.ENG[e] + FAULT_CTL, 0x80 | kind))


# ------------------------------------------------------------------ SPI ----
async def spi(dut, frames, answers, half, *more):
    """Run the target on engine 1, pins MOSI 4, MISO 5, SCK 6, CS 7."""
    b = await start(dut, lambda w: P.setup_spi_target(w, 1), *more, run=2)
    host, ctl = FifoHost(b, 1, [a << 8 for a in answers]), SpiController(frames, half, gap=1500)
    for _ in range(60000):
        await b.tick()
        _, out, oe = b.pads
        miso = out >> 5 & 1 if oe & 0x20 else 1
        cs, sck, mosi = ctl.step(miso)
        b.uio = mosi << 4 | miso << 5 | sck << 6 | cs << 7
        host.poll()
        if ctl.done:
            break
    for _ in range(1500):
        await b.tick()
        host.poll()
    assert not b.pads[2] & 0x20, "MISO must be released while CS is high"
    return host.got, ctl.got


@cocotb.test()
@cocotb.parametrize(half=[8, 30])
async def test_spi_target(dut, half):
    """Frames of 1 to 3 bytes, one filler answer per frame; then no answers at all."""
    frames = [[0x9F], [0x00, 0xFF], [0xA5, 0x3C, 0x81], [0x55]]
    answers = [0x12, 0xEE, 0x34, 0x56, 0xEE, 0x01, 0x80, 0xC3, 0xEE]
    got, read = await spi(dut, frames, answers, half)
    assert got == sum(frames, [])
    assert read == [[0x12], [0x34, 0x56], [0x01, 0x80, 0xC3], [0xFF]]


@cocotb.test()
async def test_spi_target_cut_frame(dut):
    """CS rises in mid-byte, at every bit: the partial byte is dropped, the next frame is clean."""
    frames = sum(([([0x5A, 0x99], 8 + n), [0xC0 + n]] for n in range(1, 8)), [])
    got, read = await spi(dut, frames, [], 10)
    assert got == sum(([0x5A, 0xC0 + n] for n in range(1, 8)), [])


@cocotb.test()
async def test_spi_target_fault(dut):
    """The device breaks one bit of its answer: bit 5 of the second byte."""
    pc = pc_of("spi_target", "out pins")
    got, read = await spi(dut, [[1, 2, 3]], [0xA5, 0x3C, 0x7E, 0xEE], 10, arm(1, pc, 8 + 2))
    assert got == [1, 2, 3] and read == [[0xA5, 0x3C ^ 0x20, 0x7E]]


# ------------------------------------------------------------------ I2C ----
async def i2c(dut, transfers, answers, bus_hz, *more, poll_every=1, rise=3):
    """Run the target on engine 1, pins SDA 4, SCL 5. Returns (host words, controller, rows)."""
    b = await start(dut, lambda w: P.setup_i2c_target(w, 1, ADDR), *more, run=2)
    host, ctl = FifoHost(b, 1, [P.i2c_answer(a) for a in answers]), I2cController(transfers, CLK, bus_hz)
    chk, scl_l, sda_l, drv = I2cTimingChecker(CLK), OpenDrainLine(rise), OpenDrainLine(rise), (False, False)
    rows, tail = [], 3000
    for t in range(150000):
        await b.tick()
        _, out, oe = b.pads
        assert not out & 0x30, "open drain: never drive high"
        scl, sda = scl_l.step(oe >> 5 & 1, drv[0]), sda_l.step(oe >> 4 & 1, drv[1])
        drv = ctl.step(scl, sda)
        chk.step(scl, sda)
        rows.append((scl, sda))
        b.uio = 0xCF | sda << 4 | scl << 5
        if t % poll_every == 0:
            host.poll()
        tail -= ctl.done
        if tail <= 0:
            break
    assert ctl.done and chk.violations(bus_hz) == []
    return host.got, ctl, rows


MIXED = [[("W", ADDR, [0x10, 0xDE, 0x00, 0xFF])],            # plain write
         [("W", 0x52, [0x77])], [("W", 0x43, [0x77])],       # other addresses: 1 bit off
         [("W", ADDR, [0x10]), ("R", ADDR, 3)],              # repeated START
         [("R", ADDR, 1)],
         [("W", ADDR, [])], [("W", ADDR, [0xA5])]]           # address only, then one more
W, R = ADDR << 1, ADDR << 1 | 1
MIXED_HOST = [W, 0x10, 0xDE, 0x00, 0xFF, W, 0x10, R, R, W, W, 0xA5]
MIXED_LOG = [("W", [True] * 5), ("W", [False]), ("W", [False]), ("W", [True] * 2),
             ("R", True, [0x81, 0x00, 0xFE]), ("R", True, [0x3C]), ("W", [True]), ("W", [True] * 2)]


@cocotb.test()
@cocotb.parametrize(bus_hz=[100e3, 400e3])
async def test_i2c_target(dut, bus_hz):
    got, ctl, _ = await i2c(dut, MIXED, [0x81, 0x00, 0xFE, 0x3C], bus_hz)
    assert got == MIXED_HOST and ctl.log == MIXED_LOG


@cocotb.test(skip=B.GATES)
async def test_i2c_target_slow_host(dut):
    """A host that looks only every 30,000 clks: the target stretches the clock, nothing is lost."""
    got, ctl, _ = await i2c(dut, [[("W", ADDR, list(range(6))), ("R", ADDR, 5)]], [9, 8, 7, 6, 5], 400e3,
                            poll_every=30000)
    assert got == [W, 0, 1, 2, 3, 4, 5, R] and ctl.log[1] == ("R", True, [9, 8, 7, 6, 5])
    assert ctl.stretched > 10000


@cocotb.test()
async def test_i2c_target_fault_nack(dut):
    """FLIP on the ACK of the third byte: the device refuses a byte that it did receive."""
    pc = pc_of("i2c_target", "mov pindirs, !null")
    got, ctl, _ = await i2c(dut, [[("W", ADDR, [1, 2, 3])], [("W", ADDR, [4])]], [], 400e3, arm(1, pc, 2))
    assert ctl.log == [("W", [True, True, False]), ("W", [True, True])]
    assert got == [W, 1, 2, W, 4]


# ------------------------------------------- both ends on one chip ----
@cocotb.test()
async def test_spi_both_roles(dut):
    """Engine 0 is the controller, engine 1 the device, joined by four outside wires."""
    out_data, answers = [0x9F, 0x3C, 0x01], [0x5A, 0xC3, 0x80, 0xEE]
    b = await start(dut, lambda w: P.setup_spi(w, 0, 0, 8), lambda w: P.setup_spi_target(w, 1), run=2)
    dev, ctl = FifoHost(b, 1, [a << 8 for a in answers]), FifoHost(b, 0, P.spi_words(out_data))
    b.uio = 0x81                                             # CS idle high
    for _ in range(800):                                     # the answers are queued first
        await b.tick()
        dev.poll()
    b.write(P.CTRL, 3)
    for t in range(12000):
        await b.tick()
        _, out, oe = b.pads
        lo = out & oe | 1 & ~oe
        miso = out >> 5 & 1 if oe & 0x20 else 1
        b.uio = lo & 0b1011 | miso << 2 | (lo >> 1 & 1) << 4 | miso << 5 | (lo >> 3 & 1) << 6 | (lo & 1) << 7
        (dev if t & 1 else ctl).poll()
    assert dev.got == out_data and ctl.got == answers[:3]


@cocotb.test()
async def test_i2c_both_roles(dut):
    """The same for I2C at 400 kHz: write two bytes, then read two after a repeated START."""
    w = P.i2c_word
    words = [w(W, start=True), w(0x10), w(R, start=True), w(ack=0), w(ack=1, stop=True)]
    b = await start(dut, lambda wr: P.setup_i2c(wr, 0, CLK, 400e3),
                    lambda wr: P.setup_i2c_target(wr, 1, ADDR), run=3)
    ctl, dev, scl_l, sda_l = FifoHost(b, 0, words), FifoHost(b, 1, [P.i2c_answer(0xBE), P.i2c_answer(0xEF)]), OpenDrainLine(3), OpenDrainLine(3)
    for t in range(16000):
        await b.tick()
        oe = b.pads[2]
        scl, sda = scl_l.step(oe >> 2 & 1, oe >> 5 & 1), sda_l.step(oe >> 3 & 1, oe >> 4 & 1)
        b.uio = scl << 2 | sda << 3 | sda << 4 | scl << 5
        (dev if t & 1 else ctl).poll()
    assert [P.i2c_result(x) for x in ctl.got] == [(W, True), (0x10, True), (R, True), (0xBE, True), (0xEF, False)]
    assert dev.got == [W, 0x10, R]

"""10BASE-T transmit on the RTL: whole frames at 10 Mbit/s, fed over the host SPI port.

The host sends one long FIFO burst with SCK = clk / 6 = 10 MHz, exactly the wire rate. The
receiver below knows only the Manchester rule (a 1 rises in the middle of the bit, a 0 falls),
the frame format and the FCS. Simulation only: no transformer, no cable, no jitter.
"""
import random
import zlib

import cocotb

import bench as B
import protocols as P
from host_port import frame_bits, frame_pins

BIT = 6                          # clks per bit at 60 MHz
SCK_HALF = 3                     # clk / 6


def receive(line):
    """line: one (TX+, TX-) per clk. Returns [(frame without FCS, clks of the final high)]."""
    out, i, n = [], 0, len(line)
    while i < n:
        if line[i] == (0, 0):
            i += 1
            continue
        start = i
        while i < n and line[i] != (0, 0):
            i += 1
        burst = line[start:i]
        if len(burst) == BIT:                       # link pulse
            assert set(burst) == {(1, 0)}
            continue
        bits, p = [], 0
        while burst[p:p + BIT] != [(1, 0)] * BIT:
            first, second = set(burst[p:p + 3]), set(burst[p + 3:p + BIT])
            assert len(first) == len(second) == 1 and first != second, f"bad bit {len(bits)}"
            bits.append(int(second == {(1, 0)}))
            p += BIT
        data = bytes(sum(b << k for k, b in enumerate(bits[j:j + 8])) for j in range(0, len(bits), 8))
        assert len(bits) % 8 == 0 and data[:8] == b"\x55" * 7 + b"\xd5"
        assert zlib.crc32(data[8:-4]).to_bytes(4, "little") == data[-4:], "FCS"
        out.append((data[8:-4], len(burst) - p))
    return out


def slip(pins, every):
    """A host clock that is a little off: one clk more (every > 0) or less every so many clks."""
    for i, p in enumerate(pins):
        if every and i % abs(every) == 0:
            if every < 0:
                continue
            yield p[:3] + (False,)
        yield p


async def transmit(dut, engine, frames, gap=96 * BIT, every=0):
    b, writes = B.Bench(dut), []
    P.setup_eth10_tx(lambda a, v: writes.append((a, v)), engine)
    await b.start()
    await b.load(writes)
    b.write(P.CTRL, 1 << engine)
    line = []

    async def step():
        await b.tick()
        out, oe = b.pads[1], b.pads[2]
        line.append((out & 1, out >> 1 & 1) if oe & 3 == 3 else (0, 0))

    while not b.host_idle:
        await step()
    for _ in range(200):                            # start-up: only the first link pulse comes out
        await step()
    for f in frames:
        words = P.eth_words(f)
        pins = frame_pins(frame_bits(1, P.ENG[engine] + P.FIFO, words), SCK_HALF)
        b.spi.append((slip(pins, every), None, None))
        while not b.host_idle:
            await step()
        for _ in range(6 * 16 * BIT + gap):         # what is still in the FIFO, then the gap
            await step()
    return receive(line)


@cocotb.test()
@cocotb.parametrize(engine=[0, 1])
async def test_eth10_tx(dut, engine):
    """Shortest, odd-length and longest frames, bit-exact, on either engine."""
    rng = random.Random(engine)
    lengths = [14, 60, 61, 75] + ([1514] if engine == 0 and not B.GATES else [])
    frames = [bytes(rng.getrandbits(8) for _ in range(n)) for n in lengths]
    got = await transmit(dut, engine, frames)
    assert [g[0] for g in got] == [f.ljust(60, b"\0") for f in frames]
    assert all(15 <= g[1] for g in got), "end-of-frame pulse shorter than 250 ns"


@cocotb.test(skip=B.GATES)
@cocotb.parametrize(every=[600, -600])
async def test_eth10_host_clock_off(dut, every):
    """The host clock may be 1,600 ppm slow or fast, for the longest frame."""
    f = bytes(random.Random(3).getrandbits(8) for _ in range(1514))
    assert [g[0] for g in await transmit(dut, 0, [f], every=every)] == [f]


@cocotb.test()
async def test_fifo_burst(dut):
    """A write burst at a TX FIFO address fills the FIFO and touches no other register."""
    for base in P.ENG:
        b = B.Bench(dut)
        await b.start()
        writes = [(base + P.DIV_INT, 7), (base + P.DIV_FRAC, 9)]
        await b.load(writes)
        b.lockstep(writes)
        got = []
        b.write(base + P.FIFO, 0x1111, 0x2222, 0x3333)
        for r in (P.FSTAT, P.DIV_INT, P.DIV_FRAC):
            b.read(base + r, got.append)
        while not b.host_idle:
            await b.tick()
        assert got == [3, 7, 9]
        # a burst that starts elsewhere still moves on
        b.write(base + P.DIV_INT, 5, 6)
        for r in (P.DIV_INT, P.DIV_FRAC):
            b.read(base + r, got.append)
        while not b.host_idle:
            await b.tick()
        assert got[3:] == [5, 6]

"""Layer 6: MEASURE at every threshold, one tick either side, in lockstep with the ISS.

The expected width and class are worked out here from isa.md section 4, not taken from the ISS.
"""
import cocotb

from bench import Bench
from tock_asm import assemble

E0, IMEM0, CTRL = 0x20, 0x80, 0x00
DIV_INT, SHIFTCTRL, T_LO, T_MID, T_HI, FIFO = 0x02, 0x0B, 0x0E, 0x0F, 0x10, 0x00


def expected(width, lo, mid, hi):
    """(MCOUNT, class). Timeout is checked first, then the thresholds from the smallest."""
    if width >= hi:
        return hi, 3
    return width, 0 if width < lo else 1 if width < mid else 2


async def setup(b, source, div, thresholds, shiftctrl=0):
    writes = [(IMEM0 + i, w) for i, w in enumerate(assemble(source)["words"])]
    writes += [(E0 + DIV_INT, div), (E0 + SHIFTCTRL, shiftctrl)]
    writes += [(E0 + r, v) for r, v in zip((T_LO, T_MID, T_HI), thresholds)]
    await b.reset()
    await b.load(writes)
    b.lockstep(writes)
    b.write(CTRL, 1)
    while not b.host_idle:
        await b.tick()


async def pulse(b, high, low):
    for level, clks in ((1, high), (0, low)):
        b.uio = level
        for _ in range(clks):
            await b.tick()


async def drain(b, n):
    got = []
    for _ in range(n):
        b.read(E0 + FIFO, got.append)
    while len(got) < n:
        await b.tick()
    return got


@cocotb.test()
@cocotb.parametrize(div=[1, 3])
async def test_measure_boundaries(dut, div):
    """A pulse of n ticks after WAIT 1 has width n - 1 (isa.md 4, Alignment)."""
    b = Bench(dut)
    await b.start()
    source = "top: wait 1 pin 0\nmeasure 0, class\nmov isr, mcount\npush block\nin null, 16\n" \
             "wait 0 pin 0\njmp top"
    # normal order, equal thresholds, all zero, and orders that break the contract
    for thresholds in ((5, 9, 14), (4, 4, 4), (0, 0, 0), (5, 3, 9), (9, 5, 3), (0, 6, 12)):
        await setup(b, source, div, thresholds)
        for width in sorted({max(1, t + d) for t in thresholds for d in (-1, 0, 1)}):
            await pulse(b, (width + 1) * div, 40 * div)
            want = expected(width, *thresholds)
            assert (b.iss.eng[0].mcount, b.iss.eng[0].mclass) == want, (thresholds, width)
            assert await drain(b, 1) == [want[0]], (thresholds, width)


@cocotb.test()
@cocotb.parametrize(inv=[0, 1])
async def test_measure_emits_one_bit(dut, inv):
    b = Bench(dut)
    await b.start()
    source = f"top: wait 1 pin 0\nmeasure 0, bit{'inv' if inv else ''}\npush block\nwait 0 pin 0\njmp top"
    await setup(b, source, 1, (5, 9, 14))
    for width in (4, 5, 8, 9, 13, 14):
        await pulse(b, width + 1, 40)
        cls = expected(width, 5, 9, 14)[1]
        assert await drain(b, 1) == [int(cls == (1 if inv else 2))], width


@cocotb.test()
async def test_measure_waits_for_the_fifo(dut):
    """Autopush meets a full RX FIFO: MEASURE holds, keeps its result and pushes it once."""
    b = Bench(dut)
    await b.start()
    # autopush every 2 bits, so every class is one word
    await setup(b, "top: wait 1 pin 0\nmeasure 0, class\nwait 0 pin 0\njmp top", 1, (5, 9, 14), 1 << 2 | 2 << 4)
    widths = [4, 5, 9, 14, 8]
    for w in widths:
        await pulse(b, w + 1, 40)
    g = b.iss.eng[0]
    assert g.push_pending and g.pc == 1 and len(g.rxf) == 4
    assert await drain(b, 5) == [expected(w, 5, 9, 14)[1] for w in widths]
    assert not g.push_pending

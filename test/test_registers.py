"""Bits that no other test moved, found with the register-bit list of test/coverage/.

Capture with all 16 records and long times, every configuration bit, and WAIT PAT and
MEASURE with the high bits in use. All in lockstep with the ISS; expected values are from isa.md.
"""
import random

import cocotb

from bench import READ_HALF, Bench, frame_bits, frame_pins
from tock_asm import assemble
from tock_iss import ENG_BASE, IMEM_BASE

CTRL, ERR, CAP_CTRL, CAP_MASK, CAP_DT = 0x00, 0x02, 0x08, 0x09, 0x0A
# offset: bits that are stored (isa.md sections 4b and 5); the others read 0
STORED = {0x02: 0xFFFF, 0x03: 0xFF, 0x04: 0xF, 0x05: 0x1F, 0x06: 0xF, 0x07: 0x7, 0x08: 0x3F, 0x09: 0xF, 0x0A: 0xF,
          0x0B: 0xFFF, 0x0C: 0xFFF, 0x0D: 0xFFFF, 0x0E: 0xFFFF, 0x0F: 0xFFFF, 0x10: 0xFFFF, 0x11: 0xFFFF,
          0x16: 0xFF3F, 0x17: 0xFF83}


async def settle(b):
    while not b.host_idle:
        await b.tick()


async def read(b, addr, words=1):
    """A read frame of one or more words, as one number. The ISS must have read the same."""
    got = []
    b.iss_reads.clear()
    b.spi.append((frame_pins(frame_bits(0, addr, words), READ_HALF), [], got.append))
    await settle(b)
    await b.tick()
    want = [v for _, v in b.iss_reads[:words]]       # the port also fetches one word more
    assert got[0] == sum(v << 16 * (words - 1 - i) for i, v in enumerate(want)), hex(addr)
    return got[0]


async def lockstep(b, writes):
    await b.reset()
    await b.load(writes)
    b.lockstep(writes)


def program(e, source):
    return [(IMEM_BASE[e] + i, w) for i, w in enumerate(assemble(source)["words"])]


@cocotb.test()
async def test_capture_reads_back_all_records(dut):
    """17 changes: 16 records are kept with exact times up to 0xFFFE clks, the last one overflows."""
    b, r = Bench(dut), random.Random("tock-capture")
    await b.start()
    await lockstep(b, [(CAP_MASK, 0x1FFF)])
    b.write(CAP_CTRL, 1)
    await settle(b)
    for _ in range(10):
        await b.tick()
    gaps = [1, 2, 3] + [1 << k for k in range(2, 13)] + [0xFFFE]
    r.shuffle(gaps)
    level, want = 0, [(0, 0)]                          # first record: the starting levels
    for i, gap in enumerate(gaps):
        level ^= r.randrange(1, 1 << 13)
        b.ui_hi, b.uio = level >> 8 << 3, level & 0xFF
        want.append((None if i == 0 else gaps[i - 1], level))
        for _ in range(gap):
            await b.tick()
    for _ in range(5):
        await b.tick()
    assert await read(b, CAP_CTRL) >> 8 == 16 and await read(b, ERR) == 0
    b.uio ^= 1
    for _ in range(5):
        await b.tick()
    assert await read(b, ERR) == 1 << 6 and await read(b, CAP_CTRL) == 16 << 8     # full, and stopped
    for i, (dt, pins) in enumerate(want):
        word = await read(b, CAP_DT, 2)
        assert word & 0xFFFF == pins, i
        assert dt is None or word >> 16 == dt, i       # record 1 counts from the start of the capture
    assert await read(b, CAP_CTRL) == 0


@cocotb.test()
async def test_every_configuration_bit(dut):
    """Each stored bit reads back as 1 and as 0, separately in both engines."""
    b, r = Bench(dut), random.Random("tock-registers")
    await b.start()
    await lockstep(b, [])
    for pattern in (0xFFFF, 0xAAAA, 0x5555):
        value = {(base, reg): pattern ^ r.choice([0, 0xFFFF]) for base in ENG_BASE for reg in STORED}
        for (base, reg), v in value.items():
            b.write(base + reg, v)
        await settle(b)
        for (base, reg), v in value.items():
            want = v & STORED[reg]
            got = await read(b, base + reg)
            clamped = reg in (0x02, 0x05, 0x07, 0x08)  # range limits: read() compares them with the ISS
            assert clamped or got == want, (hex(base + reg), hex(got), hex(want))


@cocotb.test()
async def test_wait_pattern_uses_every_bit(dut):
    """WAIT PAT with an 8-bit mask: one wrong bit is enough to keep waiting."""
    b, r = Bench(dut), random.Random("tock-pattern")
    await b.start()
    for match in (0xFF, 0x00, 0xA5, 0x5A):
        for bit in range(8):
            await lockstep(b, program(0, "wait 1 pat\nhalt") + [(ENG_BASE[0] + 0x11, match << 8 | 0xFF)])
            b.uio = match ^ 1 << bit
            b.write(CTRL, 1)
            await settle(b)
            for _ in range(20):
                await b.tick()
            assert not b.iss.eng[0].halted
            b.uio = match
            for _ in range(8):
                await b.tick()
            assert b.iss.eng[0].halted


@cocotb.test()
async def test_measure_long_thresholds(dut):
    """T_MID and T_HI at powers of two up to 4096, one tick either side."""
    b = Bench(dut)
    await b.start()
    for k in range(5, 13):
        mid = 1 << k
        for width, cls in ((mid - 1, 1), (mid, 2), (mid + 7, 2), (mid + 8, 3)):
            await lockstep(b, program(0, "wait 1 pin 0\nmeasure 0\nhalt")
                           + [(ENG_BASE[0] + reg, v) for reg, v in ((0x0E, 3), (0x0F, mid), (0x10, mid + 8))])
            b.write(CTRL, 1)
            await settle(b)
            b.uio = 1
            for _ in range(width + 1):
                await b.tick()
            b.uio = 0
            for _ in range(8):
                await b.tick()
            g = b.iss.eng[0]
            assert (g.mcount, g.mclass, g.halted) == (width, cls, True), (mid, width)

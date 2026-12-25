"""16-bit counters at their limits, in lockstep. Random programs are too short to get there.

One run of 70,000 clks: E0 MEASURE times out at W = 0xFFFF, E1 runs with the slowest
divider, and the capture unit has no pin change, so its time stamp reaches 0xFFFF.
"""
import cocotb

from bench import Bench
from tock_asm import assemble

E0, E1 = 0x20, 0x40


@cocotb.test()
async def test_counter_limits(dut):
    b = Bench(dut)
    await b.start()
    e0 = assemble("measure 0, class\nset pins, 1\nhalt")["words"]
    e1 = assemble("top: set pins, 1\nset pins, 0\njmp top")["words"]
    writes = [(0x80 + i, w) for i, w in enumerate(e0)] + [(0xC0 + i, w) for i, w in enumerate(e1)]
    writes += [(E0 + 0x07, 1), (E0 + 0x0D, 1), (E0 + 0x0E, 1), (E0 + 0x0F, 2), (E0 + 0x10, 0xFFFF)]
    writes += [(E1 + 0x02, 0xFFFF), (E1 + 0x03, 0xFF), (E1 + 0x06, 1), (E1 + 0x07, 1), (E1 + 0x0D, 2)]
    await b.load(writes)
    b.lockstep(writes)
    b.write(0x09, 0x1FFC)                       # watch all pins except the two driven ones
    b.write(0x08, 1)
    b.write(0x00, 3)
    for _ in range(70000):
        await b.tick()
    assert b.iss.eng[0].mcount == 0xFFFF and b.iss.eng[0].mclass == 3 and b.iss.eng[0].halted
    got = []
    b.read(0x08, got.append)
    while not got:
        await b.tick()
    assert got[0] >> 8 == 2 and got[0] & 1      # the start record and one at DT = 0xFFFF

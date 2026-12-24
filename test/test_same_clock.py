"""Same-clock cases that the planted bugs of run_mutations.py showed to be untested.

Both run in lockstep with the ISS, and each asserts that the coincidence really happened.
"""
import cocotb

from bench import Bench
from tock_asm import assemble

E0, E1 = 0x20, 0x40


def image(base, src):
    return [(base + i, w) for i, w in enumerate(assemble(src)["words"])]


@cocotb.test()
async def test_flag_set_wins_over_clear(dut):
    """isa.md 3.8: both engines write one flag in the same clock. Loops of 3 and 4 ticks meet."""
    b = Bench(dut)
    await b.start()
    writes = image(0x80, "top: flag set, 5\nnop\njmp top") + image(0xC0, "top: flag clr, 5\nnop\nnop\njmp top")
    await b.load(writes)
    b.lockstep(writes)
    b.write(0x00, 3)
    met = 0
    for _ in range(400):
        g0, g1 = b.iss.eng
        both = g0.run and g1.run and g0.pc == 0 and g1.pc == 0
        await b.tick()
        if both:
            met += 1
            assert b.iss.flags >> 5 & 1
    assert met > 10


@cocotb.test()
async def test_restart_of_divider_when_halt_meets_run(dut):
    """isa.md 6.3: HALT and CTRL run=1 in one clock start the divider again. Needs DIV_INT > 1:
    with DIV_INT = 1 the divider counter is always 0 and a missing restart is invisible."""
    b = Bench(dut)
    await b.start()
    writes = image(0x80, "set x, 7\nloop: jmp x--, loop [3]\nhalt") + [(E0 + 0x02, 7)]
    met = 0
    for offset in range(160):
        await b.reset()
        await b.load(writes)
        b.lockstep(writes)
        b.write(0x00, 1)
        while not b.host_idle:
            await b.tick()
        for _ in range(offset):
            await b.tick()
        b.write(0x00, 1)
        restarts = 0
        for _ in range(400):
            g = b.iss.eng[0]
            before = (g.run, g.halted, g.pc, g.delay_cnt, g.div_cnt)
            await b.tick()
            # HALT was due in this clock, yet the engine still runs and is not halted
            if before == (True, False, 2, 0, 0) and g.run and not g.halted:
                restarts += 1
        met += restarts
    assert met >= 1

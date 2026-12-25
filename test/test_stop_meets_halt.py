"""The one line that line coverage showed no test reached (tock_engine.v, halted flag).

isa.md 6.3 rule 1: a host write of run=0 in the clock of a HALT leaves HALTED 1.
In lockstep with the ISS; asserts that the two really met in one clock.
"""
import cocotb

from bench import Bench
from tock_asm import assemble

DIV_INT = 0x22


@cocotb.test()
async def test_stop_in_the_clock_of_halt(dut):
    b = Bench(dut)
    await b.start()
    words = assemble("set x, 7\nloop: jmp x--, loop [3]\nhalt")["words"]
    writes = [(0x80 + i, w) for i, w in enumerate(words)] + [(DIV_INT, 7)]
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

        g, plain = b.iss.eng[0], b.iss.step

        def step(host=None):
            nonlocal met
            was = g.halted
            out = plain(host)
            if host and tuple(host[:2]) == (1, 0x00) and not host[2] & 1 and g.halted and not was:
                met += 1
            return out

        b.iss.step = step
        b.write(0x00, 0)
        for _ in range(400):
            await b.tick()
    assert met >= 1
    dut._log.info(f"run=0 met HALT in {met} of 160 offsets")

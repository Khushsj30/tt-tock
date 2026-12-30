"""What an engine restart, a start and a STOP fault leave behind.

Each case fails on a bug planted in a review on 27 Dec 2026 that random programs had let through.
All run in lockstep with the ISS."""
import cocotb

from bench import Bench
from test_same_clock import E0, image

CTRL, STATUS = 0x00, 0x01
DIV_INT, SET_BASE, SET_COUNT, T_LO, T_MID, T_HI, WRAP, OWN = 2, 6, 7, 0x0E, 0x0F, 0x10, 0x0C, 0x0D
MCOUNT, FAULT_AT, FAULT_CTL = 0x15, 0x16, 0x17
O8 = [(E0 + OWN, 0x100), (E0 + SET_BASE, 8), (E0 + SET_COUNT, 1)]      # SET PINS drives O8


async def begin(dut, src, regs=()):
    b = Bench(dut)
    await b.start()
    writes = image(0x80, src) + list(regs)
    await b.load(writes)
    b.lockstep(writes)
    return b


async def ticks(b, n):
    for _ in range(n):
        await b.tick()


async def idle(b):
    while not b.host_idle:
        await b.tick()


async def write(b, addr, data):
    b.write(addr, data)
    await idle(b)


async def read(b, addr):
    got = []
    b.read(addr, got.append)
    await idle(b)
    await ticks(b, 2)
    return got[0]


@cocotb.test()
async def test_restart_alone_clears_halted(dut):
    """CTRL = 4: restart without run. The random host always restarted with run set."""
    b = await begin(dut, "halt")
    await write(b, CTRL, 1)
    assert await read(b, STATUS) == 4
    await write(b, CTRL, 4)
    assert await read(b, STATUS) == 0


@cocotb.test()
async def test_restart_clears_the_pulse_class(dut):
    """MERR is true until the first MEASURE after a restart, also when the last pulse was a good one."""
    b = await begin(dut, "jmp merr, m\nset pins, 1\nh: jmp h\nm: measure 0\nhalt", O8 + [(E0 + T_HI, 500)])
    await write(b, CTRL, 1)
    await ticks(b, 50)
    b.uio = 1                                               # ends the low pulse: class 2
    await ticks(b, 20)
    assert b.iss.eng[0].mclass == 2
    await write(b, CTRL, 5)
    await ticks(b, 200)
    assert b.iss.eng[0].pinval >> 8 & 1 == 0               # it measured again, no SET


@cocotb.test()
async def test_restart_inside_measure(dut):
    """The width counts from 0 again."""
    b = await begin(dut, "measure 0\nhalt", [(E0 + T_HI, 300)])
    await write(b, CTRL, 1)
    await ticks(b, 50)
    await write(b, CTRL, 5)
    await ticks(b, 400)
    assert await read(b, E0 + MCOUNT) == 300


@cocotb.test()
async def test_restart_of_a_running_engine_restarts_its_divider(dut):
    b = await begin(dut, "set pins, 1\nset pins, 0", O8 + [(E0 + DIV_INT, 50), (E0 + WRAP, 1 << 6)])
    await write(b, CTRL, 1)
    phases = set()
    for n in range(100, 156, 7):
        await ticks(b, n)
        phases.add(b.iss.eng[0].div_cnt)
        await write(b, CTRL, 5)
    assert len(phases) > 1


@cocotb.test()
async def test_stop_fault_meets_run(dut):
    """isa.md 4b.8 with DIV_INT > 1: the start of the same clock also restarts the divider."""
    src = "set x, 7\nloop: jmp x--, loop [3]\nset pins, 1\nhalt"
    regs = [(E0 + DIV_INT, 7), (E0 + FAULT_AT, 2), (E0 + FAULT_CTL, 0x83)]
    b, met = await begin(dut, src, regs), 0
    for offset in range(20, 240):
        await b.reset()
        writes = image(0x80, src) + regs
        await b.load(writes)
        b.lockstep(writes)
        await write(b, CTRL, 1)
        await ticks(b, offset)
        b.write(CTRL, 1)
        for _ in range(250):
            g = b.iss.eng[0]
            before = g.f_fired
            await b.tick()
            met += bool(g.f_fired and not before and g.run)
        if met:
            break
    assert met, "STOP and run=1 never met"


@cocotb.test()
async def test_new_fault_ends_a_late_hold(dut):
    """A FAULT_CTL write during a LATE of 255 ticks lets the instruction go."""
    b = await begin(dut, "set pins, 1\nhalt", O8 + [(E0 + DIV_INT, 4), (E0 + FAULT_CTL, 0xFF80)])
    await write(b, CTRL, 1)
    await ticks(b, 20)
    assert b.iss.eng[0].pinval >> 8 & 1 == 0
    await write(b, E0 + FAULT_CTL, 0)
    await ticks(b, 60)
    assert b.iss.eng[0].pinval >> 8 & 1 == 1


@cocotb.test()
async def test_owner_conflict_on_every_pin(dut):
    b = Bench(dut)
    await b.start()
    for pin in range(15):
        await b.reset()
        writes = [(0x20 + OWN, 1 << pin), (0x40 + OWN, 1 << pin)]
        await b.load(writes)
        b.lockstep(writes)
        assert await read(b, STATUS) == 0x10, pin

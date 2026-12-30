"""Reset and restart of a chip that has been used, and every address read back.

Most tests start from a fresh reset, so a register that a second reset or a restart forgets stays unseen.
test/run_mutants.py showed that; these tests close it. All run in lockstep with the ISS."""
import cocotb

from bench import Bench
from test_same_clock import E0, image

CTRL, FLAGS, CAP_CTRL, CAP_MASK = 0x00, 0x03, 0x08, 0x09

# Leaves X, Y, ISR, OSR, their counters, PINVAL and PINDIR different from their reset values, then waits.
USE = ("set x, 21\nset y, 9\nset pindirs, 31\nset pins, 31\npull block\nin x, 5\nout null, 3\nflag set, 6\n")
WAYS = {
    "in a long delay": "top: jmp top [15]",
    "with a push pending": "top: in y, 7\njmp top",         # autopush into a full RX FIFO
    "inside MEASURE": "measure 0\nhalt",
    "held by LATE": "nop\nhalt",
    "with a FLIP waiting": "nop\nout pins, 3\nhalt",
}
FAULTS = {"held by LATE": (9, 0xFF80), "with a FLIP waiting": (10, 0x81)}      # FAULT_AT, FAULT_CTL
NOT_REACHED = (5 << 8 | 63, 0x4382)
# Shows what is left: ISR and OSR with their counters, then X and Y through the FIFO.
PROBE = "push iffull noblock\npull ifempty noblock\nmov y, osr\nin null, 1\npush noblock\nin x, 16\npush noblock\nin y, 16\npush noblock\nhalt"
PORT = [(E0 + 4, 3), (E0 + 5, 7), (E0 + 6, 2), (E0 + 7, 5), (E0 + 9, 1), (E0 + 0x0A, 9), (E0 + 0x0B, 0x374),
        (E0 + 0x0C, 63 << 6 | 1), (E0 + 0x0D, 0x7F), (E0 + 0x0E, 3), (E0 + 0x0F, 4), (E0 + 0x10, 0xFFFF), (E0 + 0x11, 0xA5C3)]


async def ticks(b, n):
    for _ in range(n):
        await b.tick()


async def access(b, addr, data=None):
    """One host access, finished. A read is compared with the ISS, and returned."""
    got, n = [], len(b.iss_reads)
    if data is None:
        b.read(addr, got.append)
    else:
        b.write(addr, data)
    while not b.host_idle:
        await b.tick()
    await ticks(b, 2)
    if data is None:
        want = b.iss_reads[n][1]                            # after it come prefetches of the next address
        assert got == [want], f"read 0x{addr:02x}: rtl {got[0]:04x}, iss {want:04x}"
        return want


async def read_registers(b, addresses=(*range(4), *range(8, 12), *range(0x20, 0x39))):
    """By default the shared registers and engine 0."""
    for addr in addresses:
        await access(b, addr)


async def use(b, way, div=3):
    """Run engine 0 into the middle of something, with the fault slot and the capture unit in use too."""
    writes = image(0x80, "nop\n" + USE + WAYS[way]) + PORT + [(E0 + 2, div), (E0 + 3, 77)]
    await b.load(writes)
    b.lockstep(writes)
    if way == "with a FLIP waiting":
        await access(b, E0 + 0x0B, 0x37C)                   # autopull: the OUT waits for data
    at, ctl = FAULTS.get(way, NOT_REACHED)
    for addr, data in ((CAP_MASK, 0x1FFF), (CAP_CTRL, 3), (E0 + 0x16, at), (E0 + 0x17, ctl), (E0, 0xBEEF)):
        await access(b, addr, data)
    await access(b, CTRL, 1)
    b.uio, b.ui_hi = 0x35, 0xA8
    await ticks(b, 200)
    assert b.iss.eng[0].x == 21 and b.iss.flags == 0x40 and b.iss.eng[0].f_fired == (way in FAULTS)
    e = b.iss.eng[0]
    assert e.f_hold == (way == "held by LATE") and e.f_active == (way == "with a FLIP waiting")
    if way not in FAULTS:                                   # reads take longer than LATE holds
        await read_registers(b, (E0 + 1, *range(E0 + 0x12, E0 + 0x19)))


@cocotb.test()
async def test_reset_after_use(dut):
    """rst_n in the middle of everything gives the same chip as the first reset."""
    b = Bench(dut)
    await b.start()
    # program memory has no reset and is random at first: give both engines known words
    known = image(0x80, PROBE + "\nhalt" * 54) + image(0xC0, "halt\n" * 64)
    for way in WAYS:
        await use(b, way)
        await b.reset()
        await b.load(known)
        b.lockstep(known)
        await read_registers(b)
        await access(b, E0, 0x1234)
        await access(b, CTRL, 3)                            # runs with every setting at its reset value
        await ticks(b, 100)
        await read_registers(b, (0x20, 0x20, 0x20))
        await read_registers(b)
        await b.reset()


@cocotb.test()
async def test_restart_after_use(dut):
    """An engine restart clears the engine, whatever it was doing, and leaves its settings alone."""
    b = Bench(dut)
    await b.start()
    for way in WAYS:
        for ctrl in (4, 5):                                 # from a stopped and from a running engine
            await use(b, way)
            if ctrl == 4:
                await access(b, CTRL, 0)
            await access(b, CTRL, 4)
            await read_registers(b, (0x01, *range(0x20, 0x22), *range(0x32, 0x39)))
            for addr, word in image(0x80, "nop\n" + PROBE):
                await access(b, addr, word)
            await access(b, E0, 0x4321)
            await access(b, CTRL, 1)
            await ticks(b, 200)
            await read_registers(b, (0x20, 0x20, 0x20, 0x20, 0x33, 0x34))
            await b.reset()


@cocotb.test()
async def test_reads(dut):
    """Every address, 0 where nothing is mapped, and program memory of a running engine."""
    b = Bench(dut)
    await b.start()
    writes = image(0x80, "top: jmp top\n" + "halt\n" * 63) + image(0xC0, "halt\n" * 64)
    await b.load(writes)
    b.lockstep(writes)
    await access(b, FLAGS, 0xFFFF)
    for r, values in ((5, range(15, 20)), (7, range(8)), (8, (0x3F, 0x2F)), (2, (0, 1))):
        for v in values:                                    # counts above the limit are clamped
            await access(b, E0 + r, v)
            await access(b, E0 + r)
    for run in (0, 1):
        await access(b, CTRL, run)
        await read_registers(b, [a for a in range(0x80) if a not in (0x1F, 0x3F)])     # these two pop, isa.md 6.2
        await read_registers(b, range(0x80, 0x100, 9))


@cocotb.test()
async def test_owner_conflict_needs_the_same_pin(dut):
    b = Bench(dut)
    await b.start()
    writes = [(0x2D, 0x5555), (0x4D, 0x2AAA)]
    await b.load(writes)
    b.lockstep(writes)
    assert await access(b, 0x01) == 0


@cocotb.test()
async def test_mute_keeps_every_pin(dut):
    """MUTE on a write of ones to all pins, O0 included; then the same write unmuted."""
    b = Bench(dut)
    await b.start()
    writes = image(0x80, "top: mov pins, !null\nmov pins, null\njmp top") + [
        (E0 + 5, 16), (E0 + 0x0D, 0x7FFF), (E0 + 0x16, 0), (E0 + 0x17, 0x82)]
    await b.load(writes)
    b.lockstep(writes)
    await access(b, CTRL, 1)
    await ticks(b, 30)
    assert b.iss.eng[0].f_fired


@cocotb.test()
async def test_new_fault_ends_a_waiting_flip(dut):
    """FLIP has fired on an OUT that waits for data. A FAULT_CTL write ends it, so the data goes out unchanged."""
    b = Bench(dut)
    await b.start()
    writes = image(0x80, "out pins, 4\nhalt") + [
        (E0 + 5, 4), (E0 + 0x0B, 8), (E0 + 0x0D, 0xF), (E0 + 0x16, 0), (E0 + 0x17, 0x81)]
    await b.load(writes)
    b.lockstep(writes)
    await access(b, CTRL, 1)
    await access(b, E0 + 0x17, 0)
    await access(b, E0, 0x5000)
    await ticks(b, 20)
    assert b.iss.eng[0].pinval & 15 == 5

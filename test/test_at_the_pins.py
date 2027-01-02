"""What the host and the other chip must know about the pins: isa.md 1.2 (input skew), 4b (STOP), 4c (when the
capture unit marks a fault) and 6.5 (the host port during reset)."""
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

import bench as B
import protocols as P
from host_port import READ_HALF, WRITE_HALF, frame_bits, frame_pins
from test_dirty_state import access, ticks
from test_same_clock import E0, image
from test_targets import arm, pc_of, start

CTRL, STATUS, FLAGS, CAP_CTRL, CAP_MASK, CAP_DT = 0x00, 0x01, 0x03, 0x08, 0x09, 0x0A
SCL, SDA = 2, 3
LATE, FLIP, STOP = 0, 1, 3


async def frame(dut, bits, half=None, pins=None):
    """One SPI frame, pin by pin, without the simulator. Returns the words on MISO."""
    got = []
    for sck, mosi, csn, sample in pins or frame_pins(bits, half):
        await RisingEdge(dut.clk)
        dut.ui_in.value = sck | mosi << 1 | csn << 2
        await FallingEdge(dut.clk)
        if sample:
            got.append(dut.uo_out.value.to_unsigned() >> 7)
    return [int("".join(map(str, got[i:i + 16])), 2) for i in range(16, len(got) - 15, 16)]


# ------------------------------------------------------------------ STOP ----
@cocotb.test()
async def test_stop_holds_the_i2c_bus_until_a_restart(dut):
    """STOP in the middle of a byte leaves SCL low, for good. Clearing RUN changes nothing. A restart releases it."""
    b = await start(dut, lambda w: P.setup_i2c(w, 0, 60e6, 400e3, SCL), run=0)
    arm(0, pc_of("i2c_controller", "out pindirs"), 2, STOP)(b.write)
    b.write(CTRL, 1)
    b.write(E0, P.i2c_word(0x5A, start=True))

    async def bus(n):
        for _ in range(n):
            await b.tick()
            _, out, oe = b.pads
            b.uio = 0xFF & ~(oe & ~out)               # open drain with pull-ups
        return b.uio >> SCL & 1, b.uio >> SDA & 1
    while not b.iss.eng[0].f_fired:
        await bus(1)
    for _ in range(5):
        assert (await bus(1000))[0] == 0
    assert await access(b, STATUS) & 5 == 0           # neither running nor halted
    await access(b, CTRL, 0)
    assert (await bus(1000))[0] == 0
    await access(b, CTRL, 4)
    assert await bus(10) == (1, 1) and b.pads[2] == 0


# ------------------------------------------------------------------ inputs ----
@cocotb.test()
async def test_wait_pat_sees_skew(dut):
    """01 -> 10 never passes 11 when both pads change together. One clk apart it does, and WAIT PAT matches."""
    b = B.Bench(dut)
    await b.start()
    for skew, matches in ((0, False), (1, True)):
        writes = image(0x80, "wait 1 pat\nset pins, 1\nhalt") + [(E0 + 7, 1), (E0 + 0x0D, 1), (E0 + 0x11, 0b1100 << 8 | 0b1100)]
        await b.load(writes)
        b.lockstep(writes)
        b.uio = 0b0100
        await access(b, CTRL, 1)
        await ticks(b, 20)
        if skew:
            b.uio = 0b1100
            await ticks(b, skew)
        b.uio = 0b1000
        await ticks(b, 20)
        assert (await access(b, STATUS) >> 2 & 1) == matches
        await b.reset()


# ------------------------------------------------------------------ capture ----
@cocotb.test()
async def test_capture_mark_is_4_clks_before_the_pin(dut):
    """The output is wired straight back to the input. The mark is the clk in which the engine begins the instruction;
    its pin change is recorded 4 clks later. After LATE, ARG ticks more."""
    b = B.Bench(dut)
    await b.start()
    for kind, arg, div, gap in ((FLIP, 0, 1, 4), (FLIP, 0, 7, 4), (LATE, 5, 1, 9), (LATE, 5, 7, 39)):
        level = int(kind == LATE)
        await b.load(image(0x80, f"set pindirs, 1\nset pins, 0 [15]\nset pins, {level}\nhalt") + [
            (E0 + 2, div), (E0 + 7, 1), (E0 + 0x0D, 1), (CAP_MASK, 1), (CAP_CTRL, 3),
            (E0 + 0x16, 2), (E0 + 0x17, arg << 8 | 0x80 | kind), (CTRL, 1)])
        for _ in range(400):
            await FallingEdge(dut.clk)
            dut.uio_in.value = dut.uio_out.value.to_unsigned() & dut.uio_oe.value.to_unsigned()
        records = []
        for _ in range(2):
            records.append(await frame(dut, frame_bits(0, CAP_DT, 2), READ_HALF))
        marks, pins = [r[1] >> 14 for r in records], [r[1] & 1 for r in records]
        assert marks == [1, 0] and pins == [0, 1], "first the mark, then the pin"
        assert records[1][0] == gap, (kind, arg, div, records[1][0])
        await b.reset()


# ------------------------------------------------------------------ reset and the host port ----
REG, VALUE = 0x2D, 0xA5C3                             # OWN of engine 0


@cocotb.test()
async def test_reset_in_any_clock_of_a_frame(dut):
    """Reset begins in every clock of a write in turn. CSn goes high and SCK low before it ends. Nothing is left:
    the register is at its reset value and the next frame works."""
    b = B.Bench(dut)
    await b.start()
    pins = list(frame_pins(frame_bits(1, REG, [0xFFFF, 0xFFFF]), WRITE_HALF))
    for k in range(1, len(pins)):
        await frame(dut, None, pins=pins[:k])
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 1)
        dut.ui_in.value = 0b100
        await ClockCycles(dut.clk, 3)
        dut.rst_n.value = 1
        await ClockCycles(dut.clk, 4)
        if k % 2:
            assert await frame(dut, frame_bits(0, REG, 2), READ_HALF) == [0, 0], k       # OWN and T_LO
        await frame(dut, frame_bits(1, REG, [VALUE]), WRITE_HALF)
        assert await frame(dut, frame_bits(0, REG, 1), READ_HALF) == [VALUE], k


@cocotb.test()
async def test_first_frame_after_reset(dut):
    """CSn must stay high for 4 clks after rst_n rises. Then the first frame is complete, whatever the phase."""
    b = B.Bench(dut)
    await b.start()
    for gap in range(4, 12):
        for value in (VALUE, 0):
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)
            dut.rst_n.value = 1
            await ClockCycles(dut.clk, gap)
            await frame(dut, frame_bits(1, REG, [value]), WRITE_HALF)
            assert await frame(dut, frame_bits(0, REG, 1), READ_HALF) == [value], gap


@cocotb.test()
async def test_reset_with_csn_low_reads_a_wrong_header(dut):
    """Why the rule exists: reset ends while CSn is low, and the rest of the frame is taken for a new one."""
    b = B.Bench(dut)
    await b.start()
    rest = list(frame_pins(frame_bits(1, FLAGS, [0x00AA]), WRITE_HALF))     # the tail of some longer frame
    dut.ui_in.value = 0                                # CSn low
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 6)
    await frame(dut, None, pins=rest)
    assert await frame(dut, frame_bits(0, FLAGS, 1), READ_HALF) == [0xAA]

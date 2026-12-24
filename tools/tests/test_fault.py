"""Fault slot (isa.md 4b)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import tock_rand  # noqa: E402
import tock_trace as T  # noqa: E402
from tock_asm import assemble  # noqa: E402
from tock_iss import (Chip, ENG_BASE, F_FLIP, F_LATE, F_MUTE, F_STOP, R_FAULT_AT, R_FAULT_CTL,  # noqa: E402
                      R_FAULT_STAT, R_FIFO, R_OUT_BASE, R_OUT_COUNT, R_SET_BASE, R_SET_COUNT, R_SHIFTCTRL, R_SIDE)

B = ENG_BASE[0]
# pc0: set pin0 and side pin1; pc1: clear pin0; pc2: nop [1]
PROG = ".side_set 1\nset pins, 1 side 1\nset pins, 0 side 0\nnop side 0 [1]"


def build(prog=PROG, fault=None, extra=()):
    chip = Chip()
    chip.load(0, assemble(prog))
    for r, v in [(R_SET_BASE, 0), (R_SET_COUNT, 1), (R_SIDE, 1 << 4 | 1), (R_OUT_COUNT, 1), *extra]:
        chip.write(B + r, v)
    if fault:
        pc, skip, kind, arg = fault
        chip.write(B + R_FAULT_AT, skip << 8 | pc)
        chip.write(B + R_FAULT_CTL, arg << 8 | 0x80 | kind)
    chip.write(0x00, 1)
    return chip


def pins(chip, n):
    """(pinval, pc) after each of n clocks."""
    out = []
    for _ in range(n):
        chip.step()
        out.append((chip.eng[0].pinval, chip.eng[0].pc))
    return out


def test_disarmed_slot_changes_nothing():
    assert pins(build(), 20) == pins(build(fault=None, extra=[(R_FAULT_AT, 0x0000), (R_FAULT_CTL, 0x0901)]), 20)


def test_flip_inverts_main_write_but_not_side_set():
    chip = build(fault=(0, 0, F_FLIP, 0))
    assert pins(chip, 1) == [(0b10, 1)]                      # pin0 flipped to 0, side pin still 1
    assert chip.read(B + R_FAULT_STAT) == 0b10


def test_mute_drops_main_write_and_side_set():
    chip = build(fault=(0, 0, F_MUTE, 0))
    assert pins(chip, 1) == [(0, 1)]


def test_skip_counts_runs():
    chip = build(fault=(0, 2, F_MUTE, 0))                    # third pass of pc0
    seen = [p for p, pc in pins(chip, 4 * 64) if pc == 1]    # wrap is at 63, rest is jmp 0
    assert chip.eng[0].f_fired and chip.eng[0].f_skip == 0 and seen[0] == 0b11


@pytest.mark.parametrize("n", [0, 1, 5])
def test_late_holds_n_ticks(n):
    chip = build(fault=(0, 0, F_LATE, n))
    trace = pins(chip, n + 1)
    assert trace[:n] == [(0, 0)] * n and trace[n] == (0b11, 1)


def test_stop_freezes_and_resumes():
    chip = build(fault=(1, 0, F_STOP, 0))
    pins(chip, 10)
    e = chip.eng[0]
    assert (e.run, e.halted, e.pc, e.pinval) == (False, False, 1, 0b11)
    chip.write(0x00, 1)
    assert pins(chip, 1) == [(0, 2)]


def test_flip_survives_autopull_stall():
    chip = build(".side_set 1\nout pins, 1 side 0", (0, 0, F_FLIP, 0), [(R_SHIFTCTRL, 0b1010), (R_OUT_BASE, 0)])
    pins(chip, 5)
    assert chip.eng[0].f_active
    chip.write(B + R_FIFO, 0)                                # data bit 0, flipped to 1
    pins(chip, 1)
    assert chip.eng[0].pinval == 1 and not chip.eng[0].f_active


def test_fires_once_and_rearm():
    chip = build(fault=(2, 0, F_STOP, 0))
    pins(chip, 5)
    chip.write(0x00, 1)
    pins(chip, 500)
    assert chip.eng[0].run
    chip.write(B + R_FAULT_CTL, 0x80 | F_STOP)
    pins(chip, 500)
    assert not chip.eng[0].run


def test_exclude_fault_leaves_the_case_otherwise_unchanged():
    on, off = tock_rand.make_case(9), tock_rand.make_case(9, exclude=("fault",))
    assert [e["words"] for e in on["engines"]] == [e["words"] for e in off["engines"]]
    assert all(r["e0.f_armed"] == 0 for r in T.parse(T.trace_lines(off)))


@pytest.mark.parametrize("skip", [0, 1, 255])
def test_skip_values(skip):
    chip = build("nop", (0, skip, F_STOP, 0))
    chip.run_cycles(skip)
    assert chip.eng[0].run
    chip.run_cycles(1)
    assert not chip.eng[0].run


def test_late_255_and_stop_during_hold():
    chip = build("set pins, 1", (0, 0, F_LATE, 255), [(R_SET_COUNT, 1), (R_SIDE, 0)])
    chip.run_cycles(100)
    chip.write(0x00, 0)
    chip.run_cycles(50)
    chip.write(0x00, 1)
    chip.run_cycles(155)
    assert chip.eng[0].pinval == 0
    chip.run_cycles(1)
    assert chip.eng[0].pinval == 1


@pytest.mark.parametrize("prog", ["wait 1 gpio 0", "halt"])
def test_late_on_wait_and_halt(prog):
    chip = build(prog, (0, 0, F_LATE, 3), [(R_SIDE, 0)])
    chip.run_cycles(3)
    assert chip.eng[0].run and not chip.eng[0].halted and not chip.eng[0].stalling
    chip.run_cycles(1)
    assert chip.eng[0].halted if prog == "halt" else chip.eng[0].stalling


def test_stalled_instruction_is_never_hit():
    chip = build("wait 1 gpio 0", None, [(R_SIDE, 0)])
    chip.run_cycles(3)
    chip.write(B + R_FAULT_CTL, 0x80 | F_STOP)
    chip.run_cycles(20)
    assert chip.eng[0].run and chip.eng[0].f_armed


def test_fault_on_wrap_top():
    chip = build("nop\nset pins, 1", (1, 1, F_MUTE, 0), [(R_SET_COUNT, 1), (R_SIDE, 0)])
    chip.run_cycles(3)
    assert chip.eng[0].pc == 1 or chip.eng[0].pc == 3
    assert chip.eng[0].f_skip == 0


def test_restart_clears_the_slot():
    chip = build(fault=(1, 3, F_LATE, 9))
    chip.write(0x00, 0b0101)
    e = chip.eng[0]
    assert (e.f_armed, e.f_skip, e.f_arg, e.f_pc) == (0, 0, 0, 0)


def test_mute_survives_autopull_stall():
    chip = build(".side_set 1\nout pins, 1 side 0", (0, 0, F_MUTE, 0), [(R_SHIFTCTRL, 0b1010), (R_OUT_BASE, 0)])
    chip.run_cycles(5)
    chip.write(B + R_FIFO, 1)
    chip.run_cycles(1)
    assert chip.eng[0].pinval == 0 and chip.eng[0].osr_cnt == 1      # no write, but the shift happened


def test_stop_and_run_write_in_the_same_clock():
    chip = build(fault=(0, 0, F_STOP, 7))
    chip.step((1, 0x00, 1))
    e = chip.eng[0]
    assert (e.run, e.halted, e.f_fired, e.f_arg, e.f_active, e.pc) == (True, False, 1, 7, 0, 0)


@pytest.mark.parametrize("prog,bit,setup", [("push noblock", 1 << 2, 4), (".word_illegal", 1 << 0, 0)])
def test_error_raised_in_the_clock_of_its_w1c_stays_set(prog, bit, setup):
    word = 0xE140 if prog == ".word_illegal" else assemble(prog)["words"][0]      # SYS sub 5 = reserved
    chip = Chip()
    chip.load(0, {"origin": 0, "words": [word], "wrap_bottom": 0, "wrap_top": 0, "side_count": 0})
    chip.write(0x00, 1)
    chip.run_cycles(setup + 2)                   # the error bit is already set
    assert chip.peek(0x02) == bit
    chip.step((1, 0x02, 0x95))
    assert chip.peek(0x02) == bit
    chip.write(0x00, 0)
    chip.step((1, 0x02, bit))                    # nothing raised now: the W1C clears it
    assert chip.peek(0x02) == 0

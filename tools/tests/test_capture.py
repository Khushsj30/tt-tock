"""Capture unit (isa.md 4c)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tock_asm import assemble  # noqa: E402
from tock_iss import (Chip, ENG_BASE, F_FLIP, A_CAP_CTRL, A_CAP_DT, A_CAP_MASK, A_CAP_PINS, A_ERR,  # noqa: E402
                      A_STATUS, R_FAULT_AT, R_FAULT_CTL)


def chip_with(mask=1, ctrl=1):
    c = Chip()
    c.write(A_CAP_MASK, mask)
    c.write(A_CAP_CTRL, ctrl)
    return c


def records(c):
    out = []
    while c.peek(A_CAP_CTRL) >> 8:
        out.append((c.read(A_CAP_DT), c.read(A_CAP_PINS)))
    return out


def test_first_record_then_watched_edges_only():
    c = chip_with(mask=1)
    c.run_cycles(10)
    c.uio_in = 2                      # not watched
    c.run_cycles(5)
    c.uio_in = 3                      # watched
    c.run_cycles(5)
    assert records(c) == [(0, 0), (17, 3)]      # 15 clks to the pad change, 2 through the synchronizer
    assert c.read(A_CAP_DT) == 0 and c.read(A_CAP_PINS) == 0


def test_dt_saturation_makes_a_record():
    c = chip_with()
    c.run_cycles(0xFFFF + 2)
    assert records(c) == [(0, 0), (0xFFFF, 0)]


def test_overflow_stops_and_keeps_the_first_records():
    c = chip_with()
    for i in range(30):
        c.uio_in ^= 1
        c.run_cycles(4)
    assert c.peek(A_CAP_CTRL) == 16 << 8 and c.peek(A_ERR) == 1 << 6
    assert c.peek(A_STATUS) >> 5 == 4
    assert len(records(c)) == 16


def test_start_at_fault_marks_the_engine():
    c = chip_with(ctrl=3)
    c.load(0, assemble("nop [7]\nnop\nhalt"))
    c.write(ENG_BASE[0] + R_FAULT_AT, 1)
    c.write(ENG_BASE[0] + R_FAULT_CTL, 0x80 | F_FLIP)
    c.run_cycles(20)
    assert c.peek(A_CAP_CTRL) >> 8 == 0
    c.write(0x00, 1)
    c.run_cycles(20)
    assert records(c) == [(0, 1 << 14)]


def test_restart_of_capture_and_empty():
    c = chip_with()
    c.run_cycles(3)
    c.write(A_CAP_CTRL, 1)            # clears `started`, keeps the records
    c.run_cycles(3)
    assert records(c) == [(0, 0), (0, 0)]
    c.run_cycles(1)
    c.write(A_CAP_CTRL, 4)
    assert c.peek(A_CAP_CTRL) == 0

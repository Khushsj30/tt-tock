"""i2c_target samples SDA and SCL with one instruction, but each goes through its own synchronizer (isa.md 1.2).
How long must the controller hold SDA after SCL falls, if one of them is seen 1 clk late?"""
from collections import deque

import pytest
from test_protocols import CLK, Host
import protocols as P
from protocol_models import I2cController
from tock_iss import Chip

DATA = [0xA5, 0x00, 0xFF, 0x5A]


def transfer(hold, late, phase, bus_hz=400e3):
    """late: which line the chip sees 1 clk late. True if every byte arrived and was acknowledged."""
    chip = Chip()
    P.setup_i2c_target(chip.write, 0, 0x53)
    chip.write(P.CTRL, 1)
    host, ctl = Host(chip), I2cController([[("W", 0x53, DATA)], [("W", 0x53, DATA)]], CLK, bus_hz, hold)
    past, drv = deque([(1, 1)] * 2, maxlen=2), (False, False)
    for t in range(30000):
        _, _, oe = chip.step()
        scl, sda = int(not (oe >> 5 & 1 or drv[0])), int(not (oe >> 4 & 1 or drv[1]))
        past.append((scl, sda))
        seen = past[-1 - (late == "scl")][0], past[-1 - (late == "sda")][1]
        chip.uio_in = seen[1] << 4 | seen[0] << 5
        if t >= phase:
            drv = ctl.step(scl, sda)
        host.step()
        if ctl.done:
            break
    return ctl.log == [("W", [True] * 5)] * 2 and host.got == [0xA6, *DATA] * 2


@pytest.mark.parametrize("late", [None, "scl", "sda"])
def test_two_clks_of_hold_are_enough(late):
    for hold in (2, 3, 18):
        for phase in range(12):
            assert transfer(hold, late, phase), (hold, phase)


def test_without_hold_skew_can_break_it():
    """The limit in docs/programs.md: SDA changes with SCL, and SCL is seen 1 clk late, so SDA seems to change first."""
    assert all(transfer(0, None, p) for p in range(12))
    assert not all(transfer(0, "scl", p) for p in range(12))

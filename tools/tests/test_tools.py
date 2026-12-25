"""Fast unit tests for the assembler and ISS (no simulator needed).
Run: python3 -m pytest tools/tests -q
"""
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "examples"))
from tock_asm import assemble, AsmError  # noqa: E402
from tock_iss import Chip, ENG_BASE, R_IN_BASE, R_T_LO, R_T_MID, R_T_HI, R_SHIFTCTRL, R_FIFO, R_MCOUNT  # noqa: E402


def words(src):
    return assemble(src)["words"]


# ---- encodings against the isa.md section 2.1 table ---------------------
@pytest.mark.parametrize("src,word", [
    ("jmp 5", 0x0005),
    ("jmp x--, 4 [6]", 0x0C84),
    ("jmp merr, 63", 0x01FF),
    ("wait 1 pin 3", 0x2143),
    ("wait 0 pat", 0x20C0),
    ("in pins, 16", 0x4000),
    ("out pc, 6", 0x6146),
    ("pull block", 0x8140),
    ("push iffull noblock", 0x8080),
    ("mov x, !y", 0xA052),
    ("mov isr, ::mcount", 0xA167),
    ("set pins, 1 [7]", 0xCE01),
    ("measure 2, bit", 0xE00A),
    ("measure 0, bitinv", 0xE028),
    ("measure 1, class", 0xE011),
    ("flag clr, 3", 0xE063),
    ("resync half", 0xE0A0),
    ("halt", 0xE0C0),
    ("nop", 0xE100),
])
def test_encoding(src, word):
    assert words(src) == [word]


def test_side_set_field():
    assert words(".side_set 1\nnop side 1 [7]") == [0xE100 | (0b1111 << 9)]
    assert words(".side_set 2\nnop side 2 [3]") == [0xE100 | (0b1011 << 9)]


@pytest.mark.parametrize("src", [
    "jmp 64", "set x, 32", "in pins, 17", "nop [16]", ".side_set 1\nnop [8] side 0",
    ".side_set 1\nnop", "nop side 1", "measure 8", "bogus", "wait 1 flag 8",
])
def test_errors(src):
    with pytest.raises(AsmError):
        assemble(src)


def test_wrap_and_labels():
    img = assemble("a: nop\n.wrap_target\nb: nop\nnop\n.wrap\nnop")
    assert (img["wrap_bottom"], img["wrap_top"], img["labels"]["b"]) == (1, 2, 1)


# ---- ISS -----------------------------------------------------------------
def test_uart_tx_decodes():
    import run_uart_tx
    sys.argv = ["x"]
    assert run_uart_tx.main() == 0


def _measure_chip(t_lo, t_mid, t_hi):
    chip = Chip()
    prog = assemble(".wrap_target\nwait 1 gpio 0\nmeasure 0, class\nwait 0 gpio 0\n.wrap")
    chip.load(0, prog)
    E = ENG_BASE[0]
    for r, v in [(R_IN_BASE, 0), (R_T_LO, t_lo), (R_T_MID, t_mid), (R_T_HI, t_hi),
                 (R_SHIFTCTRL, (2 << 4) | 0b100)]:   # autopush every 2 bits, shift left
        chip.write(E + r, v)
    chip.write(0x00, 1)
    return chip


@pytest.mark.parametrize("width,cls", [(2, 0), (5, 1), (10, 1), (11, 2), (20, 2), (21, 3), (40, 3)])
def test_measure_classes(width, cls):
    """High pulse of `width` clocks on uio_in[0]; thresholds 4/10/20 ticks, 1 tick = 1 clk.
    After 'wait 1', MEASURE starts one tick into the pulse, so W = width - 1 (isa.md 4, alignment)."""
    chip = _measure_chip(4, 10, 20)
    chip.run_cycles(10)
    chip.uio_in = 1
    chip.run_cycles(width)
    chip.uio_in = 0
    chip.run_cycles(40)
    assert chip.read(ENG_BASE[0] + R_FIFO) == cls
    expect_w = min(width - 1, 20)
    assert chip.read(ENG_BASE[0] + R_MCOUNT) == expect_w

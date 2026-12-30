"""Wrong programs the assembler must refuse, with the line and a message that says what is wrong."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tock_asm import AsmError, assemble  # noqa: E402

BAD = [
    ("a:\n.origin 5\njmp a", 2, "before labels"),           # used to jump to the wrong address
    (".wrap_target\n.origin 5\nnop", 2, "before labels"),
    (".origin -1\nnop", 1, "0-63"),
    ("nop\n.wrap\n.wrap_target\nnop", 4, "must come before"),
    (".side_set\nnop", 1, "takes 1"),
    (".define a\nnop", 1, "takes 2"),
    (".program a\n.program b\nnop", 2, "twice"),
    (".side_set 1\n.side_set 0\nnop", 2, "twice"),
    (".define a 1\n.define A 2\nnop", 2, "twice"),
    ("nop\n.wrap\nnop\n.wrap", 4, "twice"),
    ("push block noblock", 1, "contradicts"),
    ("set x,,1", 1, "empty operand"),
    ("; nothing here", 1, "no instructions"),
    ("nop\n[3]", 2, "without an instruction"),
    ("loop: jmp x-- loop", 1, "missing comma"),
    ("jmp nowhere", 1, "unknown label"),
    ("nop 3", 1, "nop [3]"),
    (".define 3 4\nset x, 3", 1, "not a name"),
    (".define a 3\na: jmp a", 2, "both a label"),
    ("nop\n" * 65, 65, "too long"),
]


@pytest.mark.parametrize("src, line, words", BAD)
def test_refused(src, line, words):
    with pytest.raises(AsmError) as e:
        assemble(src)
    assert e.value.lineno == line and words in str(e.value)


def test_unknown_override_is_refused():
    with pytest.raises(AsmError, match="idel"):
        assemble(".define idle 1\nset x, idle", {"IDEL": 0})
    assert assemble(".define idle 1\nset x, idle", {"IDLE": 0})["words"] == assemble("set x, 0")["words"]


def test_delay_may_touch_side():
    assert assemble(".side_set 1\nnop side 1[3]")["words"] == assemble(".side_set 1\nnop side 1 [3]")["words"]


def test_label_after_origin():
    assert assemble(".origin 5\na: jmp a")["words"][0] & 0x3F == 5

"""tools/draw_protocols.py: the list, the round number and the draw."""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import draw_protocols as D  # noqa: E402


def test_list():
    names = D.candidates()
    assert len(names) == len(set(names)) == 30 and names == sorted(names)


def test_round_is_the_first_at_or_after_the_time():
    at = lambda s: D.drand_round(datetime.datetime.fromtimestamp(s, datetime.timezone.utc))
    assert [at(D.GENESIS + s) for s in (0, 1, 2, 3, 4)] == [1, 2, 2, 2, 3]


def test_draw_depends_only_on_the_number():
    names = D.candidates()
    a = D.draw("00" * 32, names)
    assert len(set(a)) == 8 and a == D.draw("00" * 32, names[::-1]) and a != D.draw("01" * 32, names)

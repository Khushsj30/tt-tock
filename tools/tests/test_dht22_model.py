"""Self-test of test/dht22_model.py with a plain Python host, so the model is checked before TOCK uses it."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "test"))
from dht22_model import Dht22, frame  # noqa: E402

CLK = 1e6                                             # 1 clk = 1 us


def run(model, low_us=1000, total_us=12000):
    """Pull low, release, then return the durations of every high pulse that ended with a falling edge."""
    highs, level_for, last = [], 0, 1
    for t in range(total_us):
        line = model.step(t < low_us)
        if line == last:
            level_for += 1
        else:
            if last == 1 and t > low_us:
                highs.append(level_for)
            level_for, last = 1, line
    return highs


def decode(highs):
    bits = [int(h > 45) for h in highs[-40:]]
    return [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, 40, 8)]


def test_manual_examples():
    assert frame(65.8, 26.9)[:4] == [0x02, 0x92, 0x01, 0x0D]
    assert frame(65.8, -10.1)[2:4] == [0x80, 0x65]


@pytest.mark.parametrize("corner", [0, 1, 2])
def test_read_at_every_corner(corner):
    m = Dht22(CLK, 65.2, -10.1, corner)
    highs = run(m)
    assert decode(highs) == frame(65.2, -10.1) and m.frames == 1 and not m.errors


def test_start_too_short_is_reported_and_ignored():
    m = Dht22(CLK)
    assert run(m, low_us=500) == [] and m.errors


def test_faults():
    assert run(Dht22(CLK, fault="silent")) == []
    bad = decode(run(Dht22(CLK, fault="checksum")))
    assert sum(bad[:4]) & 0xFF != bad[4]
    assert len(run(Dht22(CLK, fault=("dies", 17)))) < 20

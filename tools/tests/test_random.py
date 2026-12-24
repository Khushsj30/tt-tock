"""Generator, trace format, host-port rules (isa.md 6.3/6.4) and the tap list."""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
for d in ("tools", "test"):
    sys.path.insert(0, os.path.join(ROOT, d))
import tock_rand  # noqa: E402
import tock_trace as T  # noqa: E402
from host_port import HOST_LATENCY, HostPortModel, frame_bits, frame_pins  # noqa: E402
from tock_iss import Chip, ENG_BASE, R_FIFO  # noqa: E402


def test_same_seed_same_trace():
    case = tock_rand.make_case(3, cycles=500)
    assert T.digest(case) == T.digest(tock_rand.make_case(3, cycles=500))
    assert T.digest(case) != T.digest(tock_rand.make_case(4, cycles=500))


def test_trace_round_trip():
    case = tock_rand.make_case(5, cycles=200)
    rows = list(T.parse(T.trace_lines(case)))
    for row, (t, ui, uio, snap) in zip(rows, T.run_case(case), strict=True):
        assert row == {"cycle": t, "ui_in": ui, "uio_in": uio, **snap}
        assert T.unpack(T.pack(snap)) == snap


def test_coverage_is_reached():
    total = sum((tock_rand.cover(tock_rand.make_case(s)) for s in range(200)), start=tock_rand.Counter())
    missed = [b for b in tock_rand.coverage_bins() if not total[b]]
    assert len(missed) <= 2, missed


def test_exclude_measure():
    words = [w for s in range(20) for e in tock_rand.make_case(s, exclude=("measure",))["engines"]
             for w in e["words"]]
    assert not [w for w in words if w >> 13 == 7 and (w >> 6 & 7) == 0]


def test_taps_match_columns():
    for name, expect_width in (("taps.vh", sum(w for _, w, _ in T.COLUMNS)),):
        src = open(os.path.join(ROOT, "test", name)).read()
        assert re.findall(r"//\s*\d+\s+(\S+)\s*$", src, re.M) == T.NAMES
        assert f"wire [{expect_width - 1}:0] tap_state" in src


def test_host_port_latency_and_burst():
    port, events, rises, prev = HostPortModel(), [], [], 0
    for t, (sck, mosi, csn, _) in enumerate(frame_pins(frame_bits(1, 0x80, [0x1234, 0xBEEF]), 2)):
        if sck and not prev:
            rises.append(t)
        prev = sck
        ev = port.step(sck, mosi, csn)
        if ev:
            events.append((t, ev))
    assert [e for _, e in events] == [(1, 0x80, 0x1234), (1, 0x81, 0xBEEF)]
    assert [t for t, _ in events] == [rises[31] + HOST_LATENCY, rises[47] + HOST_LATENCY]


def test_same_clock_fifo_rules():
    chip, fifo = Chip(), ENG_BASE[0] + R_FIFO
    chip.load(0, {"origin": 0, "words": [0x8140], "wrap_bottom": 0, "wrap_top": 0, "side_count": 0})  # pull
    for v in range(4):
        chip.write(fifo, v)
    chip.write(0x00, 1)
    chip.step((1, fifo, 99))                 # full at the start of the clk: push dropped, pop happens
    assert chip.eng[0].txf == [1, 2, 3]
    chip.step((1, fifo, 5))
    assert chip.eng[0].txf == [2, 3, 5]


def _one_word_chip(word):
    chip = Chip()
    chip.load(0, {"origin": 0, "words": [word], "wrap_bottom": 0, "wrap_top": 0, "side_count": 0})
    return chip


def test_config_readback_is_clamped():
    chip, b = Chip(), ENG_BASE[0]
    for r, written, stored in [(0x02, 0, 1), (0x05, 31, 16), (0x07, 7, 5), (0x08, 0x3A, 0x2A),
                               (0x0B, 0xFFFF, 0x0FFF), (0x0C, 0xFFFF, 0x0FFF), (0x11, 0xA55A, 0xA55A)]:
        chip.write(b + r, written)
        assert chip.peek(b + r) == stored, hex(r)
    assert chip.peek(0x00) == 0 and chip.peek(0x70) == 0


def test_imem_reads_zero_while_running():
    chip = _one_word_chip(0x0000)                # jmp 0
    chip.write(0x81, 0xBEEF)
    assert chip.peek(0x81) == 0xBEEF
    chip.write(0x00, 1)
    assert chip.peek(0x81) == 0


def test_halt_and_run_write_in_the_same_clock():
    chip = _one_word_chip(0xE0C0)                # halt
    chip.write(ENG_BASE[0] + 0x02, 5)            # DIV_INT
    chip.write(0x00, 1)
    chip.step((1, 0x00, 1))
    e = chip.eng[0]
    assert (e.run, e.halted, e.div_cnt) == (True, False, 0)


def test_stop_mid_delay_then_resume():
    chip = _one_word_chip(0xE100 | 5 << 9)       # nop [5]
    chip.write(0x00, 1)
    chip.run_cycles(3)
    left = chip.eng[0].delay_cnt
    chip.write(0x00, 0)
    chip.run_cycles(10)
    assert chip.eng[0].delay_cnt == left > 0
    chip.write(0x00, 1)
    chip.step()
    assert chip.eng[0].delay_cnt == left - 1

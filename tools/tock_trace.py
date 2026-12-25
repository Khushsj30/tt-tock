#!/usr/bin/env python3
"""TOCK trace format and testcase runner (docs/trace-format.md).

A trace has one line per clk: the state at the START of that clock. COLUMNS is the
only definition of what is in it. The lockstep test compares the RTL by column
name, so adding or removing state means editing COLUMNS here and the tap list in
test/rtl_taps.py, nothing else.

    python3 tools/tock_trace.py 7            # trace of random seed 7 to stdout
    python3 tools/tock_trace.py 7 --digest   # its SHA-256 only
"""
import argparse
import hashlib
import sys

from tock_iss import Chip, ENG_BASE, IMEM_BASE

TRACE_VERSION = 3

# (name, width in bits, getter)
PIN_COLUMNS = [
    ("uo_out", 7, lambda c: c.pad[0]),          # uo_out[6:0]; bit 7 is host MISO, not traced
    ("uio_out", 8, lambda c: c.pad[1]),
    ("uio_oe", 8, lambda c: c.pad[2]),
]
CHIP_COLUMNS = [
    ("flags", 8, lambda c: c.flags),
    ("err", 7, lambda c: c.err),
    ("cap_en", 1, lambda c: c.cap_en), ("cap_started", 1, lambda c: c.cap_started),
    ("cap_level", 5, lambda c: len(c.capf)), ("cap_dt", 16, lambda c: c.cap_dt),
]
ENGINE_COLUMNS = [
    ("run", 1, lambda g: g.run), ("halted", 1, lambda g: g.halted),
    ("pc", 6, lambda g: g.pc), ("delay", 4, lambda g: g.delay_cnt),
    ("x", 16, lambda g: g.x), ("y", 16, lambda g: g.y),
    ("isr", 16, lambda g: g.isr), ("isr_cnt", 5, lambda g: g.isr_cnt),
    ("osr", 16, lambda g: g.osr), ("osr_cnt", 5, lambda g: g.osr_cnt),
    ("pinval", 16, lambda g: g.pinval), ("pindir", 16, lambda g: g.pindir),
    ("tx_level", 3, lambda g: len(g.txf)), ("rx_level", 3, lambda g: len(g.rxf)),
    ("mcount", 16, lambda g: g.mcount), ("mclass", 2, lambda g: g.mclass),
    ("f_armed", 1, lambda g: g.f_armed), ("f_fired", 1, lambda g: g.f_fired), ("f_hold", 1, lambda g: g.f_hold), ("f_active", 1, lambda g: g.f_active),
    ("f_skip", 8, lambda g: g.f_skip), ("f_arg", 8, lambda g: g.f_arg),
]


def _engine_getter(e, f):
    return lambda c: f(c.eng[e])


COLUMNS = PIN_COLUMNS + CHIP_COLUMNS + [
    (f"e{e}.{n}", w, _engine_getter(e, f)) for e in (0, 1) for n, w, f in ENGINE_COLUMNS]
NAMES = [n for n, _, _ in COLUMNS]


def snapshot(chip):
    """{column: value} at the start of the coming clock. Call before chip.step()."""
    return {n: int(f(chip)) for n, _, f in COLUMNS}


def pack(snap):
    """All columns as one integer, first column in the top bits: the order of `tap_state` in test/tb.v."""
    v = 0
    for n, w, _ in COLUMNS:
        v = v << w | snap[n]
    return v


def unpack(v):
    out = {}
    for n, w, _ in reversed(COLUMNS):
        out[n], v = v & ((1 << w) - 1), v >> w
    return out


def header():
    return [f"# tock-trace {TRACE_VERSION}", "# cycle ui_in uio_in " + " ".join(NAMES)]


def line(cycle, ui_in, uio_in, snap):
    return (f"{cycle} {ui_in:02x} {uio_in:02x} "
            + " ".join(f"{snap[n]:0{(w + 3) // 4}x}" for n, w, _ in COLUMNS))


def parse(lines):
    """Yield {column: value} per clock (plus cycle, ui_in, uio_in). Columns come from the header."""
    cols = None
    for ln in lines:
        if ln.startswith("# cycle"):
            cols = ln[2:].split()
        elif ln.startswith("# tock-trace"):
            if int(ln.split()[2]) != TRACE_VERSION:
                raise ValueError("trace version mismatch: " + ln.strip())
        elif ln.strip():
            vals = ln.split()
            yield {c: int(v, 10 if c == "cycle" else 16) for c, v in zip(cols, vals, strict=True)}


def config_writes(case):
    """All (addr, data) writes that set up a testcase, IMEM first. Same order for ISS and SPI."""
    out = []
    for e, eng in enumerate(case["engines"]):
        out += [(IMEM_BASE[e] + i, w) for i, w in enumerate(eng["words"])]
        out += [(ENG_BASE[e] + int(r), v) for r, v in eng["regs"].items()]
    return out


def run_case(case, chip=None):
    """Run a testcase on the ISS; yield (cycle, ui_in, uio_in, snapshot) per clock.
    Config is written through the backdoor, so cycle 0 is the first clock with it in place."""
    chip = chip or Chip()
    for a, v in config_writes(case):
        chip.write(a, v)
    host = {ev[0]: tuple(ev[1:]) for ev in case["host"]}
    stim = {ev[0]: ev[1:] for ev in case["stim"]}
    for t in range(case["cycles"]):
        if t in stim:
            chip.ui_in, chip.uio_in = stim[t]
        yield t, chip.ui_in, chip.uio_in, snapshot(chip)
        chip.step(host.get(t))


def trace_lines(case):
    yield from header()
    for row in run_case(case):
        yield line(*row)


def digest(case):
    h = hashlib.sha256()
    for ln in trace_lines(case):
        h.update(ln.encode() + b"\n")
    return h.hexdigest()


def main():
    from tock_rand import make_case
    ap = argparse.ArgumentParser(description="ISS trace of a random testcase")
    ap.add_argument("seed", type=int)
    ap.add_argument("--digest", action="store_true")
    a = ap.parse_args()
    case = make_case(a.seed)
    if a.digest:
        print(digest(case))
    else:
        sys.stdout.writelines(ln + "\n" for ln in trace_lines(case))


if __name__ == "__main__":
    main()

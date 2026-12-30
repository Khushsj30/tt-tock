#!/usr/bin/env python3
"""Seeded random testcases for TOCK (verification-plan.md layer 2), with functional coverage.

A testcase is a plain JSON-able dict, fully determined by (seed, options):
    seed, cycles
    engines : [{words: [64 words], regs: {offset: value}}] * 2
    host    : [[cycle, is_write, addr, data]]   register accesses while running
    stim    : [[cycle, ui_in, uio_in]]          input pin changes (ui_in[2:0] stay 0, they are the host SPI)

All 64 IMEM words are always filled, so any PC is legal and nothing depends on
unloaded memory. Runs are bounded by `cycles`, not by the program.

Adding or removing an instruction = one line in INSTRUCTIONS (and its bins in
coverage_bins). `exclude` drops instructions by name without shifting the rest.

    python3 tools/tock_rand.py 7                      # testcase as JSON
    python3 tools/tock_rand.py --coverage 1000 -j 4   # run seeds on the ISS, report bins
"""
import argparse
import json
import random
import sys
from collections import Counter
from multiprocessing import Pool

from tock_asm import (IN_SRC, JMP_COND, MOV_DST, MOV_SRC, OP, OUT_DST, SET_DST, SYS_SUB, WAIT_SRC)
from tock_iss import (A_CAP_CTRL, A_CAP_MASK, A_CAP_PINS, F_FLIP, F_LATE, A_CTRL, A_ERR, A_FLAGS, A_STATUS, ENG_BASE, FIFO_DEPTH, IMEM_DEPTH,
                      R_DIV_FRAC, R_DIV_INT, R_FAULT_AT, R_FAULT_CTL, R_FAULT_STAT, R_FIFO, R_FSTAT, R_IN_BASE, R_JMP_PIN, R_MCOUNT, R_OUT_BASE,
                      R_OUT_COUNT, R_OWN, R_PAT, R_PC, R_SET_BASE, R_SET_COUNT, R_SHIFTCTRL, R_SIDE,
                      R_T_HI, R_T_LO, R_T_MID, R_WRAP, R_X, R_Y, Chip)
from tock_trace import run_case

RESERVED_RATE = 0.03          # share of words using a reserved code (must act as no-op + ILLEGAL)


def _sys(sub, low=0):
    return SYS_SUB[sub] << 6 | low


# name: (weight, op, operand(rng) -> 9 bits)
INSTRUCTIONS = {
    "jmp":     (12, "jmp", lambda r: r.choice(list(JMP_COND.values())) << 6 | r.randrange(64)),
    "wait":    (8, "wait", lambda r: _wait(r)),
    "in":      (14, "in", lambda r: r.choice(list(IN_SRC.values())) << 6 | r.randrange(16)),
    "out":     (16, "out", lambda r: r.choice(list(OUT_DST.values())) << 6 | r.randrange(16)),
    "push":    (5, "pushpull", lambda r: r.randrange(4) << 6),
    "pull":    (6, "pushpull", lambda r: 1 << 8 | r.randrange(4) << 6),
    "mov":     (16, "mov", lambda r: r.choice(list(MOV_DST.values())) << 6 | r.randrange(3) << 4
                | r.choice(list(MOV_SRC.values()))),
    "set":     (12, "set", lambda r: r.choice(list(SET_DST.values())) << 6 | r.randrange(32)),
    "flag":    (6, "sys", lambda r: _sys("flag", r.randrange(2) << 5 | r.randrange(8))),
    "resync":  (2, "sys", lambda r: _sys("resync", r.randrange(2) << 5)),
    "nop":     (3, "sys", lambda r: _sys("nop")),
    "halt":    (0.4, "sys", lambda r: _sys("halt")),
    "measure": (6, "sys", lambda r: _sys("measure", r.randrange(2) << 5 | r.randrange(3) << 3 | r.randrange(8))),
}
# reserved encodings, isa.md 2.1 and 3.8
RESERVED = [("in", lambda r: r.randrange(4, 8) << 6 | r.randrange(16)),
            ("out", lambda r: 7 << 6 | r.randrange(16)),
            ("mov", lambda r: 7 << 6 | r.randrange(3) << 4 | r.randrange(8)),
            ("mov", lambda r: r.randrange(8) << 6 | 3 << 4 | r.randrange(8)),
            ("set", lambda r: r.choice([3, 5, 6, 7]) << 6 | r.randrange(32)),
            ("sys", lambda r: r.randrange(5, 8) << 6)]


def _wait(r):
    src = r.choice(list(WAIT_SRC.values()))
    idx = {WAIT_SRC["flag"]: r.randrange(8), WAIT_SRC["pat"]: 0}.get(src, r.randrange(13))
    return r.randrange(2) << 8 | src << 6 | idx


def random_word(r, exclude=()):
    if r.random() < RESERVED_RATE:
        op, f = r.choice(RESERVED)
    else:
        names = [n for n in INSTRUCTIONS if n not in exclude]
        name = r.choices(names, [INSTRUCTIONS[n][0] for n in names])[0]
        _, op, f = INSTRUCTIONS[name]
    sd = r.choice([0, 0, r.randrange(16), r.randrange(16), 15])
    return OP[op] << 13 | sd << 9 | f(r)


def random_regs(r):
    lo, mid, hi = sorted(r.randrange(40) for _ in range(3))
    if r.random() < 0.1:
        lo, mid, hi = r.choice([(0, 0, 0), (5, 3, 1), (1, 1, 1), (4, 9, 0)])    # contract edge cases
    a, b = r.randrange(IMEM_DEPTH), r.randrange(IMEM_DEPTH)
    regs = {
        R_DIV_INT: r.choice([1, 1, 1, 2, 3, r.randrange(1, 12)]),
        R_DIV_FRAC: r.choice([0, 0, r.randrange(256)]),
        R_OUT_BASE: r.randrange(16), R_OUT_COUNT: r.randrange(17),
        R_SET_BASE: r.randrange(16), R_SET_COUNT: r.randrange(6),
        R_SIDE: r.randrange(3) << 4 | r.randrange(16),
        R_IN_BASE: r.randrange(16), R_JMP_PIN: r.randrange(16),
        R_SHIFTCTRL: r.randrange(1 << 12),
        R_WRAP: max(a, b) << 6 | min(a, b),
        R_OWN: r.randrange(1 << 16),
        R_T_LO: lo, R_T_MID: mid, R_T_HI: hi,
        R_PAT: r.choice([0, 1, 3, 0x81]) * 0x101 & r.randrange(1 << 16) | r.choice([1, 2, 4]),
    }
    if r.random() < 0.15:                         # out-of-range values: must be clamped (isa.md 5)
        k, v = r.choice([(R_OUT_COUNT, r.randrange(17, 32)), (R_SET_COUNT, r.choice([6, 7])),
                         (R_SIDE, 3 << 4 | r.randrange(16)), (R_DIV_INT, 0)])
        regs[k] = v
    return regs


def random_host(r):
    """One register access: (is_write, addr, data)."""
    b = ENG_BASE[r.randrange(2)]
    k = r.random()
    if k < 0.40:
        return 1, b + R_FIFO, r.randrange(1 << 16)
    if k < 0.72:
        return 0, b + R_FIFO, 0
    if k < 0.80:
        return 1, A_FLAGS, r.randrange(256)
    if k < 0.88:
        return 1, A_CTRL, r.choice([3, 3, 3, 7, 11, 15, 1, 2, 0, 4, 8, 12])
    if k < 0.90:
        return 1, A_ERR, r.randrange(256)
    if k < 0.91:
        return 1, 0x80 + r.randrange(128), 0               # IMEM write while running: ignored + ERR[5]
    if k < 0.93:
        return 0, 0x80 + r.randrange(128), 0               # IMEM read: 0 while that engine runs
    if k < 0.96:                                           # config readback, CTRL, unmapped
        return 0, r.choice([b + x for x in range(R_DIV_INT, R_PAT + 1)] + [A_CTRL, 0x05, 0x70]), 0
    return 0, r.choice([A_STATUS, A_ERR, A_FLAGS] + [b + x for x in (R_FSTAT, R_PC, R_X, R_Y, R_MCOUNT)]), 0


def random_fault(r):
    """(offset, value) writes that set up and arm one fault. Small PC range so it is reached."""
    arg = r.choice([0, 1, 4, 20, r.randrange(256), 255])
    return [(R_FAULT_AT, r.choice([0, 0, 1, 2, 3, 255]) << 8 | r.choice([r.randrange(8), r.randrange(64)])),
            (R_FAULT_CTL, arg << 8 | 0x80 | r.randrange(4))]


MEET_RATE = 0.125             # share of seeds shaped to make flag writes meet in one clock


def shape_coincidence(r, engines, exclude):
    """Plain random programs never made both engines write one flag in one clock (planted bug 7 survived
    1,000 seeds). Here both engines hammer one flag with set, clear and WAIT 1 FLAG."""
    if r.random() >= MEET_RATE or {"flag", "nop"} & set(exclude):
        return
    flag = r.randrange(8)
    for eng in engines:
        ops = [_sys("flag", flag), _sys("flag", 1 << 5 | flag)]
        words = [OP["sys"] << 13 | r.choice(ops) for _ in range(IMEM_DEPTH)]
        for i in range(IMEM_DEPTH):
            k = r.random()
            if k < 0.15:                       # WAIT 1 FLAG: clears the flag when it completes
                words[i] = OP["wait"] << 13 | 1 << 8 | WAIT_SRC["flag"] << 6 | flag
            elif k < 0.45:                     # a nop, sometimes delayed, moves the two loops apart
                words[i] = OP["sys"] << 13 | r.choice([0, 0, 1]) << 9 | _sys("nop")
        eng["words"] = words
        eng["regs"].update({R_DIV_INT: 1, R_DIV_FRAC: 0, R_SIDE: 0, R_WRAP: (IMEM_DEPTH - 1) << 6})


def make_case(seed, cycles=2000, host_gap=30, exclude=()):
    """exclude may also hold "fault": never touch the fault slot.
    host_gap: mean clocks between host accesses. Over real SPI one access needs
    about 130 clocks, so the lockstep test passes a larger value."""
    r = random.Random(f"tock-{seed}")
    engines = [{"words": [random_word(r, exclude) for _ in range(IMEM_DEPTH)],
                "regs": random_regs(r)} for _ in range(2)]
    host, t = [[0, 1, A_CTRL, 3]], 0
    while (t := t + r.randrange(1, 2 * host_gap)) < cycles:
        host.append([t, *random_host(r)])
        if host[-1][1:3] == [1, A_CTRL] and host[-1][3] & 3 != 3:   # never leave an engine stopped for long
            t += r.randrange(1, 2 * host_gap)
            host.append([t, 1, A_CTRL, 3])
    shape_coincidence(random.Random(f"tock-meet-{seed}"), engines, exclude)
    if "fault" not in exclude:
        # a separate generator, so the rest of the case is the same with faults on or off
        fr = random.Random(f"tock-fault-{seed}")
        for eng in engines:
            for reg, v in random_fault(fr):
                eng["regs"][reg] = v
        t = 0
        while (t := t + fr.randrange(50, 500)) < cycles:
            base = ENG_BASE[fr.randrange(2)]
            k = fr.random()
            if k < 0.70:
                for i, (reg, v) in enumerate(random_fault(fr)):
                    host.append([t + i, 1, base + reg, v])
            elif k < 0.80:
                host.append([t, 1, base + R_FAULT_CTL, fr.randrange(4)])       # disarm
            else:
                host.append([t, 0, base + fr.choice([R_FAULT_AT, R_FAULT_CTL, R_FAULT_STAT]), 0])
        host = sorted({ev[0]: ev for ev in host}.values())
    if "capture" not in exclude:
        cr = random.Random(f"tock-cap-{seed}")
        ctrl = lambda: cr.choice([1, 1, 3]) | cr.choice([0, 4])
        host.append([1, 1, A_CAP_MASK, cr.getrandbits(13) | 1 << cr.randrange(13)])
        host.append([2, 1, A_CAP_CTRL, ctrl()])
        t = 3
        while (t := t + cr.randrange(1, 120)) < cycles:
            k = cr.random()
            if k < 0.45:
                host.append([t, 0, cr.choice([A_CAP_CTRL, A_CAP_MASK, A_CAP_PINS - 1, A_CAP_PINS, A_CAP_PINS]), 0])
            elif k < 0.55:
                host.append([t, 1, A_CAP_CTRL, cr.choice([ctrl(), 0, 0 | 4])])
            elif k < 0.58:
                host.append([t, 1, A_CAP_MASK, cr.getrandbits(13)])
        host = sorted({ev[0]: ev for ev in host}.values())
    ui = uio = t = 0
    stim, busy = [], r.choice([4, 12, 40])
    while t < cycles:
        ui ^= r.getrandbits(5) & r.getrandbits(5)
        uio ^= r.getrandbits(8) & r.getrandbits(8)
        stim.append([t, ui << 3, uio])
        t += r.randrange(1, 2 * busy)
    return {"seed": seed, "cycles": cycles, "engines": engines, "host": host, "stim": stim}


# ------------------------------------------------------------- coverage ----
STALLS = [f"wait_{s}" for s in WAIT_SRC] + ["push", "pull", "autopull", "autopush"]


def coverage_bins(exclude=()):
    """Every functional bin the random test must reach."""
    b = {f"{op}.src.{n}" for op, t in (("in", IN_SRC), ("mov", MOV_SRC)) for n in t}
    b |= {f"{op}.dst.{n}" for op, t in (("out", OUT_DST), ("mov", MOV_DST), ("set", SET_DST)) for n in t}
    b |= {f"mov.op.{o}" for o in ("none", "invert", "reverse")}
    b |= {f"jmp.{c}.taken" for c in JMP_COND if c} | {f"jmp.{c}.not_taken" for c in JMP_COND if c not in ("", "always")}
    b |= {f"wait.{s}.pol{p}" for s in WAIT_SRC for p in (0, 1)}
    b |= {f"{d}.{'if' if i else 'always'}.{'block' if k else 'noblock'}"
          for d in ("push", "pull") for i in (0, 1) for k in (0, 1)}
    b |= {"push.dropped", "pull.empty_copies_x"}
    b |= {f"in.dir{d}" for d in (0, 1)} | {f"out.dir{d}" for d in (0, 1)} | {"in.cnt16", "out.cnt16"}
    b |= {f"delay.{w}.side{s}" for w in ("zero", "max") for s in (0, 1, 2)}
    b |= {f"stall.{s}.{w}" for s in STALLS for w in ("entered", "released")}
    b |= {f"sys.{n}" for n in ("flag.set", "flag.clr", "resync.full", "resync.half", "halt", "nop")}
    b |= {"ctrl.stop_mid_instruction", "imem.read.running", "imem.read.stopped", "config.read", "config.clamped"}
    if "fault" not in exclude:
        b |= {f"fault.{k}.fired" for k in ("late", "flip", "mute", "stop")}
        b |= {"fault.skipped_a_run", "fault.held_through_stall", "fault.flip_pin_write"}
    if "capture" not in exclude:
        b |= {"capture.record", "capture.overflow", "capture.pop", "capture.start_at_fault"}
        if "fault" not in exclude:
            b |= {"capture.fault_marker"}
    b |= {"flag.set_meets_clear", "flag.set_meets_wait_clear"}
    # Not a bin: HALT or a STOP fault in the clock of CTRL run=1 with DIV_INT > 1. Over real SPI random
    # runs almost never line these up (1,000 lockstep seeds missed planted bug 9), so it is covered only by
    # the directed test test/test_same_clock.py.
    b |= {"wrap", "div.fractional", "own.conflict", "fifo.tx_full", "fifo.rx_full"}
    b |= {f"reserved.{n}" for n in ("in", "out", "mov", "set", "sys")}
    if "measure" not in exclude:
        b |= {f"measure.class{c}" for c in range(4)} | {f"measure.emit{m}" for m in ("0", "1", "1inv", "2")}
        b |= {"stall.measure.entered", "stall.measure.released"}
    else:
        b -= {"jmp.merr.not_taken"}            # MCLASS stays 0, so MERR is always true
    return b


_INV = {n: {v: k for k, v in t.items() if k} for n, t in
        dict(jmp=JMP_COND, wait=WAIT_SRC, IN=IN_SRC, out=OUT_DST, movd=MOV_DST, movs=MOV_SRC, set=SET_DST).items()}


def cover(case):
    """Counter of bins hit by one testcase on the ISS."""
    hits, chip = Counter(), Chip()
    now = {}                              # state at the start of the clock being run

    flag_ops = []                         # flag writes in the clock just run

    def hook(g, w, first, done, new_pc):
        op, sd, o = w >> 13, w >> 9 & 15, w & 0x1FF
        if done and op == 7 and o >> 6 == SYS_SUB["flag"]:
            flag_ops.append(("clear" if o >> 5 & 1 else "set", 1 << (o & 7)))
        if done and op == 1 and o >> 6 & 3 == WAIT_SRC["flag"] and o >> 8:
            flag_ops.append(("wait_clear", 1 << (o & 7)))
        if g.f_active:
            hits["fault.held_through_stall"] += not done
            hits["fault.flip_pin_write"] += (g.f_kind == F_FLIP and done and op in (3, 5, 6)
                                             and o >> 6 in ((0, 4) if op != 5 else (0, 3)))
        hi, s = o >> 6, g.side_count
        dmax = (1 << (4 - s)) - 1
        if done:
            if sd & dmax in (0, dmax):
                hits[f"delay.{'max' if sd & dmax else 'zero'}.side{s}"] += 1
            if new_pc is None and g.pc == g.wrap_top:
                hits["wrap"] += 1
        stall = None
        if op == 0:
            hits[f"jmp.{_INV['jmp'][hi]}.{'taken' if new_pc is not None else 'not_taken'}"] += 1
        elif op == 1:
            n = _INV["wait"][hi & 3]
            stall = f"wait_{n}"
            hits[f"wait.{n}.pol{o >> 8}"] += done
        elif op == 2:
            if hi > 3:
                hits["reserved.in"] += 1
            else:
                stall = "autopush"
                hits[f"in.src.{_INV['IN'][hi]}"] += 1
                hits[f"in.dir{g.in_dir}"] += 1
                hits["in.cnt16"] += not o & 15
        elif op == 3:
            if hi == 7:
                hits["reserved.out"] += 1
            else:
                stall = "autopull"
                if done:
                    hits[f"out.dst.{_INV['out'][hi]}"] += 1
                    hits[f"out.dir{g.out_dir}"] += 1
                    hits["out.cnt16"] += not o & 15
        elif op == 4:
            d, blk = ("pull" if o >> 8 else "push"), o >> 6 & 1
            stall = d
            if done:
                pre = f"e{g.idx}."
                if d == "pull" and not blk and not now[pre + "tx_level"] \
                        and (not o >> 7 & 1 or now[pre + "osr_cnt"] >= g.pull_thresh):
                    hits["pull.empty_copies_x"] += 1
                hits[f"{d}.{'if' if o >> 7 & 1 else 'always'}.{'block' if blk else 'noblock'}"] += 1
        elif op == 5:
            if hi == 7 or o >> 4 & 3 == 3:
                hits["reserved.mov"] += 1
            else:
                hits[f"mov.dst.{_INV['movd'][hi]}"] += 1
                hits[f"mov.src.{_INV['movs'][o & 7]}"] += 1
                hits["mov.op." + ("none", "invert", "reverse")[o >> 4 & 3]] += 1
        elif op == 6:
            hits[f"set.dst.{_INV['set'][hi]}" if hi in _INV["set"] else "reserved.set"] += 1
        elif hi == SYS_SUB["measure"]:
            stall = "measure"
            if done:
                hits[f"measure.class{g.mclass}"] += 1
                e = o >> 3 & 3
                hits[f"measure.emit{e}{'inv' if e == 1 and o >> 5 & 1 else ''}"] += 1
        elif hi == SYS_SUB["flag"]:
            hits["sys.flag." + ("clr" if o >> 5 & 1 else "set")] += 1
        elif hi == SYS_SUB["resync"]:
            hits["sys.resync." + ("half" if o >> 5 & 1 else "full")] += 1
        elif hi in (SYS_SUB["halt"], SYS_SUB["nop"]):
            hits["sys.halt" if hi == SYS_SUB["halt"] else "sys.nop"] += 1
        else:
            hits["reserved.sys"] += 1
        if stall and first and not done:
            hits[f"stall.{stall}.entered"] += 1
        if stall and done and not first:
            hits[f"stall.{stall}.released"] += 1

    for g in chip.eng:
        g.on_exec = hook
    prev_err = 0
    host = {ev[0]: ev[1:] for ev in case["host"]}
    hits["config.clamped"] += any(e["regs"][R_OUT_COUNT] > 16 or e["regs"][R_SET_COUNT] > 5
                                  or e["regs"][R_DIV_INT] == 0 for e in case["engines"])
    last = {}
    for t, *_, snap in run_case(case, chip):
        for i in (0, 1):
            pre = f"e{i}."
            if last and snap[pre + "f_fired"] and not last[pre + "f_fired"]:
                hits[f"fault.{('late', 'flip', 'mute', 'stop')[chip.eng[i].f_kind]}.fired"] += 1
            if last and snap[pre + "f_armed"] and 0 <= snap[pre + "f_skip"] == last[pre + "f_skip"] - 1:
                hits["fault.skipped_a_run"] += 1
        if last:
            if snap["cap_level"] > last["cap_level"]:
                hits["capture.record"] += 1
                hits["capture.fault_marker"] += chip.capf[-1][1] >> 14 != 0 if chip.capf else 0
                hits["capture.start_at_fault"] += chip.cap_start_fault
            hits["capture.pop"] += snap["cap_level"] < last["cap_level"]
            hits["capture.overflow"] += bool(snap["err"] & ~last["err"] & 64)
        sets = sum({v for k, v in flag_ops if k == "set"})
        for kind in ("clear", "wait_clear"):
            hits[f"flag.set_meets_{kind}"] += any(k == kind and v & sets for k, v in flag_ops)
        flag_ops.clear()
        last = snap
        if t in host:
            is_write, a, v = host[t]
            if not is_write and a >= 0x80:
                hits["imem.read." + ("running" if snap[f"e{int(a >= 0xC0)}.run"] else "stopped")] += 1
            elif not is_write and ENG_BASE[0] + R_DIV_INT <= a < 0x60 and R_DIV_INT <= (a & 0x1F) <= R_PAT:
                hits["config.read"] += 1
            elif is_write and a == A_CTRL:
                for g in chip.eng:
                    hits["ctrl.stop_mid_instruction"] += bool(
                        snap[f"e{g.idx}.run"] and not v >> g.idx & 1 and (g.delay_cnt or g.stalling))
        for g in chip.eng:
            if g.run:
                hits["div.fractional"] += g.div_frac > 0
                hits["fifo.tx_full"] += len(g.txf) == FIFO_DEPTH
                hits["fifo.rx_full"] += len(g.rxf) == FIFO_DEPTH
        hits["push.dropped"] += bool(snap["err"] & ~prev_err & 0b1100)
        prev_err = snap["err"]
        now.update(snap)
    hits["own.conflict"] += bool(chip.eng[0].own & chip.eng[1].own)
    return hits


def _cover_seed(args):
    seed, exclude = args
    return cover(make_case(seed, exclude=exclude))


def main():
    ap = argparse.ArgumentParser(description="TOCK random testcases")
    ap.add_argument("seed", type=int, nargs="?")
    ap.add_argument("--coverage", type=int, metavar="N", help="run seeds 0..N-1 on the ISS and report bins")
    ap.add_argument("-j", type=int, default=2, help="parallel processes")
    ap.add_argument("--exclude", action="append", default=[], choices=list(INSTRUCTIONS) + ["fault", "capture"])
    a = ap.parse_args()
    if a.coverage is None:
        if a.seed is None:
            ap.error("give a seed or --coverage N")
        json.dump(make_case(a.seed, exclude=a.exclude), sys.stdout)
        print()
        return 0
    total = Counter()
    with Pool(a.j) as p:
        for h in p.imap_unordered(_cover_seed, [(s, a.exclude) for s in range(a.coverage)], 16):
            total += h
    bins = coverage_bins(a.exclude)
    miss = sorted(b for b in bins if not total[b])
    print(f"{len(bins) - len(miss)} of {len(bins)} bins hit over {a.coverage} seeds")
    print("rarest:", ", ".join(f"{b}={total[b]}" for b in sorted(bins, key=lambda b: total[b])[:8]))
    if miss:
        print("missed:", ", ".join(miss))
    return bool(miss)


if __name__ == "__main__":
    sys.exit(main())

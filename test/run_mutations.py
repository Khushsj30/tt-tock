#!/usr/bin/env python3
"""Mutation test (verification-plan.md layer 9): plant one bug at a time, see which checks fail.

    python3 test/run_mutations.py OUTDIR [jobs]

Every bug goes into its own copy of the repo under OUTDIR. The real src/ is only read.
Row 0 has no bug and must pass everything. The exit code is 1 if row 0 fails or a bug survives.
"""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
ENG, FIFO, TOP = "tock_engine.v", "tock_fifo.v", "tt_um_khushsj30_tock.v"

# (what is wrong, file, original text, planted text)
BUGS = [
    ("none (reference)", None, "", ""),
    ("last delay tick is skipped", ENG, "tick && delay == 0;", "tick && delay <= 1;"),
    ("wrap also happens above WRAP_TOP", ENG, "(pc == wrap_top)", "(pc >= wrap_top)"),
    ("main write wins over side-set", ENG,
     "wire [15:0] val_bits = (main_bits_f & ~val_side_we) | (side_bits & val_side_we);",
     "wire [15:0] val_bits = write_pins ? (main_bits_f & main_we) | (side_bits & ~main_we) : side_bits;"),
    ("MEASURE T_LO boundary off by one", "tock_measure.v", "width < t_lo ", "width <= t_lo "),
    ("push into a full FIFO accepted if a pop comes in the same clock", FIFO,
     "push && !full;", "push && (!full || pop);"),
    ("autopull one bit late", ENG, "osr_cnt >= pull_thresh", "osr_cnt > pull_thresh"),
    ("flag clear wins over set", TOP,
     "(flags & ~(clr0 | clr1)) | set0 | set1", "(flags | set0 | set1) & ~(clr0 | clr1)"),
    ("FLIP/MUTE forgotten when the instruction stalls", "tock_fault.v",
     "active <= !done;", "active <= 0;"),
    ("divider not restarted if HALT and run=1 meet", ENG, "(!run || do_halt || fault_stop)", "(!run || fault_stop)"),
    ("capture time stamp wraps silently", "tock_capture.v", " || dt == 16'hFFFF", ""),
]
SIM = ["test_lockstep", "test_chip_protocols", "test_directed", "test_host_port", "test_long_counters", "test_same_clock"]
FORMAL = ["engine", "fifo", "fault", "pins", "pinmap"]


def sim(d, module):
    # the Makefile builds its paths from PWD, so it must name the copy
    env = dict(os.environ, PWD=f"{d}/test", SEEDS="40", COCOTB_TEST_MODULES=module, SHARD="_" + module)
    with open(f"{d}/{module}.log", "w") as log:
        subprocess.run(["make", "WAVES=no"], cwd=f"{d}/test", env=env, stdout=log, stderr=log)
    text = open(f"{d}/{module}.log").read()
    if "TESTS=" not in text:
        return "ERROR"
    return "pass" if " FAIL=0 " in text else "CAUGHT"


def formal(d, task):
    r = subprocess.run([os.path.expanduser("~/.local/bin/formal"), "sby", "-f", "tock.sby", task],
                       cwd=f"{d}/formal", capture_output=True, text=True, timeout=600)
    open(f"{d}/formal_{task}.log", "w").write(r.stdout + r.stderr)
    if "DONE (PASS" in r.stdout:
        return "pass"
    return "CAUGHT" if "DONE (FAIL" in r.stdout or "DONE (UNKNOWN" in r.stdout else "ERROR"


def main():
    out = os.path.abspath(sys.argv[1])
    jobs = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    work = []
    for n, (_, name, old, new) in enumerate(BUGS):
        d = f"{out}/m{n}"
        shutil.copytree(ROOT, d, ignore=shutil.ignore_patterns(".git", "sim_build", "tock_*_*"))
        if name:
            path = f"{d}/src/{name}"
            text = open(path).read()
            assert text.count(old) == 1, (n, text.count(old))
            open(path, "w").write(text.replace(old, new))
        work += [(n, "sim", m) for m in SIM] + [(n, "formal", t) for t in FORMAL]
    with ThreadPoolExecutor(jobs) as pool:
        res = list(pool.map(lambda w: (sim if w[1] == "sim" else formal)(f"{out}/m{w[0]}", w[2]), work))
    got = {w: r for w, r in zip(work, res)}
    print("| # | Planted bug | " + " | ".join(m[5:] for m in SIM) + " | formal |")
    print("|---" * (len(SIM) + 3) + "|")
    for n, bug in enumerate(BUGS):
        f = [t if got[n, "formal", t] == "CAUGHT" else f"{t} ERROR"
             for t in FORMAL if got[n, "formal", t] != "pass"]
        print(f"| {n} | {bug[0]} | " + " | ".join(got[n, "sim", m] for m in SIM)
              + f" | {'CAUGHT (' + ', '.join(f) + ')' if f else 'pass'} |")

    def results(n):
        return {r for (m, _, _), r in got.items() if m == n}

    survived = [n for n in range(1, len(BUGS)) if "CAUGHT" not in results(n)]
    broken = [n for n in range(len(BUGS)) if "ERROR" in results(n)]
    print(f"\n{len(BUGS) - 1 - len(survived)} of {len(BUGS) - 1} planted bugs caught")
    if results(0) != {"pass"} or survived or broken:
        sys.exit(f"row 0: {results(0)}, survived: {survived}, tool errors in rows: {broken}")


if __name__ == "__main__":
    main()

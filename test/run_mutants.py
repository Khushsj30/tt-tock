#!/usr/bin/env python3
"""Plant small bugs all over the RTL, chosen by a script and not by hand, and see what the tests miss.

    python3 test/run_mutants.py OUTDIR [--sample 300] [--seed 1] [--jobs 4] [--shard 0/1] [--only FILE:LINE]

One mutant = one small change in one line of src/: == for !=, + for -, && for ||, a constant plus one,
a dropped inversion, a register that is never written, and so on. The test modules run one after the other;
the first test that fails ends the run. Random programs: 5 seeds instead of the 1,004 of the full check. A survivor is either a gap in the tests or a
change without effect at the pins and registers: a person has to look at each one.
Formal properties, comments, port lists and parameters are left alone.
"""
import argparse
import glob
import os
import random
import re
import shutil
import signal
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
# quick and general first; each module runs only if the ones before it passed
STAGES = ["test_lockstep", "test_restart", "test_dirty_state", "test_same_clock", "test_measure", "test_long_counters", "test_host_port",
          "test_registers", "test_directed", "test_chip_protocols", "test_targets", "test_usb", "test_usb_device", "test_instructions",
          "test_board", "test_stop_meets_halt"]
SWAPS = {"==": "!=", "!=": "==", "&&": "||", "||": "&&", "&": "|", "|": "&", "^": "&", "+": "-", "-": "+",
         "<<": ">>", ">>": "<<", "<": "<=", "<=": "<", ">": ">=", ">=": ">", "!": "", "~": ""}
TOKEN = re.compile(r"\d+'[bdh][0-9a-fA-F_]+|==|!=|&&|\|\||<<|>>|<=|>=|[&|^+\-<>!~]")
ASSIGN = re.compile(r"^(\s*(?:.*(?:\)|begin|else|:)\s+)?)(\w+(?:\[[^\]]*\])?\s*<=\s.*;)")


def constant(tok):
    width, base, digits = re.match(r"(\d+)'([bdh])(\w+)", tok).groups()
    v = int(digits.replace("_", ""), {"b": 2, "d": 10, "h": 16}[base])
    return f"{width}'d{(v + 1) % (1 << int(width))}"


def mutants():
    out = []
    for path in sorted(glob.glob(ROOT + "/src/*.v")):
        formal = ports = False
        for n, line in enumerate(open(path).read().split("\n")):
            code = line.split("//")[0]
            formal = (formal or "`ifdef FORMAL" in code) and "`endif" not in code
            ports = (ports or code.startswith("module")) and ");" not in code
            if formal or ports or not code.strip() or re.match(r"\s*(`|/?\*|parameter|localparam|module|for|\))", code) \
                    or "_unused" in code:
                continue
            a = ASSIGN.match(code)
            if a:
                out.append((path, n, line, code[:a.start(2)] + ";" + code[a.end(2):]))
            body = code[:a.start(2)] + a.group(2).replace("<=", "\0\0", 1) + code[a.end(2):] if a else code
            depth = 0                                 # inside [...]: only bit ranges, skip
            for i, ch in enumerate(body):
                depth += (ch == "[") - (ch == "]")
                m = TOKEN.match(body, i) if not depth else None
                if m and not (i and TOKEN.match(body, i - 1) and TOKEN.match(body, i - 1).end() > i) \
                        and not (body[i].isdigit() and i and (body[i - 1].isalnum() or body[i - 1] == "_")):
                    new = SWAPS[m[0]] if m[0] in SWAPS else constant(m[0])
                    out.append((path, n, line, code[:i] + new + code[m.end():]))
    return out


def run(job):
    k, (path, n, old, new), out = job
    d = f"{out}/{k}"
    shutil.copytree(ROOT, d, ignore=shutil.ignore_patterns(".git", "sim_build", "results*", "*.fst", "tock_*_*", "__pycache__"))
    copy = f"{d}/src/{os.path.basename(path)}"
    lines = open(copy).read().split("\n")
    assert lines[n] == old
    lines[n] = new
    open(copy, "w").write("\n".join(lines))
    verdict = "SURVIVED"
    for module in STAGES:
        env = dict(os.environ, PWD=f"{d}/test", SEEDS="5", COCOTB_TEST_MODULES=module)
        # its own process group, so that the simulator stops too
        p = subprocess.Popen(["timeout", "900", "make", "WAVES=no"], cwd=f"{d}/test", env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        done = False
        for line in p.stdout:
            done |= "TESTS=" in line
            if re.search(r"cocotb.regression .*\bfailed\b", line):
                verdict = f"caught by {module}"
                os.killpg(p.pid, signal.SIGKILL)
                break
        p.stdout.close()
        p.wait()
        if p.returncode == 124:
            verdict = f"caught by {module} (hangs)"
        elif verdict == "SURVIVED" and not done:
            verdict = "invalid" if module == STAGES[0] else "ERROR"
        if verdict != "SURVIVED":
            break
    shutil.rmtree(d, ignore_errors=True)
    print(f"{k}\t{verdict}\t{os.path.basename(path)}:{n + 1}\t{new.strip()}", flush=True)
    return verdict, f"{os.path.basename(path)}:{n + 1}", old.split("//")[0].strip(), new.strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--sample", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--shard", default="0/1", help="i/n: every n-th mutant, for parallel machines")
    ap.add_argument("--only", help="FILE:LINE")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    every = mutants()
    if a.only:
        chosen = [m for m in every if a.only == f"{os.path.basename(m[0])}:{m[1] + 1}"]
    else:
        chosen = random.Random(a.seed).sample(every, min(a.sample, len(every)))
    i, n = map(int, a.shard.split("/"))
    chosen = chosen[i::n]
    print(f"{len(every)} possible mutants, {len(chosen)} in this run")
    if a.list:
        for p, line, _, new in chosen:
            print(f"{os.path.basename(p)}:{line + 1}\t{new.strip()}")
        return
    same = every[0][:3] + (every[0][2],)              # the unchanged RTL must pass everything
    with ThreadPoolExecutor(a.jobs) as pool:
        reference, *res = pool.map(run, [(k, m, os.path.abspath(a.out)) for k, m in enumerate([same] + chosen)])
    if reference[0] != "SURVIVED":
        raise SystemExit(f"the unchanged RTL does not pass: {reference[0]}")
    count = Counter("caught" if v.startswith("caught") else v for v, *_ in res)
    print("\n| Caught by | Mutants |\n|---|---|")
    for v, c in Counter(v[10:].split()[0] for v, *_ in res if v.startswith("caught")).most_common():
        print(f"| {v} | {c} |")
    print(f"\n**{count['caught']} of {len(res) - count['invalid']} mutants caught**, "
          f"{count['SURVIVED']} survived, {count['invalid']} without a result (most do not compile), {count['ERROR']} errors\n")
    print("| Survivor | Original | Mutant |\n|---|---|---|")
    for v, where, old, new in res:
        if v in ("SURVIVED", "ERROR"):
            cell = lambda s: "`" + s.replace("|", "\\|") + "`"
            print(f"| {where} {'(ERROR)' if v == 'ERROR' else ''} | {cell(old)} | {cell(new)} |")


if __name__ == "__main__":
    main()

"""Layer 2: random programs, RTL against the ISS, every clk (docs/trace-format.md).

    make                                       # SEEDS=20 from FIRST_SEED=0
    SEEDS=1000 make
    FIRST_SEED=417 SEEDS=1 make                # replay one failing seed
"""
import os

import cocotb

from bench import Bench, Mismatch
from tock_rand import make_case
from tock_trace import config_writes

FIRST = int(os.environ.get("FIRST_SEED", 0))
SEEDS = int(os.environ.get("SEEDS", 20))
CYCLES = int(os.environ.get("CYCLES", 3000))
EXCLUDE = os.environ.get("EXCLUDE", "").split()          # e.g. EXCLUDE="measure" for a partial RTL


async def run_seed(bench, seed):
    case = make_case(seed, cycles=CYCLES, host_gap=150, exclude=EXCLUDE)
    writes = config_writes(case)
    await bench.reset()
    await bench.load(writes)
    bench.lockstep(writes)
    host, stim = {e[0]: e[1:] for e in case["host"]}, {e[0]: e[1:] for e in case["stim"]}
    reads = []
    for t in range(CYCLES):
        if t in stim:
            bench.ui_hi, bench.uio = stim[t]
        if t in host:
            w, a, v = host[t]
            if w:
                bench.write(a, v)
            else:
                bench.read(a, lambda got, a=a: reads.append((a, got)))
        await bench.tick()
        while reads:                                     # each read also fetched address + 1
            a, got = reads.pop(0)
            want_a, want = bench.iss_reads.pop(0)
            bench.iss_reads.pop(0)
            if (a, got) != (want_a, want):
                raise Mismatch(f"host read {a:02x}: rtl={got:04x} iss={want:04x} (iss addr {want_a:02x})")


@cocotb.test()
async def test_lockstep(dut):
    bench = Bench(dut)
    await bench.start()
    for seed in range(FIRST, FIRST + SEEDS):
        try:
            await run_seed(bench, seed)
        except Mismatch as e:
            raise AssertionError(f"seed {seed}: {e}\nreplay: FIRST_SEED={seed} SEEDS=1 make") from None
    dut._log.info(f"lockstep: {SEEDS} seeds x {CYCLES} clks, 0 mismatches")

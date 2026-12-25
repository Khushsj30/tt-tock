# TOCK trace format v1 and random testcases

Code: `tools/tock_trace.py` (format, `COLUMNS`), `tools/tock_rand.py` (testcases and coverage).

## Trace

Text, one line per `clk`, holding the state at the **start** of that clock.

```
# tock-trace 1
# cycle ui_in uio_in uo_out uio_out uio_oe flags err e0.run ... e1.mclass
```

`cycle` is decimal, everything else hex. Readers use the column names in the header, never positions. `python3 tools/tock_trace.py <seed>` prints one; `--digest` gives its SHA-256.

The lockstep test does not write files: it packs the same columns into one vector (`pack`) and compares it with `tap_state` from `test/tb.v` every clock.

## Testcase

`make_case(seed)` is deterministic: all 64 IMEM words and every config register of both engines, host accesses during the run, and input pin changes. About 3 % of words are reserved encodings.

## Changing the ISA

| Change | Edit |
|---|---|
| add or remove an instruction | assembler, ISS, `INSTRUCTIONS` and `coverage_bins` in `tock_rand.py` |
| add or remove traced state | `COLUMNS` in `tock_trace.py`, then `test/taps.vh` |
| try the RTL before an instruction exists | `EXCLUDE="name" make`, or `--exclude name` |

`measure` is under review, so nothing new depends on it.

## Running

```sh
python3 tools/tock_rand.py --coverage 1000 -j 4   # ISS only: are all bins reachable
cd test && make                                   # 20 seeds + protocol tests on the RTL
cd test && ./run_lockstep.sh 1000 4               # 1,000 seeds in 4 processes
cd test && FIRST_SEED=417 SEEDS=1 make            # replay
cd test && make MOCK=yes WAVES=no                 # bench self-test, no RTL
```

Limits: the gate-level run (`GATES=yes`) compares pins only. Host reads are checked for the first word of each frame, not burst reads. The mock self-test compares the ISS with itself, so it proves the bench runs and catches a flipped bit, nothing about the design.

# Verification plan

Goal: every claim in the write-up is backed by a test that judges can rerun from a clean clone with one command, and every test says which layer of evidence it is.

## 1. Principles

1. **Two independent implementations.** The Python ISS (`tools/tock_iss.py`) is written from `docs/isa.md` only, in a session that never reads the RTL. The RTL is written from the same spec. They are compared every clock. A disagreement is resolved by the spec, never by "the RTL is right".
2. **Independent oracles for protocols.** Protocol checks use a decoder that is not ours (sigrok) or a model written from the protocol's own spec, not from our program.
3. **Same test, every venue.** One cocotb test per protocol runs on RTL, on the gate-level netlist and (after fab) on silicon through the TT SDK. Venue 4 is the ISS itself.
4. **Say what is not verified.** The write-up carries an explicit list.

## 2. Layers

| # | Layer | What | Pass criterion | Tool | Tier |
|---|---|---|---|---|---|
| 1 | Tool unit tests | Assembler encodings vs isa.md 2.1, error cases, ISS MEASURE classes, UART decode | all pass | pytest | MUST (done v0) |
| 2 | Lockstep RTL vs ISS | Constrained-random legal programs (bounded loops, random config, random input stimulus). Compare `uo_out`, `uio_out`, `uio_oe` every clock and PC/X/Y/ISR/OSR at every tick | 0 mismatches over ≥ 1,000 seeds per nightly run; seed printed for replay | cocotb + ISS | MUST |
| 3 | Directed instruction tests | Each opcode × each field value × delay 0/max × side-set 0/1/2; every stall kind entered and released; wrap; reserved codes set ILLEGAL | all pass | cocotb | MUST |
| 4 | Protocol tests | UART TX/RX (9600, 115200), SPI controller modes 0-3, I2C controller 100/400 kHz with ACK/NACK | byte-exact; timing inside the spec windows | cocotb + models | MUST |
| 5 | Independent decode | VCD → sigrok-cli (`uart`, `spi`, `i2c`) | decoded bytes = sent bytes | sigrok-cli | SHOULD |
| 6 | Pulse Classifier | Thresholds at boundary ±1 tick, glitch, timeout, `T_HI=0`, autopush stall during MEASURE, divider ≠ 1 | class and MCOUNT match the ISS exactly | cocotb | MUST |
| 7 | Formal (cheap) | (a) timing contract: a non-stalling instruction takes exactly 1+delay ticks; (b) FIFO never overflows/underflows and level = pushes − pops; (c) after reset until an engine runs, and on unowned pins, `uio_oe == 0` (D19) | k-induction proof, else BMC depth ≥ 20, stated honestly | SymbiYosys | SHOULD (3 props, D10) |
| 8 | Gate level | Layers 3, 4 and 6 on the post-PnR netlist (template `GATES=yes`) | all pass | TT `gl_test` | MUST |
| 9 | Mutation smoke test | 10 hand-picked RTL bugs (off-by-one delay, wrong wrap, side-set priority, MEASURE boundary, ...) | ≥ 9 of 10 caught; the survivor explained | script | SHOULD |
| 10 | Coverage | Functional bins: opcode × cond/src/dst, delay 0/max, each stall kind, MEASURE class 0-3, FIFO full/empty, wrap taken. Line coverage via Verilator | ≥ 95 % of functional bins; misses listed | custom + Verilator `--coverage` | SHOULD |
| 11 | Post-freeze flexibility | DHT22 program written after the `rtl-freeze` tag against a DHT22 model written from its datasheet; zero RTL changes | passes in RTL and GL; effort log published | cocotb | MUST |
| 12 | Silicon-ready | The same tests packaged for the TT MicroPython SDK (microcotb). The capture unit as the post-fab "scope" | scripts run against the RTL through the same host API | TT SDK | STRETCH (plan documented in any case) |

### Status on 2026-12-25

| Layer | State |
|---|---|
| 1 tool tests | 133 pass |
| 2 lockstep | complete RTL: 1,004 random programs (new flag-collision cases), 0 mismatches |
| 3 directed instruction tests | fault slot, same-clock and host port tests pass. `test/test_instructions.py`: all 4,096 op and operand values, every field with side-set 0/1/2 and delay 0/max, all 13 stall kinds entered and left, 0 mismatches. Fault slot and capture are off in this sweep |
| 4 protocols | 16 of 16 pass on the RTL |
| 5 sigrok | passes on ISS traces and on RTL pad waveforms (`test/test_sigrok_rtl.py`, 7 of 7: UART TX, SPI modes 0-3, I2C 100 and 400 kHz). Needs sigrok-cli, so it skips in GitHub CI |
| 6 pulse classifier | `test/test_measure.py`: 5 of 5, every threshold one tick either side |
| 7 formal | 5 of 5 blocks proved by k-induction |
| 8 gate level | GitHub `gl_test` on the placed and routed netlist: 43 of 43 (24 Dec, commit 84e98d3). The new layer 3 tests (3 rounds only) and layer 6 tests pass on a locally routed netlist; not run on GitHub yet |
| 9 mutation | 10 planted bugs: 8 caught at first, 10 of 10 after adding `test/test_same_clock.py` (table in `rtl-review.md`) |
| 10 coverage | 139 of 139 functional bins hit over 1,000 seeds on the ISS. RTL (`test/coverage/`, Verilator 5.020): 166 of 166 lines, 114 of 114 branches, 2,611 of 2,690 signal bits; the 79 left are fixed at 0 by the design. Verilator 5.054 run directly by the programs session: 301 of 301 lines |
| 11 | sensor model (`test/dht22_model.py`, from the Aosong AM2302 manual) self-tested; `test/test_dht22.py` skips until the program exists; no program before `rtl-freeze` |
| 12 | not started |

Gaps the planted bugs showed, both missed by 1,000 random programs at first:

- Both engines writing one flag in one clock: now two coverage bins, and the generator shapes 1 seed in 8 for it. Random
  lockstep on the planted bug now fails within 40 seeds.
- HALT in the clock of CTRL run=1 with DIV_INT above 1: **not a coverage bin.** Over SPI random runs almost never line it
  up (1,000 lockstep seeds still pass the planted bug). Only the directed test `test_same_clock.py` covers it.

RTL results are from `rtl-review.md`. Crash tests: 70 of 70 cells are the same on the simulator and the RTL
(`crash-report.md`).

## 3. Open item to check early in W1 (from Khush)

**What does microcotb / the TT MicroPython SDK support for hardware-in-the-loop cocotb tests?** Check, with sources:
1. Which cocotb APIs microcotb implements (triggers such as `ClockCycles`, `RisingEdge`, `Timer`; `cocotb.start_soon`; the `dut` signal access style).
2. How fast it can toggle `ui_in` and sample `uo_out` from MicroPython, which sets the maximum host SPI rate and the shortest timing a test can check.
3. Whether it can drive the project clock itself (single-step) vs. letting it free-run at 60 MHz.
The result decides whether layer 12 is "same file runs on silicon" or "same test logic, ported".

## 4. CI layout (batched for unreliable internet)

| Job | Trigger | Runtime target | Output a phone can read |
|---|---|---|---|
| `unit` (layer 1) | every push | < 1 min | pass/fail count |
| `test` (layers 2-4, 6, 1,000 seeds) | every push | < 15 min | table in the job summary, failing seed |
| `gds` + `precheck` + `gl_test` (TT actions) | push to main, nightly | TT default | slack, utilisation, GL pass/fail in the summary |
| `formal` (layer 7) | nightly | < 20 min | proved / BMC depth per property |
| `coverage` + `mutation` | weekly, and before the freeze | < 30 min | bins hit, mutants caught |

Every job writes a short Markdown table into `$GITHUB_STEP_SUMMARY`, so the results read on a phone without downloading anything.

## 5. Bug log (for the write-up)

| # | Found by layer | Block | Description | Caught before/after freeze | Fix commit |
|---|---|---|---|---|---|
| 2 | 4 | uart_rx | Start-to-sample budget left no room: a sender 3 % fast lost the next start edge | before | `examples/uart_rx.tasm` |
| 3 | 4 | i2c program | After a clock stretch the SCL period fell to 9.65 us (limit 10 us) | before | one extra tick in the high phase |
| 4 | 2 (bins) | ISS | Reserved MOV op wrote its destination; MEASURE class order differed from the spec table | before | `tools/tock_iss.py`, D14, D15 |
| 5 | review | spec | SPI reads at clk/4 could not work | before | D13 |
| 1 | 1 | spec | MEASURE after `wait 1` measures pulse − 1 tick; thresholds were wrong by one in the first test | before | isa.md §4 "Alignment" |
| 6 | 2 (lockstep, seed 574) | ISS | An ERR bit already set and raised again in the same clock as its write-1-to-clear was lost | before | `tools/tock_iss.py` (clear first, then OR in the new events) |

## 6. What is NOT verified (kept up to date for the write-up)

- Pad, mux and board-level timing (only the TT estimate of about 10 ns round trip and about 66 MHz out, rules p.8).
- Analog effects on open-drain lines (rise time with real pull-ups).
- Behaviour when the TT mux deselects the design mid-run (state is lost by design, rules p.10-11).
- Silicon. The TT runs page lists TTIHP27a chips as expected 12 Jul 2027, after judging [verify].

## 7. How the write-up shows it

One table like section 2 with live CI links and counts, the bug log with honest counts per layer, the "not verified" list, and one figure: the same UART frame from the ISS, RTL VCD, GL VCD and the sigrok decode, aligned on one time axis.

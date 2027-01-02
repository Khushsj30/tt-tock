# Verification plan

Goal: every claim in the write-up names the test behind it and where it ran. Claims that cannot be rerun from this repository yet are marked.

## 1. Principles

1. **Two implementations of one spec.** The Python ISS (`tools/tock_iss.py`) was written from `docs/isa.md` without reading the RTL. The RTL was written from the same spec, but that session had read the first ISS version and saw trace printouts while debugging. Claude wrote both, so a misreading of the spec that both share can pass. They are compared every clock. A disagreement is resolved by the spec, never by "the RTL is right".
2. **Independent oracles for protocols.** Protocol checks use a decoder that is not ours (sigrok) or a model written from the protocol's own spec, not from our program.
3. **Same test, every venue.** One cocotb test per protocol runs on RTL, on the gate-level netlist and (after fab) on silicon through the TT SDK. Venue 4 is the ISS itself.
4. **Say what is not verified.** The write-up carries an explicit list.

## 2. Layers

| # | Layer | What | Pass criterion | Tool | Tier |
|---|---|---|---|---|---|
| 1 | Tool unit tests | Assembler encodings vs isa.md 2.1, error cases, ISS MEASURE classes, UART decode | all pass | pytest | MUST (done v0) |
| 2 | Lockstep RTL vs ISS | Constrained-random legal programs (bounded loops, random config, random input stimulus). Compare `uo_out`, `uio_out`, `uio_oe` every clock and PC/X/Y/ISR/OSR at every tick | 0 mismatches over ≥ 1,000 seeds; seed printed for replay | cocotb + ISS | MUST |
| 3 | Directed instruction tests | Each opcode × each field value × delay 0/max × side-set 0/1/2; every stall kind entered and released; wrap; reserved codes set ILLEGAL | all pass | cocotb | MUST |
| 4 | Protocol tests | UART TX/RX (9600, 115200), SPI controller modes 0-3, I2C controller 100/400 kHz with ACK/NACK | byte-exact; timing inside the spec windows | cocotb + models | MUST |
| 5 | Independent decode | VCD → sigrok-cli (`uart`, `spi`, `i2c`, `usb_packet`) | decoded bytes = sent bytes | sigrok-cli | SHOULD |
| 6 | Pulse Classifier | Thresholds at boundary ±1 tick, glitch, timeout, `T_HI=0`, autopush stall during MEASURE, divider ≠ 1 | class and MCOUNT match the ISS exactly | cocotb | MUST |
| 7 | Formal (cheap) | (a) timing contract: a non-stalling instruction takes exactly 1+delay ticks; (b) FIFO never overflows/underflows and level = pushes − pops; (c) after reset until an engine runs, and on unowned pins, `uio_oe == 0` (D19) | k-induction proof, else BMC depth ≥ 20, stated honestly | SymbiYosys | SHOULD (3 props, D10) |
| 8 | Gate level | Layers 3, 4 and 6 on the post-PnR netlist (template `GATES=yes`) | all pass | TT `gl_test` | MUST |
| 9 | Mutation smoke test | 10 hand-picked RTL bugs (off-by-one delay, wrong wrap, side-set priority, MEASURE boundary, ...) | ≥ 9 of 10 caught; the survivor explained | script | SHOULD |
| 10 | Coverage | Functional bins: opcode × cond/src/dst, delay 0/max, each stall kind, MEASURE class 0-3, FIFO full/empty, wrap taken. Line coverage via Verilator | ≥ 95 % of functional bins; misses listed | custom + Verilator `--coverage` | SHOULD |
| 11 | Post-freeze flexibility | DHT22 program written after the `rtl-freeze` tag against a DHT22 model written from its datasheet; zero RTL changes | passes in RTL and GL; effort log published | cocotb | MUST |
| 12 | Silicon-ready | The same tests packaged for the TT MicroPython SDK (microcotb). The capture unit as the post-fab "scope" | scripts run against the RTL through the same host API | TT SDK | STRETCH (plan documented in any case) |

### Status on 2026-12-28

| Layer | State |
|---|---|
| 1 tool tests | 226 pass |
| 2 lockstep | complete RTL: 1,004 random programs (new flag-collision cases), 0 mismatches |
| 3 directed instruction tests | fault slot, same-clock and host port tests pass. `test/test_instructions.py`: all 4,096 op and operand values, every field with side-set 0/1/2 and delay 0/max, all 13 stall kinds entered and left, 0 mismatches. Fault slot and capture are off in this sweep |
| 4 protocols | 17 of 17 pass on the RTL. Target roles (`test/test_targets.py`): 10 of 10. Low-speed USB (`test/test_usb.py`): 6 of 6. USB device (`test/test_usb_device.py`): 3 of 3. Demo board loader (`test/test_board.py`): 5 of 5. At the pins (`test/test_at_the_pins.py`: STOP on I2C, input skew, capture time, reset): 6 of 6 |
| 5 sigrok | passes on ISS traces and on RTL pad waveforms (`test/test_sigrok_rtl.py`, 9 of 9: UART TX, SPI modes 0-3, I2C controller at 100 and 400 kHz, I2C target, USB transmit). Needs sigrok-cli, which the GitHub `test` job installs |
| 6 pulse classifier | `test/test_measure.py`: 5 of 5, every threshold one tick either side |
| 7 formal | 6 of 6 proofs by k-induction. Since 2 Jan the fault slot is proved for which instruction it hits, how many runs it lets through and how long LATE holds, and the FIFO also at the size of the capture unit |
| 8 gate level | GitHub `gl_test` on the placed and routed netlist: 82 pass, 1 skipped (28 Dec, commit 21f55b8), with the layer 3 sweep (3 rounds only) and the layer 6 tests |
| 9 mutation | 10 planted bugs: 8 caught at first, 10 of 10 after adding `test/test_same_clock.py` (table in `rtl-review.md`). A review planted 19 more on 27 Dec: 8 real ones got through; `test/test_restart.py` now catches 7 of them, the 8th is a burst across 0x7F to 0x80, which no loader uses. `test/run_mutants.py` planted 808 small changes all over the RTL by script: 743 caught, 2 did not compile, 63 got through. `test/test_dirty_state.py` now catches 38 of the 63; the other 25 have no effect that a program or host can see (list in `rtl-review.md`) |
| 10 coverage | 139 of 139 functional bins hit over 1,000 seeds on the ISS. RTL (`test/coverage/`, Verilator 5.020): 166 of 166 lines, 114 of 114 branches, 2,611 of 2,690 signal bits; the 79 left are fixed at 0 by the design. |
| 11 | rules for a draw of 8 protocols after the freeze: `held-out.md`. DHT22: sensor model (`test/dht22_model.py`, from the Aosong AM2302 manual) self-tested; `test/test_dht22.py` skips until the program exists; no program before `rtl-freeze` |
| 12 | not started |

Gaps the planted bugs showed, both missed by 1,000 random programs at first:

- Both engines writing one flag in one clock: now two coverage bins, and the generator shapes 1 seed in 8 for it. Random
  lockstep on the planted bug now fails within 40 seeds.
- HALT in the clock of CTRL run=1 with DIV_INT above 1: **not a coverage bin.** Over SPI random runs almost never line it
  up (1,000 lockstep seeds still pass the planted bug). Only the directed test `test_same_clock.py` covers it.

RTL results are from `rtl-review.md`. Crash tests against public receiver cores: 119 of 119 results are the same on
the simulator and the RTL. That harness is not in this repository yet.

## 3. Open item

Which cocotb features the Tiny Tapeout MicroPython SDK supports, and how fast it can drive the pins, decides whether
layer 12 runs the same test files on silicon or only the same test logic. Not checked yet.

## 4. What runs on GitHub

| Workflow | When | What |
|---|---|---|
| `unit` | every push | assembler and simulator tests |
| `test` | every push | the RTL test list, with 20 random programs |
| `gds` | every push | layout, Tiny Tapeout precheck, gate-level tests |
| `docs` | every push | the Tiny Tapeout datasheet page |
| `mutants` | when the RTL or its script changes, or started by hand | about 800 small changes in the RTL, planted by script |
| `evidence` | when the RTL, tests or proofs change, or started by hand | 1,004 random programs, the 6 formal proofs, the 10 planted bugs |

The coverage run is started by hand (`test/README.md`).

## 5. Bug log (for the write-up)

| # | Found by layer | Block | Description | Before/after freeze | Fixed in |
|---|---|---|---|---|---|
| 1 | 1 | spec | MEASURE after `wait 1` measures pulse − 1 tick; thresholds were wrong by one in the first test | before | isa.md §4 "Alignment" |
| 2 | 4 | uart_rx | Start-to-sample budget left no room: a sender 3 % fast lost the next start edge | before | `examples/uart_rx.tasm` |
| 3 | 4 | i2c program | After a clock stretch the SCL period fell to 9.65 us (limit 10 us) | before | one extra tick in the high phase |
| 4 | 2 (bins) | ISS | Reserved MOV op wrote its destination; MEASURE class order differed from the spec table | before | `tools/tock_iss.py`, D14, D15 |
| 5 | review | spec | SPI reads at clk/4 could not work | before | D13 |
| 6 | 2 (lockstep, seed 574) | ISS | An ERR bit already set and raised again in the same clock as its write-1-to-clear was lost | before | `tools/tock_iss.py` (clear first, then OR in the new events) |
| 7 | review | ISS | HALT and a CTRL run write in the same clock did not restart the divider | before | `tools/tock_iss.py`, D20 |
| 8 | outside review (2 Jan) | board loader | `start(0, 0)` started engine 1 and `start(1, 1)` restarted engine 0, because the bits were added. An error or Ctrl-C during a transfer left CSn low. A read could remove a FIFO word unseen | before | `board/tock_board.py`; tests in `tools/tests/test_board.py` |

## 6. What is NOT verified (kept up to date for the write-up)

- Pad, mux and board-level timing (only the TT estimate of about 10 ns round trip and about 66 MHz out, rules p.8).
- Analog effects on open-drain lines (rise time with real pull-ups).
- Behaviour when the TT mux deselects the design mid-run (state is lost by design, rules p.10-11).
- Known traps, by design: MEASURE times whatever level it finds in its first tick, so a pulse that ends before then gives the width of the gap after it, with no error. A WAIT has no timeout: if the other side goes silent, the host has to restart the engine. A host write to FLAGS replaces all 8 bits.
- Silicon. The TT runs page lists TTIHP27a chips as expected 12 Jul 2027, after judging [verify].

## 7. How the write-up shows it

One table like section 2 with live CI links and counts, the bug log with honest counts per layer, the "not verified" list, and one figure: the same UART frame from the ISS, RTL VCD, GL VCD and the sigrok decode, aligned on one time axis.

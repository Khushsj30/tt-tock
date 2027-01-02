# RTL and spec review log

Written by Claude, 23 Dec 2026. **These are self-reviews by the same AI that wrote the RTL, done from three assumed viewpoints. No outside engineer has reviewed the design. The author, a student and not an RTL expert, went through almost all of the RTL to understand how it works.** The viewpoints: a hardware engineer who judges the design (clear, correct, cycle-exact), a verification engineer (what is not tested) and a physical design engineer (area, timing, reset, precheck).

Stop rule: end when a round finds no correctness, timing or verification problem. Style is not a reason for another round.

## Round 0: isa.md, before the RTL

| # | Viewpoint | Finding | Result |
|---|---|---|---|
| 1 | Hardware | Config readback was not specified, so a board script could not check what it wrote | Every config register reads back its stored value (D20) |
| 2 | Physical | Host reads of IMEM while the engine runs would need a second 64:1 x 16 read port per engine | They return 0 while running (D20) |
| 3 | Hardware | HALT and a CTRL run write in the same clock: unclear if the divider restarts | It does. The ISS did not, and was fixed |
| 4 | Verification | RUN cleared in the middle of an instruction: unclear what is kept | The instruction resumes; only the divider restarts |
| 5 | Physical | "No reset on IMEM, to save area" is wrong for this library: the smallest flop has a reset pin anyway | Reason corrected: it saves about 2,048 reset loads |

## Round 1: RTL of the engines, host port and fault slot

| # | Viewpoint | Finding | Result |
|---|---|---|---|
| 6 | Verification | **ISS bug**, found by random lockstep (seed 574): an error raised in the clock of a write-1-to-clear was lost if its bit was already set. isa.md 6.3 rule 4 says it stays | ISS fixed, directed tests added. The RTL was right |
| 7 | Verification | The trace showed the LATE hold bit one clock longer in the ISS than in the RTL. The behaviour was the same | isa.md now defines when it clears |
| 8 | Verification | All tests moved SCK in step with `clk`. A real host does not | `test_host_port.py`: unrelated SCK at random phases, frames cut at every bit, SCK while deselected. All pass |
| 9 | Hardware | Reads at clk/8 have no margin on a board: an unrelated SCK can cost one more clock, and pads add about 10 ns | isa.md recommends clk/12 for reads on silicon [estimate] |
| 10 | Hardware | Unloaded IMEM is random on silicon; a program that runs past its end executes garbage | The host loader fills unused words with HALT |
| 11 | Physical | In the slowest path, about 4 ns is buffers that distribute the PC to the 1,024 IMEM bits | Tried a registered fetch: no gain (table below). Kept the simple version |
| 12 | Hardware | PUSH/PULL used empty statements for "nothing to do" | Rewritten as positive conditions |

## Round 2: complete RTL with the capture unit

| # | Viewpoint | Finding | Result |
|---|---|---|---|
| 13 | Verification | Random runs last 3,000 clocks, so no 16-bit counter ever reached its limit | `test_long_counters.py`: MEASURE timeout at 0xFFFF, slowest divider, capture time stamp at 0xFFFF, in lockstep. Passes |
| 14 | Physical | 60 MHz is borderline in the slow corner | **Closed on 24 Dec for the local run of the TT flow**: 60 MHz passes every corner with changed flow settings, see "Routed timing". Confirmed by the GitHub run the same day |

Round 2 found no wrong behaviour in the RTL.

## Evidence

Tools: Icarus 12.0, Verilator 5.020, cocotb 2.1.0, Yosys 0.71, SymbiYosys. Numbers come from runs on 23 Dec 2026.

| Check | Result |
|---|---|
| Lint, `verilator -Wall` | 0 warnings |
| Random lockstep, engines and fault slot, before the capture unit was added | 1,000 programs x 3,000 clocks, 0 mismatches |
| Random lockstep, complete RTL | 1,002 programs x 3,000 clocks, 0 mismatches |
| Protocol tests (UART, SPI, I2C) | 16 of 16 pass |
| Directed and host port tests | 23 of 23 pass |
| Counter limits | 1 of 1 passes |
| Same-clock tests added after the mutation test | 2 of 2 pass |
| Planted bugs | 8 of 10 caught at first, 10 of 10 after two added tests |
| Formal, k-induction (holds for all inputs, no depth limit) | 6 of 6: timing contract, FIFO (engine and capture sizes), fault slot, pins released, pin mapper |
| Gate level, **synthesised netlist, not placed and routed** | 6 random programs match the ISS at the pins; 16 of 16 protocol tests pass (Icarus 12, cell timing checks removed) |

The GitHub hardening run and TT precheck pass (24 Dec, commit 84e98d3). The input synchronisers are checked in "Clock crossing"; how often a flop goes metastable is not calculated. Local routing, hold timing and gate level are under "Routed timing".

How independent is the lockstep? The ISS was written without reading the RTL. The other direction is weaker: the session that wrote the RTL had read the first ISS version (7 Dec) before it started. It wrote the RTL from isa.md and did not read later ISS versions, except for trace printouts while debugging.

## Checks added before the freeze (25 Dec 2026)

`src/` is unchanged: none of these found a bug in the RTL.

| Check | Result |
|---|---|
| `test_instructions.py`: all 4,096 opcode and operand values, reserved ones included, in lockstep with the ISS | 4,020 complete at least once. The other 76 cannot complete: 64 HALT encodings, and 12 `WAIT 1` on inputs that always read 0. They have their own test |
| Same test: 63 opcode and field pairs (all except HALT) x 0, 1, 2 side-set pins x no delay, longest delay | all 378 reached |
| Same test: 13 kinds of stall (WAIT by source and polarity, PUSH, PULL, autopush, autopull, MEASURE) | all entered and left |
| `test_measure.py`: every threshold, one tick either side, two dividers, equal and wrongly ordered thresholds, full FIFO | 5 of 5 pass |
| `test_registers.py`: every configuration bit, all 16 capture records with times up to 0xFFFE, 8-bit WAIT PAT, long pulses | 4 of 4 pass |
| `test_stop_meets_halt.py`, `test_sigrok_rtl.py` (written by the programs session) | 1 of 1, 7 of 7 pass |
| `test_instructions.py` (first 3 rounds only) and `test_measure.py` on the locally routed netlist | 2 of 2, 5 of 5 pass |
| GitHub run with all of these (commit 0dbdfde) | gds and precheck pass, RTL tests 62 of 62, gate level 50 of 50 |
| RTL coverage (`test/coverage/`, Verilator 5.020) | 166 of 166 lines, 114 of 114 branches, 2,611 of 2,690 signal bits |
| The same recordings replayed in Verilator | 6,184,504 clocks, every output pin equal to Icarus |

The 79 signal bits never seen to change are fixed at 0 by the design: unused bits of read-back values, inputs I[13] to I[15], and the top bit of half the divider. The first coverage run also listed real holes, now closed: no test had read capture records 8 to 15, stored a time above 63 clocks and read it back, or set some bits of PAT and T_MID.

The full default list, run once in one simulation as GitHub does: 62 of 62 tests pass in about 7 minutes.

**Clock crossing.** Traced in the locally routed netlist (`r30`, 24 Dec), pin by pin: each of the 16 input pins drives exactly one flop, that flop drives exactly one second flop, and only buffers, inverters or delay cells lie on the way. No logic sees a pin before the second flop. `rst_n` reaches only the two flops of the reset synchroniser. The layout tool put delay cells between the two flops to fix hold time, which takes a little of the settling time. The PDK gives no metastability figures, so the failure rate is not calculated.

## Planted bugs (mutation test)

Ten bugs were chosen before any run and planted one at a time in scratch copies (`test/run_mutations.py`). "lockstep" here is 40 random programs. Row 0 is the real RTL.

**First run: 8 of 10 caught.** The target in verification-plan.md was 9.

| # | Planted bug | lockstep | chip_protocols | directed | host_port | long_counters | formal |
|---|---|---|---|---|---|---|---|
| 0 | none (reference) | pass | pass | pass | pass | pass | pass |
| 1 | last delay tick is skipped | CAUGHT | CAUGHT | CAUGHT | pass | pass | CAUGHT (engine, pins) |
| 2 | wrap also happens above WRAP_TOP | CAUGHT | pass | CAUGHT | pass | pass | pass |
| 3 | main write wins over side-set | CAUGHT | CAUGHT | pass | pass | pass | pass |
| 4 | MEASURE T_LO boundary off by one | CAUGHT | pass | pass | pass | pass | pass |
| 5 | push into a full FIFO accepted if a pop comes in the same clock | pass | pass | CAUGHT | pass | pass | CAUGHT (engine, fifo, pins) |
| 6 | autopull one bit late | CAUGHT | CAUGHT | CAUGHT | pass | pass | pass |
| 7 | flag clear wins over set | pass | pass | pass | pass | pass | pass |
| 8 | FLIP/MUTE forgotten when the instruction stalls | CAUGHT | pass | CAUGHT | pass | pass | pass |
| 9 | divider not restarted if HALT and run=1 meet | pass | pass | pass | pass | pass | pass |
| 10 | capture time stamp wraps silently | pass | pass | pass | pass | CAUGHT | pass |

The two missed bugs, 7 and 9, also passed 1,000 random programs each, so more seeds would not have found them:

| # | Why it was missed | Fix |
|---|---|---|
| 7 | No test made both engines write the same flag in the same clock | `test_same_clock.py`: two loops of 3 and 4 ticks that meet |
| 9 | The directed test ran with DIV_INT = 1, where the divider counter is always 0, so a missing restart cannot be seen | `test_same_clock.py`: the same case with DIV_INT = 7 |

The table and the 1,000-program runs used the random generator as it was before this test. It has since been changed to make flag writes collide, and now finds bug 7 within 40 programs. Bug 9 still needs the directed test. (Reported by the thread that owns the generator; it also reran the real RTL: 1,004 programs, 0 mismatches.)

**With the two new tests all 10 are caught**, and the real RTL passes both. The new tests were written after seeing the misses, so 8 of 10 is the fair measure of the original test set. Bugs 4 and 10 were caught by one test file only.

## Area and timing estimates (23 Dec, replaced by "Routed timing" below)

Yosys synthesis with the CMOS5L cells, then placement and timing repair in OpenROAD (February 2024 build) on the 8x4 floorplan. **No clock tree and no routing; wire delays are estimated from placement.** The Tiny Tapeout flow uses a newer tool and will give other numbers.

| Version | Cell area after synthesis | Utilisation after placement | Slack at 60 MHz, slow 1.08 V 125 C | Slack at 60 MHz, typical |
|---|---|---|---|---|
| Two engines, no fault slot | 307,217 um2 | 28 % | -0.10 ns | +5.97 ns |
| With fault slot | 313,479 um2 | 29 % | +0.15 ns | +6.07 ns |
| With fault slot and capture | 362,019 um2 | 33 % | -0.15 ns | +5.93 ns |

The repair step stops once slack is about 0, so these numbers do not show the best possible speed. With a 12 ns target the first version reached about 14.6 ns.

| Fetch, at a 12 ns target | Slow corner slack | Total negative slack |
|---|---|---|
| Read IMEM and execute in the same clock (kept) | -2.55 ns | -410 ns |
| Instruction register loaded one clock ahead | -2.71 ns | -1,362 ns |

Cells and flops, complete RTL: 20,921 cells, 3,719 flops. Area by block, from a synthesis that keeps the hierarchy (347,000 um2 in total):

| Block | Area each, um2 | Count |
|---|---|---|
| Instruction memory | 77,382 | 2 |
| Engine core, without the blocks below | 29,326 | 2 |
| Configuration registers | 12,194 | 2 |
| FIFO, 4 x 16 | 5,579 | 4 |
| MEASURE | 3,984 | 2 |
| Divider | 3,932 | 2 |
| Fault slot | 2,846 | 2 |
| Pin mapper | 2,335 | 4 |
| Capture unit with its 16 x 32 FIFO | 45,914 | 1 |
| SPI host port | 3,871 | 1 |

## Routed timing (24 Dec 2026)

The same steps as the TT GDS action, run without Docker: LibreLane 3.1.0rc1, IHP-Open-PDK e73adb40 (the commit LibreLane pins), tt-support-tools, 8x4 floorplan. The tools come from nixpkgs (OpenROAD 26Q4, Yosys 0.72), **not from LibreLane's own container, so the GitHub run can differ**. `src/` is unchanged.

| Run | Slack slow 1.08 V 125 C | Slack typical | Worst hold slack | Routing violations |
|---|---|---|---|---|
| 60 MHz, stock wire load | **-6.38 ns**, 426 endpoints fail | +2.10 ns | +0.10 ns | 0 |
| 60 MHz, first tuned settings (margins 1.5 and 0.1 ns) | +0.18 ns, 0 fail | +6.19 ns | +0.03 ns | 0 |
| 60 MHz, **settings below** (margins 3.0 and 0.2 ns) | **+1.17 ns**, 0 fail | +6.83 ns | **+0.09 ns** | 0 |

Slack includes 0.25 ns clock uncertainty and 5 % derating. At 50 MHz add 3.33 ns, so the first layout would miss 50 MHz as well (about -3.0 ns, calculated, not run). A setup violation in any corner fails the flow: we ran that check on the first layout and it stopped with "Setup violations found in nom_slow_1p08V_125C". With stock settings the GitHub build would be red.

**Cause.** The flow sizes gates with 0.092 fF/um of wire, the technology file value. Our routed layout extracts at 0.183 fF/um (393 pF over 2.15 m of wire); half of that is coupling to neighbouring wires, which the first number leaves out. It also averages in TopMetal1, a layer TT designs cannot use. Gates came out too weak: one NOR gate alone took 2.5 ns.

**Where 0.183 comes from.** It is measured on our own layout with the PDK's extraction rules. It is not a number the PDK publishes, and it was fixed before any run used it. A second layout, routed with different settings, extracts at 0.181. The CMOS5L rule file is a link to the SG13G2 one, so its accuracy for this metal stack is IHP's choice [verify].

**Settings** (`src/config.json`; Khush approved them on 24 Dec):

| Setting | Stock | Used | Why |
|---|---|---|---|
| `LAYERS_RC`, `SIGNAL_WIRE_RC_LAYERS`, `CLOCK_WIRE_RC_LAYERS` | not set | 0.183 fF/um, Metal2 to Metal4 | real wire load |
| `PL_RESIZER_SETUP_SLACK_MARGIN` | 0.05 ns | 3.0 ns | placement reaches 2.3 ns, and routing then uses about 1.2 ns of it |
| `PL_RESIZER_HOLD_SLACK_MARGIN` | 0.1 ns | 0.2 ns | routed hold slack goes from 0.03 to 0.09 ns |
| `GRT_ADJUSTMENT`, `GRT_LAYER_ADJUSTMENTS` | 0.3, none | 0.17, half of Metal2 reserved | one stock run stopped with a routing error; Metal2 was overloaded and Metal4 almost empty |
| `PL_TARGET_DENSITY_PCT` | 60 | 45 | cells spread out, routing converges |
| `CLOCK_PERIOD` | 20 | 16.667 | D3 |

The template invites changes to density and clock period, and the TT FAQ has users add their own lines to this file. No TT page found names the wire-load settings.

**What the larger margins cost.** 34,617 cells instead of 31,715, and 47 % utilisation instead of 43 %. The new run reused the placement of the first one: the flow reads these two margins only in the timing repair step after the clock tree, so a run from the start should give the same result. That full run has not been done.

**Checks on both tuned layouts.** Each line was run on each layout:

| Check | Result |
|---|---|
| LVS (layout against netlist) | match |
| Antenna, slew and load violations | 0 |
| KLayout design rules, 359 rules, net tracing off | 0 violations |
| NW.b and NW.b1, the two rules that need net tracing | pass by a stricter check: no NWell spacing under 1.8 um |
| Routed netlist against the ISS, 6 random programs | match (no wire delays in this simulation) |
| Routed netlist, 16 protocol tests | 16 pass |

The design rule deck as TT ships it does not finish here, because it also traces every net. We ran it in a scratch copy with that part off. The other 9 of the 10 TT precheck checks pass on the first layout; they were not repeated on the second. Magic DRC did not finish in 45 minutes. The GitHub run covered both, see below.

**GitHub run (24 Dec, commit 84e98d3, LibreLane 3.1.0, same settings).** The numbers are from the job logs.

| | Local run | GitHub run |
|---|---|---|
| Slow corner slack at 60 MHz | +1.17 ns | about +1.68 ns (from the reported 66.7 MHz maximum clock) |
| Typical corner slack | +6.83 ns | about +7.18 ns (from 105.4 MHz) |
| Setup, hold, slew and load checks | pass | pass |
| LVS, antenna | pass | pass |
| Magic DRC | did not finish | pass |
| TT precheck with the full KLayout deck, net tracing on | not finished | pass (deck took 45 min) |
| Gate-level tests | 16 of 16 protocol tests | 43 of 43 |

The log table cuts off the exact slack values, so the slack is computed from the maximum clock and exact hold slack is not known, only that no corner fails.

**RTL variant, not adopted.** Choosing between PC and host address one clock early (a `fetch_addr` register) reaches 2.96 ns after placement, against 2.33 ns for the current RTL with the same settings; it was not routed. Earlier comparisons at smaller margins showed no gain. The first version had a real bug: the host read program memory back one clock late, and `test_imem_write_right_after_stop` caught it. The fixed version adds a second host address output (`addr_next`), and passes lint, 5 proofs, all 42 tests and 1,000 random programs. **Recommendation: leave the RTL as it is.** The settings alone give enough slack and the simpler fetch is easier to explain.

**Running one test alone.** `test_imem_write_right_after_stop` fails if it runs alone on a fresh simulation: the host port reads ahead by one word, and that word was never written, so the simulator returns X. With the whole file it passes, 20 of 20, because earlier tests filled the memory. The RTL is correct; the test should write the next word too.

## What we took from others on AI-assisted RTL

| Finding | Source | What we do |
|---|---|---|
| A checked, structured spec before any Verilog gave most of the gain, more than the debug loop | [arXiv 2607.18519](https://arxiv.org/pdf/2607.18519) | Settle isa.md first, then code |
| Small blocks came out fine; the bugs were between modules (encodings, widths) | [arXiv 2512.00016](https://arxiv.org/html/2512.00016v1) | Compare the whole chip with a model in every clock |
| Formal can pass while checking nothing; one Yosys version dropped `bind` modules silently | [arXiv 2607.28877](https://arxiv.org/pdf/2607.28877) | Properties are instantiated directly, not with `bind` |
| A reviewer asked for problems always finds some; fixing all of them adds needless layers | [Claude Code docs](https://code.claude.com/docs/en/best-practices.md) | The stop rule above |

## Second set of planted bugs (27 Dec)

An AI reviewer planted 19 more bugs, aimed at what an engine restart clears. Seven were caught, three make no difference at
the pins and registers, one run did not finish, and **eight got through**. The random host never restarted an engine without also starting
it, so no number of random programs could have found the second one below.

| Planted bug | Caught now by, in `test/test_restart.py` |
|---|---|
| STOP fault and run=1 in one clock: divider not restarted | `test_stop_fault_meets_run` |
| restart without run does not clear HALTED | `test_restart_alone_clears_halted` |
| restart does not clear the MEASURE class | `test_restart_clears_the_pulse_class` |
| restart does not clear the MEASURE width | `test_restart_inside_measure` |
| restart of a running engine does not reset the divider | `test_restart_of_a_running_engine_restarts_its_divider` |
| OWN conflict not seen on pins 8 to 15 | `test_owner_conflict_on_every_pin` |
| a FAULT_CTL write does not end a LATE hold | `test_new_fault_ends_a_late_hold` |
| a burst does not carry from address 0x7F to 0x80 | not tested; nothing uses it |

The unchanged RTL passes all seven tests: the gap was in the tests, not in the chip. The random host now also restarts without starting.

## Third set: 808 planted by script (28 Dec)

`test/run_mutants.py` makes one small change in one line of the RTL at a time: a swapped operator, a constant plus one, a
register that is never written. The tests ran on every one (GitHub, commits 091db18 and, with the new tests, 21f55b8).

| Result | Planted bugs |
|---|---|
| caught by the tests of 27 Dec | 743 |
| did not compile | 2 |
| got through | 63 |
| of these, caught now by `test/test_dirty_state.py` | 38 |
| of these, no effect that a program or host can see | 25 |

Most of the 38 were registers that a second reset or a restart would not have cleared: the tests always began with a fresh chip.
The unchanged RTL passes the new tests, so again the gap was in the tests. The 25 were judged by reading, by Claude:

| Changed | Why nothing changes |
|---|---|
| reset of `prev` (capture), `start_level` (measure, twice), `cnt` and `acc` (divider), nine SPI registers, `sync_out` | written again before their first use: at the start, by the first clock, or by CSn high |
| `>` to `>=` in four limits (OUT and SET count, ISR and OSR counter) | at the limit both sides give the same value |
| upper bits of five constants in the engine | the bits are cut off by the count that goes with them |
| the bit shifted into the SPI transmit register | seen only on MISO during a write, where the host does not read |

# Decisions log

One line per decision: date, decision, why, alternatives that lost. Newest last. Owner: K = Khush, C = Claude (proposal) → K (approval).

| # | Date | Decision | Why | Lost alternatives |
|---|---|---|---|---|
| D1 | 2026-12-07 | Positioning: a small, explainable entry, not a protocol-count race | At least 9 mature public entries; Jane Street fabs about 4 (roadmap §0) | Breadth race (unwinnable in about 35 human hours) |
| D2 | 2026-12-07 | Architecture "TOCK": 2 PIO-derived engines, 16-bit, flop IMEM 2×64×16 | Smallest design that shows flexibility; every gate defensible | SRAM macro ("not proven in silicon"), RISC-V + PIO, 4 engines |
| D3 | 2026-12-07 | Clock target 60 MHz, fallback 50 MHz | Board-native and TT-confirmed [rules p.9]; one entry sees about 48 MHz slow-corner. 24 Dec: routed locally at +1.17 ns slow corner with tuned flow settings (approved by K); stock settings fail at -6.38 ns (rtl-review.md) | 100 MHz (no margin) |
| D4 | 2026-12-07 | Verilog (Icarus-compatible), no Hardcaml | Khush's strength; template flow; less tool risk | Hardcaml (new language, MarcosAsh/Wirelingo already use it) |
| D5 | 2026-12-07 | Host link: SPI target on ui_in[2:0] + uo_out[7] | Leaves all uio + 7 uo + 5 ui for protocols | Parallel bus (pin hungry), I2C host (slow, complex) |
| D6 | 2026-12-07 | Unknown-protocol demo DHT22, written only after the `rtl-freeze` tag; NEC IR is the backup | Real sensor, human-checkable, not in competitor READMEs | WS2812 (common), CAN (too heavy) |
| D7 | 2026-12-07 | Public repo from day 1; single-file Python tools; full AI log; freeze 3 Jan, submit 16 Jan; buy no hardware; no FPGA | Roadmap defaults accepted by K | |
| D8 | 2026-12-07 | **Signature 1 = Pulse Classifier (MEASURE), replacing the condition-LUT (ECU)** | Novelty check: ECU covered by Wirelingo (qualified WAIT), LOOM (mask/value), Nuntius (LCT). No hardware pulse classifier found in 6 repos (`research/novelty_check.md`) | Keep ECU (incremental), drop to 1 signature |
| D9 | 2026-12-07 | Keep a LOOM-style `WAIT PAT` (mask/match on 8 pins) as baseline, credited | 16 flops; I2C START/STOP become 1 instruction without claiming novelty | Full ECU |
| D10 | 2026-12-07 | Plan on **6 h/week** from K (about 31 h total) | K's constraint | 8-9 h/week |
| D11 | 2026-12-07 | MEASURE W counts from its own first tick (W = pulse − 1 after `wait 1`) | Simplest hardware; host library hides the −1 | Counting from the edge (needs an extra edge register per pin) |
| D12 | 2026-12-23 | isa.md 6.2-6.3: same-clock and FIFO rules (engine sees start-of-clock state, host write lands last, full/empty decided at start of clock) | The lockstep test compares every clock, so every tie needs one answer | Leaving it to the RTL | C (RTL thread reviews) |
| D13 | 2026-12-23 | isa.md 6.4: a host access takes effect 3 clocks after the pad SCK edge; SPI reads run at clk/8, writes at clk/4 | MISO returns 3 clocks after the falling edge, so reads at clk/4 cannot work | Look-ahead MISO shift (more logic, tighter timing) | C |
| D14 | 2026-12-23 | MEASURE: class 3 is checked first; MERR is true after reset until the first MEASURE | Only matters when thresholds are out of order; one rule for ISS and RTL | Class order 0,1,2,3 | C |
| D15 | 2026-12-23 | Reserved MOV codes are no-ops; ERR.ILLEGAL is set when the instruction completes; out-of-range counts saturate | Matches "reserved = no-op" in isa.md 2; the ISS wrote a pin or register before | Undefined behaviour | C |
| D16 | 2026-12-23 | **RTL go-ahead.** K approved starting chip design; K no longer has to review isa.md first (the RTL thread reviews it) | K's message, relayed by the coordinator | Waiting for K's review | K |
| D17 | 2026-12-23 | (proposed) Cloud-first setup, no laptop step | K asked for this on 23 Dec (from the re-plan thread) | Local WSL2 setup first | K asked |
| D18 | 2026-12-24 | `rtl-freeze` moves 3 Jan to 6 Jan; submission stays 16 Jan | Three more days of verification before the tag; K chose "Yes, freeze on 6 Jan" on a decision card | Freeze 3 Jan | K |
| D19 | 2026-12-23 | Formal property 3 is "uio_oe is 0 from reset until an engine runs, and on unowned pins", not "while halted" | HALT keeps PINDIR, so the old property was false | Changing HALT to release pins | C |
| D20 | 2026-12-23 | isa.md 6.2-6.3: config reads back clamped values; CTRL and unmapped read 0; IMEM reads 0 while the engine runs; HALT + run=1 in one clock restarts the engine's divider with HALTED 0; stop then run resumes mid-instruction | The text did not decide these (raised by the RTL thread); bring-up scripts need readback | Second IMEM read port (a 64:1 x16 mux per engine) | RTL thread proposed, C agreed |
| D21 | 2026-12-23 | **Signature 1 = fault slot (isa.md 4b). MEASURE stays as a normal instruction.** The write-up leads with crash tests against public receiver cores. Supersedes D8's "signature" status | K chose "Yes, add the fault slot" (decision card). Strategy review: `research/strategy_review_2026-12-23.md` | MEASURE as headline (already in rival entries) | K (register layout and corner cases: C) |
| D22 | 2026-12-23 | Stop rule: if the fault slot is not passing lockstep by 1 Jan, ship without it | Protects the freeze | Slipping the freeze | C proposed in the review, K not asked separately |
| D23 | 2026-12-23 | Capture unit as isa.md 4c: 16 records of {DT, fault flags, I[12:0]}; first record at start; stops at the first lost record | Settled by the RTL thread from C's proposal | uo_out pins in the record; deeper FIFO | C |
| D24 | 2026-12-23 | Host loader fills unused IMEM with HALT and restarts after loading; SPI reads at most clk/12 on the board | Unloaded IMEM is random; SCK is asynchronous to clk on silicon | Resetting IMEM (2,048 reset loads) | C |
| D25 | 2026-12-24 | isa.md section 9 closed: FIFOs stay 4 deep; no MEASURE glitch filter; combinational fetch; no reset-level register for output pins (reload and reset rules in 9.1) | RTL thread: 4x16 FIFO 5,579 um2, 43 % placed utilisation; moving the address select one clock earlier gave no gain once wire load was correct; 1 clk low on a one-write restart | 2-deep FIFOs, registered fetch, idle-level register | C (RTL thread), K not asked |

## Re-checked cut list for 6 h/week (D10)

Khush's hours, planned: W0 3 (GITEX) · W1 6 · W2 4 (travel, phone) · W3 6 · W4 6 · W5 6 = **31 h**, down from about 50.
Khush's time goes to: reviewing PR summaries (about 35 %), learning the must-know concepts (about 25 %), write-up voice and final checks (about 30 %), decisions and setup (about 10 %). Claude does all RTL, tests, tools and first drafts.

**Moved because of the cut (decided now, not "if behind"):**
1. NEC IR: SHOULD → **STRETCH**.
2. Capture depth 32 → **16** by default (parameter; raise it if area allows).
3. Mutation smoke test 20 → **10** hand-picked bugs.
4. Formal: 4 properties → **3** (timing contract, FIFO safety, pins released after reset). The host-port property becomes STRETCH.
5. Write-up target ≤ 10 pages → **≤ 8 pages** + appendix.
6. Video: dropped unless W5 has spare time.

**Cut order if still behind (unchanged order, shorter list):**
1. SPI/I2C target roles
2. Area-fill parameters
3. microcotb hardware-in-the-loop packaging (keep only a documented plan)
4. Capture 16 → 8
5. Second engine
6. Fractional divider (integer only)

**Never cut:** precheck, GL test, lockstep vs ISS, the MEASURE feature, the DHT22 post-freeze demo, the AI-use section.

# CLAUDE.md: TOCK (Jane Street Protocol Emulator ASIC entry)

TOCK is a reprogrammable protocol-emulator chip for Tiny Tapeout IHP (SG13CMOS5L, shuttle TTIHP27a), 8x4 tiles. It has 2 PIO-derived 16-bit engines plus a hardware Pulse Classifier (`MEASURE`). **Headline feature (chosen 23 Dec): the fault slot**, which runs an unchanged program with one chosen fault, and a crash-test report on public receiver cores. Spec and rules: the strategy review, section 8, until it is in `docs/isa.md`. Never write "first" or "only" about it. Team: Khush (owner, reviews, decides) and Claude (writes most code). Deadline: **18 Jan 2027, 11:59 pm AoE. Internal submit target: 16 Jan.**

## Source of truth
- `docs/isa.md` is the spec. The RTL, the ISS (`tools/tock_iss.py`) and the assembler (`tools/tock_asm.py`) all follow it. When two disagree, fix whichever one the spec says is wrong. Never change the spec to match the RTL without a line in `docs/decisions.md` and Khush's approval.
- **ISS independence:** never read `src/` when changing `tools/tock_iss.py`. Work from `docs/isa.md` only. This independence is a verification claim in the write-up.
- `PLAN.md` holds the current dates, triggers and cuts (it replaces `ROADMAP.md` section 9). `ROADMAP.md` holds the research. `docs/decisions.md` lists every decision (D-numbers). `docs/budget.md` has area, timing and hours.

## Rules
0. **Cloud first.** Anything a cloud session or GitHub Actions can do never goes on Khush's list. Khush gets only decisions, reviews and steps that need their own accounts, doable on a phone. Khush gave the RTL go-ahead on 23 Dec 2026: including the fault slot.
   - Claude reviews every RTL change before Khush sees it, from the viewpoint of a hardware engineer at Jane Street, Cadence or Synopsys. Fix, then review again.
   - Keep RTL and docs simple enough that Khush can explain every line. Clear and small beats clever. `docs/ai-log.md` and the write-up still state AI use accurately: the competition rules ask for it.
1. Khush has about 6 h/week. Keep each PR small, with a 10-line summary a phone can read: what changed, a test pass/fail table, and what needs Khush's decision.
2. Never invent Tiny Tapeout limits, pin counts, tool flags or numbers. Cite the source (rules page, TT docs, template file). Mark anything unconfirmed **[verify]**.
3. After the `rtl-freeze` tag (target 6 Jan): **no RTL changes** except bug fixes that Khush approves, each logged in `docs/decisions.md`. Programs (`examples/`) may still change. That is the flexibility claim.
4. Never weaken, skip or delete a test to get green. A failing test is a finding: log it in the bug log in `docs/verification-plan.md` §5.
5. Update `docs/ai-log.md` in every PR: what Claude did, what Khush did, and how it was checked.
6. Ask Khush before: changing the ISA, changing `info.yaml` tiles/clock/top module, changing `src/config.json`, adding an SRAM macro, or anything else in the cut list in `docs/decisions.md`.
7. Commit messages: `area: imperative summary` (for example `rtl: add engine divider`, `docs: isa MEASURE alignment`).

## RTL style (Verilog-2005 that Icarus 12 and Yosys accept)
- `` `default_nettype none `` at the top of every file. One module per file in `src/`. Every file is listed in `info.yaml` `source_files` **and** in `test/Makefile` `PROJECT_SOURCES`.
- Top module `tt_um_<github-username>_tock`, with the exact TT port list from the template's `src/project.v`.
- Single clock `clk`. Synchronous logic on `posedge clk`. Reset is `rst_n` active low. **No `initial` blocks in synthesizable code** (flops don't power up at 0: rules p.10). No latches. No combinational loops.
- Every `ui_in`/`uio_in` signal an engine uses goes through a 2-flop synchronizer (isa.md 1.2).
- All outputs are assigned. Unused inputs are collected into `wire _unused = &{...};` as the template does.
- IMEM has no reset (isa.md 6.2). Everything else resets.
- Parameters for sizes (`IMEM_DEPTH`, `FIFO_DEPTH`, `CAP_DEPTH`, `N_ENGINES`), so area can be tuned without editing logic.

## Commands
```sh
python3 -m pytest tools/tests -q                    # assembler + ISS unit tests (seconds)
python3 examples/run_uart_tx.py --baud 115200       # UART TX on the ISS, decoded independently
cd test && make -B                                  # cocotb RTL tests (Icarus)
cd test && make -B GATES=yes                        # gate-level (needs gate_level_netlist.v from the gds action)
python3 tools/tock_asm.py examples/uart_tx.tasm     # assemble
```
Hardening, precheck, gl_test, docs and viewer run in GitHub Actions (`.github/workflows/`, `tt-gds-action@ttihp27a`). The tag moves: it switched to LibreLane 3.1.0rc1 on 8 Dec 2026. Record the version from each gds log next to its numbers.

## Environment
- Start of every cloud session: `bash scripts/setup_tools.sh --cloud`, then `. ~/.venvs/tock/bin/activate`. It installs and smoke-tests Icarus, Verilator, cocotb, SymbiYosys and sigrok (under a minute on 23 Dec 2026). Commit and push before the session ends; the container's disk is temporary.
- Khush reviews on a phone. **One PR per day**, results as Markdown tables in `$GITHUB_STEP_SUMMARY`, nothing to download.
- OSS CAD Suite's `vvp` breaks cocotb (it sets `PYTHONHOME`). Use its tools only through the wrapper: `formal sby ...` (`~/.local/bin/formal`).
- The cloud session has Icarus 12.0; the gl_test action uses 13.0. If only gl_test fails, suspect this early.
- sigrok-cli 0.7.2 silently decoded nothing from small Icarus VCDs. Convert to raw samples first, and treat empty decode output as a failure.

## Layout
```
src/            RTL (tt_um_*_tock.v and submodules)
test/           cocotb tests (template Makefile, tb.v)
tools/          tock_asm.py, tock_iss.py, tests/
examples/       *.tasm programs, runners, expected waveforms
formal/         SymbiYosys .sby files (from W3)
docs/           info.md (TT datasheet page), isa.md, decisions.md, budget.md, verification-plan.md, ai-log.md
scripts/        setup_tools.sh
prompts/        milestone briefs (M0.md)
```

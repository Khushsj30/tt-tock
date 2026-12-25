# How I used AI on TOCK

## My goal and my rules

I set out to enter the Jane Street protocol emulator competition on about 6 hours of my own time a week (D10). I directed the project and used Claude (Anthropic) to do the bulk of the engineering. My rules for it: keep the RTL simple enough that I can explain it line by line, automate whatever can be automated, and disclose the AI use.

## My decisions

I used AI to lay out options and weigh pros and cons, then made these calls. Alternatives are in [`decisions.md`](decisions.md).

| Date | I decided | Instead of |
|---|---|---|
| 7 Dec | To approve the roadmap only with changes: 6 h/week, and a novelty check first | The first roadmap |
| 7 Dec | `MEASURE` (pulse classifier) as the signature feature | The condition-LUT idea, which other entries already had |
| 23 Dec | To start the RTL, with reviews from a hardware engineer's point of view | Waiting until I had reviewed the specification |
| 23 Dec | The fault slot as the headline (D21) | `MEASURE` as the headline |
| 23 Dec | A stronger model for design and reviews, a faster one for tests and docs | One model for everything |
| 24 Dec | Tuned flow settings for 60 MHz | The stock template settings |
| 24 Dec | RTL freeze on 6 Jan (D18) | 3 Jan |

## What I checked myself

As of 25 Dec I have not reviewed the RTL, the specification or the test results line by line. I set up the repository, asked for the README to be rewritten, and merged the first pull request.

## What Claude did, and how it was checked

| Work (dates) | What Claude did | How it was checked |
|---|---|---|
| Research and plan (7 Dec) | Roadmap; read other public entries' specs | Limits cited to the rules or Tiny Tapeout files; commit hashes recorded |
| Specification and tools (7, 23 Dec) | `isa.md`, assembler, simulator, example programs, unit tests | Unit tests; UART, SPI and I2C against independent device models. A test caught a timing subtlety in `MEASURE` |
| RTL (23 Dec) | All of `src/`, formal properties, two rounds of self-review. The session that wrote the RTL had read the first version of the simulator | 1,004 random programs with 0 mismatches; directed and protocol tests; 5 blocks proved; 10 planted bugs, 8 caught at first and 10 after added tests |
| Fault slot and crash tests (23, 24 Dec) | Fault slot; crash tests on 17 public cores; DHT22 sensor model | Every run checks its no-fault case first. 119 of 119 results the same on RTL; sweep 2,751 of 2,758, the rest at tolerance edges. Two test-harness bugs found and fixed |
| Layout and timing (24 Dec) | Found the wire load was underestimated; proposed the settings; tried an RTL change and dropped it | Local routing in all corners; design rules; routed-netlist tests |
| GitHub build (24 Dec) | Pushed the design | Tiny Tapeout build, precheck and 43 of 43 gate-level tests passed on GitHub |
| Documents (7 to 25 Dec) | README, design notes, decision log, write-up draft, this log | Numbers traced to the file that records them |

Some work ran unattended, including overnight on 24 Dec. Some design questions were settled by Claude without asking me (D25). All reviews so far are AI self-reviews, and no engineer has reviewed the design.

The earlier session-by-session log is in the git history of this file.

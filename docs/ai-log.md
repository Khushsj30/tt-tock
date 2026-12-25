# TOCK project log: my decisions, the work and how it was verified

## My direction

I set out to enter the Jane Street protocol emulator competition on about 6 hours of my own time a week (D10). My rules: keep the RTL simple enough that I can explain it line by line, automate whatever can be automated, and disclose the AI use.

## My decisions

The calls I made. Alternatives are in [`decisions.md`](decisions.md).

| Date | I decided | Instead of |
|---|---|---|
| 7 Dec | To approve the roadmap only with changes: 6 h/week, and a novelty check first | The first roadmap |
| 7 Dec | `MEASURE` (pulse classifier) as the signature feature | The condition-LUT idea, which other entries already had |
| 23 Dec | To start the RTL, with reviews from a hardware engineer's point of view | Waiting until I had reviewed the specification |
| 23 Dec | The fault slot as the headline (D21) | `MEASURE` as the headline |
| 23 Dec | A stronger model for design and reviews, a faster one for tests and docs | One model for everything |
| 24 Dec | Tuned flow settings for 60 MHz | The stock template settings |
| 24 Dec | RTL freeze on 6 Jan (D18) | 3 Jan |

## AI use

I used Claude (Anthropic) for the research and for most of the building: it wrote most of the RTL, tools, tests and documentation. I went through almost all of the RTL to understand how it works; I'm a student, not an RTL expert. The review rounds were done by AI, and no outside engineer has reviewed the design. Some work ran unattended, and some design questions were settled without me (D25).

## The work and how it was verified

This is the work done with Claude.

| Area (dates) | Work | Verified by |
|---|---|---|
| Research and plan (7 Dec) | Roadmap; study of other public entries' specifications | Limits cited to the rules or Tiny Tapeout files; commit hashes recorded |
| Specification and tools (7, 23 Dec) | `isa.md`, assembler, simulator, example programs, unit tests | Unit tests; UART, SPI and I2C against independent device models. A test caught a timing subtlety in `MEASURE` |
| RTL (23 Dec) | Two engines, fault slot, capture unit, host port, formal properties. The session that wrote the RTL had read the first version of the simulator | 1,004 random programs, 0 mismatches; directed and protocol tests; 5 blocks proved; 10 planted bugs, 8 caught at first and 10 after added tests |
| Crash tests (23, 24 Dec) | Faults sent to 17 public cores; DHT22 sensor model | No-fault case checked first in every run; 119 of 119 results the same on RTL; sweep 2,751 of 2,758, the rest at tolerance edges. Two test-harness bugs found and fixed |
| Layout and timing (24 Dec) | Wire load found to be underestimated; settings tuned; one RTL change tried and dropped | Local routing in all corners; design rules; routed-netlist tests |
| GitHub build (24 Dec) | Design built by the Tiny Tapeout flow | Precheck and 43 of 43 gate-level tests passed |
| Documents (7 to 25 Dec) | README, design notes, decision log, write-up draft, this log | Numbers traced to the file that records them |

The earlier session-by-session log is in the git history of this file.

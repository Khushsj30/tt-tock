# TOCK: my design decisions, how it was verified, and AI use

## Design decisions

| I chose | Over | Why |
|---|---|---|
| A fault slot as the headline: run a program unchanged with one chosen fault | `MEASURE`, the pulse classifier | Other entries already had pulse features. `MEASURE` stays as a normal instruction |
| 60 MHz with tuned flow settings for wire load | The stock template settings | With the stock settings a local run misses 60 MHz |
| Two small engines with flip-flop program memory | An SRAM macro, a RISC-V core | The smallest design that shows flexibility. Tiny Tapeout's SRAM example was not proven in silicon |
| Plain Verilog | Hardcaml | It is the language I am strongest in, with less tool risk |
| A DHT22 sensor program written only after the RTL freeze | Writing it now | It tests whether the frozen chip can take on a protocol by software alone |

The full list is in [`decisions.md`](decisions.md).

## How it was verified

| Check | Result | Where it ran |
|---|---|---|
| Random programs, RTL against a separate Python simulator, compared every clock | 1,004 programs, 0 mismatches | GitHub |
| Formal proofs (SymbiYosys, k-induction) | 6 of 6 | Cloud session, 2 Jan |
| Bugs planted on purpose in the RTL | 10: tests caught 8 at first, all 10 after tests were added | GitHub |
| Small changes planted by script all over the RTL | 808: tests caught 743 at first, 781 after tests were added; 25 have no visible effect, 2 did not compile | GitHub |
| Fault tests against 17 public receiver cores (harness not in this repository yet) | 119 of 119 results match between simulator and RTL; a wider sweep matches 2,751 of 2,758, the rest at timing tolerance edges | Local |
| Tiny Tapeout build at 60 MHz and precheck | Passed, no setup violations | GitHub |
| Gate-level tests on the placed and routed netlist | 82 pass, 1 skipped (28 Dec) | GitHub |

Nothing has run on silicon.

## AI use

I used Claude (Anthropic, Opus 5.6 and Sonnet 5.6) throughout. Claude did the research, wrote most of the RTL, tools, tests and documentation, and settled some smaller design questions itself (D25). I went through almost all of the RTL to understand how it works; I'm a student, not an RTL expert. The review rounds were done by AI, and no outside engineer has reviewed the design. On 26 December four more AI reviewers, on a different model from the one that wrote the RTL, criticised the whole entry; the corrections they led to are in the git history. After that Claude also wrote the SPI and I2C device programs, the low-speed USB programs and the demo board loader with their tests, each with one AI review. On 27 December three AI reviewers on Opus 5.6 went through the entry again. They found no mismatch between RTL and spec, but eight planted bugs that the tests missed (seven are caught now), wrong programs that the assembler accepted, and two traps for the host; Claude then added the tests, the assembler checks, the program guide and the rules for the protocol draw. On 28 December it wrote the USB mouse; one more AI review found three bugs in the mouse software, none in the chip, and they are fixed. On 2 January a model from another company (GPT-6 Astra) reviewed the entry. Claude checked its ten findings: two bugs in the demo board loader, the rest gaps in the specification, proofs, tests and README. It found no RTL bug.

The earlier session-by-session log is in the git history of this file.

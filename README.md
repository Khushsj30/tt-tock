![gds](../../workflows/gds/badge.svg) ![docs](../../workflows/docs/badge.svg) ![test](../../workflows/test/badge.svg) ![unit](../../workflows/unit/badge.svg)

# TOCK: a reprogrammable protocol emulator that can also break the rules on purpose

An entry for the [Jane Street Protocol Emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/), built for Tiny Tapeout IHP (SG13CMOS5L, shuttle TTIHP27a, 8x4 tiles). This is an independent student project, not affiliated with or endorsed by Jane Street.

TOCK runs small programs that drive and read pins with cycle-exact timing, so one chip can speak UART, SPI and I2C, as the controller or as the device, and act as a low-speed USB mouse (in simulation). Its **fault slot** then runs the same program, unchanged, with one chosen fault at one chosen moment, to see how the device on the other end reacts.

- Built by the Tiny Tapeout flow at 60 MHz: precheck passes, and the gate-level tests pass ([details](#status))
- Checked against a separate Python simulator on 1,004 random programs, with 0 mismatches
- Not yet in silicon

## My decisions

I set the direction for TOCK: what it should do, what to leave out and when to stop changing it. AI did the research and laid out the options, and I made these calls. Full log: [`docs/decisions.md`](docs/decisions.md).

| I chose | Over | Why |
|---|---|---|
| The fault slot as the headline feature | `MEASURE`, the pulse classifier | Other entries already had pulse features. `MEASURE` stays as a normal instruction |
| 60 MHz with tuned flow settings | The stock template settings | With the stock settings a local run misses 60 MHz |
| Two small engines with flip-flop program memory | An SRAM macro, a RISC-V core | The smallest design that shows flexibility. Tiny Tapeout's SRAM example was not proven in silicon |
| Plain Verilog | Hardcaml | It is the language I am strongest in, with less tool risk |
| A DHT22 sensor program written only after the RTL freeze | Writing it now | It tests whether the frozen chip can take on a protocol by software alone |
| RTL freeze on 6 January 2027, submit 16 January | Freezing on 3 January | Three more days of verification |

## The fault slot in one example

The UART transmitter is 7 instructions. Without editing it, arm the slot on one of them and send `a5 3c`:

| Fault | Armed on | A simple decoder on the pin reads |
|---|---|---|
| none | | `a5 3c` |
| `FLIP` data bit 3 | the data `out`, 4th run | `ad 3c` |
| `LATE`: hold data bit 3 back by 5/8 of a bit; everything after it slips too | the data `out`, 4th run | `4d 3c` |
| `FLIP` the stop bit | the stop `set`, 1st run | `a5` with a bad stop bit, then `fe` |

![UART pin with no fault and with three faults](docs/fault_demo.svg)

Shaded: where the pin differs from the first row. `!` marks a bad stop bit. The picture is drawn from the simulator (`examples/draw_fault_demo.py`).

Run it yourself: `python3 examples/run_fault_demo.py` (simulator, no hardware). Patching the program instead would break every pass through that instruction, not the one you choose. The fault fires once and disarms. Two registers set it up: which instruction and how many runs to skip, then which fault.

## What is inside

| Block | What it does |
|---|---|
| 2 engines | 16-bit instructions, 64 words of program memory each, fractional clock divider, TX and RX FIFOs. The programmer's model is derived from the RP2040 PIO |
| `WAIT PAT` | Waits for a mask-and-match pattern on 8 pins (idea credited to [LOOM](https://github.com/rajesh963/loom-protocol-emulator)) |
| `MEASURE` | Measures a pulse width and classifies it against thresholds, in one instruction |
| Fault slot | `LATE` holds an instruction, `FLIP` inverts its pin write, `MUTE` drops it, `STOP` halts the engine |
| Capture unit | Records pin changes with time stamps |
| Host port | SPI target: load programs, set registers, move data |

```
host --SPI--> registers --> engine 0 --+
                        \-> engine 1 --+--> pin owner merge --> output pins
input pins --> 2-flop synchroniser --> engines and capture unit
```

## Pins

| Pins | Use |
|---|---|
| `ui_in[0]`, `ui_in[1]`, `ui_in[2]` | Host SCK, MOSI, CSn (SPI mode 0) |
| `uo_out[7]` | Host MISO |
| `ui_in[7:3]`, `uio[7:0]` | Protocol inputs (`uio` is bidirectional) |
| `uio[7:0]`, `uo_out[6:0]` | Protocol outputs |

## Status

Results are from the GitHub runs of 27 Dec 2026, commit d309d25; tests added later are in the badges only. The badges above show the runs on the main branch.

| Check | Result | Where it ran |
|---|---|---|
| Chip build (GDS) at 8x4, clock target 60 MHz | passed, no setup violations | GitHub |
| Highest clock the build reports | 66.7 MHz slow corner (1.08 V, 125 C), 105.4 MHz typical | GitHub |
| Tiny Tapeout precheck | passed | GitHub |
| Gate-level tests on the built netlist | 65 pass, 0 fail, 1 skipped (it waits for the DHT22 program) | GitHub |
| RTL tests (cocotb, Icarus) | 84 of 84 pass | GitHub |
| Random programs, RTL against a separate Python simulator | 1,004 programs, 0 mismatches | GitHub |
| Formal proofs (SymbiYosys, k-induction) | 5 of 5 blocks | GitHub |
| Size | about 47 % of the 8x4 tile area | GitHub |
| Silicon | none yet | |

The timing uses flow settings that differ from the template, mainly the wire load. The reason and the evidence are in [`docs/rtl-review.md`](docs/rtl-review.md), "Routed timing".

Not verified: pad and board timing, analog behaviour of open-drain lines, anything on hardware.

## Try it without hardware

Needs Python 3.11 or later and `pytest`. The last line also needs Icarus Verilog and `pip install -r test/requirements.txt`.

```sh
python3 -m pytest tools/tests -q                  # assembler and simulator tests
python3 tools/tock_asm.py examples/uart_tx.tasm   # assemble a UART transmitter (7 words)
python3 examples/run_uart_tx.py --baud 115200     # run it on the simulator and decode the pin
python3 examples/run_fault_demo.py                # the same program with one fault at a time
cd test && make -B                                # RTL tests, about 10 minutes
```

## With the chip on the demo board

[`board/`](board/README.md) loads the example programs from the board's own microcontroller and arms the fault slot, from a Python
prompt. Tested against the RTL, not on hardware.

## Read more

| File | Contents |
|---|---|
| [`docs/isa.md`](docs/isa.md) | The specification: instructions, timing, registers, pins |
| [`docs/programs.md`](docs/programs.md) | Example programs and their measured limits |
| [`docs/your-own-program.md`](docs/your-own-program.md) | Write a program and run it, step by step |
| [`docs/held-out.md`](docs/held-out.md) | Rules for a test on protocols drawn by lot after the RTL freeze |
| [`docs/verification-plan.md`](docs/verification-plan.md) | What is checked, how, and the bugs found |
| [`docs/rtl-notes.md`](docs/rtl-notes.md), [`docs/rtl-review.md`](docs/rtl-review.md) | How the RTL works, reviews, timing |
| [`formal/`](formal/README.md) | What is proved and what is not |
| [`docs/decisions.md`](docs/decisions.md) | Design decisions and what lost |

## AI use

I used Claude (Anthropic) for the research and for most of the building: it wrote most of the RTL, tools, tests and documentation. I went through almost all of the RTL to understand how it works; I'm a student, not an RTL expert. The review rounds were done by AI, and no outside engineer has reviewed the design. Details are in [`docs/ai-log.md`](docs/ai-log.md).

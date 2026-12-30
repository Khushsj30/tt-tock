# Write your own program

From an empty file to a waveform, without hardware. The example drives WS2812 LEDs (NeoPixel): one wire, a long or a
short pulse for each bit, 24 bits per LED. It needs Python 3 and nothing else.

## 1. Plan the timing

A WS2812 bit lasts 1.25 us: high for about 0.4 us for a 0 and 0.8 us for a 1. So use 15 ticks per bit in three parts of
5 ticks: always high, high only for a 1, always low. A tick is then 1.25 us / 15 = 83.3 ns, which is 5 clocks at 60 MHz.

## 2. Write it

[`examples/ws2812.tasm`](../examples/ws2812.tasm):

```
.program ws2812
.side_set 1
.wrap_target
bit:
    out x, 1        side 0 [4]    ; next bit; the line is low for the last third
    jmp !x, zero    side 1 [4]    ; every bit starts high
    jmp bit         side 1 [4]    ; 1: stay high
zero:
    nop             side 0 [4]    ; 0: go low early
.wrap
```

- `side 0` sets the pin in the first tick of the instruction. `[4]` waits 4 more ticks. The brackets are typed.
- With `.side_set 1` every instruction needs its `side`, and a delay can be 0 to 7 (0 to 15 without side-set).
- After `.wrap` the engine continues at `.wrap_target`, at no cost in time.
- When there is no data, `out` waits by itself (AUTOPULL) with the line low.

`python3 tools/tock_asm.py examples/ws2812.tasm --hex` shows the words, and names the line if something is wrong.

## 3. Choose the registers

The program does not know its pins or its clock. The host sets them:

| Register | Value | Meaning |
|---|---|---|
| `DIV_INT` | 5 | clocks per tick |
| `SIDE_BASE` | 12 | side-set drives O12, which is pad `uo[4]` |
| `OWN` | `1 << 12` | this engine may drive O12. **Forget this and nothing comes out** |
| `SHIFTCTRL` | 8 | AUTOPULL, 16 bits per word, shift left: bit 15 goes first |
| `WRAP`, `SIDE_COUNT` | | taken from the program by the loader |

Pins: outputs O0-O7 are `uio[0:7]`, O8-O14 are `uo[0:6]`. Inputs I0-I7 are `uio[0:7]`, I8-I12 are `ui[3:7]`.
All registers: [`isa.md`](isa.md), sections 5 and 6.1.

## 4. Run it on the simulator

Save as `try_ws2812.py` in the top folder of the repository:

```python
import sys
sys.path += ["tools", "examples"]
import protocols as P
from tock_iss import Chip

chip = Chip()
P.load(chip.write, 0, "examples/ws2812.tasm",                       # engine 0; any path that ends in .tasm
       {"SIDE_BASE": 12, P.OWN: 1 << 12, P.SHIFTCTRL: P.shiftctrl(P.AUTOPULL)},
       (5, 0))                                                      # DIV_INT, DIV_FRAC
for word in P.ws2812_words([(255, 0, 0)]):                          # one red LED
    chip.write(P.ENG[0] + P.FIFO, word)                             # holds 4 words
chip.write(P.CTRL, 1)                                               # run engine 0
chip.run_cycles(2500)

edges = chip.edges("uo", 4)                                         # [(clock, level), ...] of pad uo[4]
high = [b[0] - a[0] for a, b in zip(edges, edges[1:]) if a[1]]      # length of every high pulse, in clocks
print("".join("1" if n > 37 else "0" for n in high))
```

It prints `000000001111111100000000` and then 8 zeros for the byte that fills the last word: green 0, red 255, blue 0.
To react while it runs, call `uo_out, uio_out, uio_oe = chip.step()` once per clock, and set `chip.ui_in` and
`chip.uio_in` for the input pads.

## 5. Break it

The program stays as it is. Before the run, choose an instruction by its address (0 for `out`, 3 for `nop`) and a fault:

```python
chip.write(P.ENG[0] + 0x16, 3 << 8 | 3)      # FAULT_AT: address 3, after letting it run 3 times
chip.write(P.ENG[0] + 0x17, 5 << 8 | 0x80)   # FAULT_CTL: arm, LATE = hold it back by 5 ticks
```

The `nop` ends the short pulse of a 0. Held back once, it makes the 4th pulse twice as long: the LED reads a 1, and the
output starts with `00010000`. FLIP would show nothing here: it acts on the pin writes of `out`, `mov` and `set`, not on
side-set. All four faults: [`isa.md`](isa.md), section 4b.

## 6. On the chip

```sh
python3 board/make_image.py examples/ws2812.tasm --div 5 --reg SIDE_BASE=12 OWN=0x1000 SHIFTCTRL=8
```

writes `ws2812.json` for the [demo board loader](../board/README.md). A 16-bit word lasts 20 us here and the FIFO holds
4, so more than two LEDs need a host faster than the board's Python. To test a program on the RTL first, copy
the shortest test in `test/test_chip_protocols.py`.

## Limits to plan for

- 64 words per engine, two engines. They can work together through the 8 flags.
- FIFOs hold 4 words each way, and one register access over SPI takes about 6 us at 5 MHz. Whatever must react faster
  has to be in the program.
- An input reaches the program 2 clocks late, and an output leaves 1 clock late.
- `wait` has no timeout. If the other side can go silent, let the host restart the engine.

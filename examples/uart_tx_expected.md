# UART-TX: expected waveform

Program: `examples/uart_tx.tasm`. Regenerate the numbers with `python3 examples/run_uart_tx.py`. The test `tools/tests/test_tools.py::test_uart_tx_decodes` checks them with a decoder that is independent of the ISS.

## Setup used for the tick-exact table

- `DIV_INT=1`, `DIV_FRAC=0`, so 1 tick = 1 clk, which keeps the numbers readable.
- TX on `O12` = `uo_out[4]`. This is TT's demo-board UART pin: the RP2350 reads it as USB serial (TT pinouts page, "UART to USB").
- The run starts at cycle 0. The host pushes `0x55` then `0xA3` before cycle 20.

## Edge list (cycle the pad changes, level)

| Cycle | Level | What | Why this cycle |
|---|---|---|---|
| 0 | 0 | reset level | pads reset to 0; the program has not driven yet |
| 2 | 1 | idle high | `set pins,1` runs in cycle 0; output latency is 2 cycles (isa.md 1.2) |
| 24 | 0 | start bit, byte 1 | `pull` waits for data in cycles 8-20, `set x,7` runs in 21, `set pins,0` in 22, +2 latency |
| 32 | 1 | bit0 = 1 | 0x55 = 0b0101_0101, sent LSB first, 8 ticks per bit |
| 40 … 88 | alternating | bits 1-7 | each edge 8 cycles apart |
| 96 | 1 | stop bit | after bit7 = 0 |
| 106 | 0 | start bit, byte 2 | stop = 8 ticks + `pull` + `set x` = **10 ticks** (≥ 1 bit, legal) |
| 114 | 1 | bit0 = 1 | 0xA3 = 0b1010_0011 |
| 130 | 0 | bit2 = 0 | bit1 = 1 held, so there is no edge at 122 |
| 154 | 1 | bit5 = 1 | bits 2-4 = 0 |
| 162 | 0 | bit6 = 0 | |
| 170 | 1 | bit7 = 1, then the stop bit | the line stays high (idle) |

ASCII view for byte 1 (`0x55`), one character = 8 cycles = 1 bit:

```
cycle  16  24  32  40  48  56  64  72  80  88  96  104
TX   ‾‾‾‾‾‾|___|‾‾‾|___|‾‾‾|___|‾‾‾|___|‾‾‾|___|‾‾‾‾‾‾‾‾|__ (byte 2 start)
            S   b0  b1  b2  b3  b4  b5  b6  b7  P (10 ticks)
```

## Real baud rates (60 MHz clk)

| Baud | DIV_INT | DIV_FRAC | Actual | Error |
|---|---|---|---|---|
| 115200 | 65 | 27 | 115197.7 | −0.002 % |
| 9600 | 781 | 64 | 9600.0 | 0.000 % |

`python3 examples/run_uart_tx.py --baud 115200` reproduces these and decodes the bytes.

## Notes for review (Khush)

1. **Line low for 2 cycles after start.** The pad is low until `set pins,1` reaches it. A real receiver may see this as a short break. The host should enable `OWN` only after the program has run its init, or the RTL could reset `PINVAL` of owned `uo_out` pins to 1. This is open question 5 for isa.md; default: document it, no RTL change.
2. **The stop bit is 10 ticks, not 8, when bytes are back to back.** That is still valid 8N1 and costs about 2 % throughput. Removing it needs autopull plus `side-set`, which is a v1 optimisation.
3. **Fractional divider jitter.** With `FRAC ≠ 0` each tick boundary can be 1 clk late, so bit edges jitter by ±1 clk (16.7 ns), which is 0.2 % of a 115200 bit. That is well inside UART tolerance. Gate-level sim must show the same edges as the ISS, cycle for cycle.

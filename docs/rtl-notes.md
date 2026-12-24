# RTL notes: how to explain each module

Written by Claude for Khush, 23 Dec 2026. For each block: what it does, the one decision worth defending, and a question a reviewer may ask. Read next to the source in `src/`.

## Map

```
ui_in[2:0] -> tock_sync -> tock_spi --(addr, data, strobe)--> register map in the top level
ui_in[7:3], uio_in -> tock_sync -> I[15:0] -> both engines, tock_capture
tock_engine x2: tock_imem -> decode -> datapath -> pc, X, Y, ISR, OSR, PINVAL, PINDIR
                + tock_config, tock_divider, tock_fifo x2, tock_measure, tock_fault, tock_pinmap x2
engine pins -> OWN merge -> one output register -> uio_out, uio_oe, uo_out
```

## Modules

| Module | What it does | Decision to defend |
|---|---|---|
| `tock_sync` | Two flops per input pin | Each pin is separate. Pins that change together can arrive one clock apart, so protocols must not sample a bus and its clock edge in the same tick |
| `tock_spi` | Turns SPI frames into one-clock register accesses | SCK is sampled as data, not used as a clock. There is one clock domain, so no clock-domain crossing inside the chip. The price is SCK <= clk/4 |
| `tock_fifo` | 4 words between host and engine | Full and empty use the level at the start of the clock. The rule is simple to state and to prove |
| `tock_imem` | 64 x 16 flip-flops, read in the same clock | One address port. A second one for host reads while running would cost a 64:1 x 16 multiplexer per engine |
| `tock_divider` | Makes the tick: one clock in DIV_INT + DIV_FRAC/256 | The fraction is an 8-bit accumulator, the same idea as in the RP2040 PIO. The average rate is exact, single ticks move by at most one clock |
| `tock_config` | All settings of one engine | Bad values are clamped when written, so no other block has to handle them |
| `tock_pinmap` | Puts `count` bits on the pins from `base` upwards | Rotation is a shift of a doubled word. Used twice: main write and side-set |
| `tock_measure` | Counts how long a pin keeps its level, then gives a class 0-3 | `width` starts at 0 and is compared before it is incremented, so the adder is not in the compare path |
| `tock_fault` | Breaks one chosen run of one chosen instruction | It never edits the program. It only gates four signals: execute, main data, pin write enable, run |
| `tock_capture` | Records pin changes with time stamps | It stops when a record is lost, so a stored time is never wrong |
| `tock_engine` | Fetch, decode, execute | One big `case` chooses the next values, one clocked block stores them. No state machine: the instruction itself is the state |
| `tt_um_khushsj30_tock` | Register map, flags, errors, pin merge | Outputs come from flops, so pins do not glitch and the latency is constant |

## Four ideas that explain the engine

1. **exec.** Nothing in the engine changes unless `exec` is 1: the divider ticks, no delay is left, and the fault slot does not hold it.
2. **done.** An instruction that has to wait gives `done = 0`. The PC stays, and the same instruction runs again in the next tick. That is the whole stall mechanism.
3. **first.** Side-set must act once, even if the instruction then waits. `first` marks that tick. MEASURE and the fault slot use it too.
4. **push_pending.** With autopush, IN shifts first and then needs FIFO space. If there is none, the shift must not happen twice. This bit says "only the push is left".

## Questions to expect

| Question | Answer |
|---|---|
| Why is the reset asynchronous? | The smallest flop in this cell library has a reset pin anyway. Using it costs no gate in the data path. Release is synchronised to `clk` in the top level, so all flops leave reset in the same clock |
| Why not pipeline the engine? | Then a jump would cost a tick, and "every instruction takes 1 + delay ticks" would no longer hold. Registering the fetch was tried and gave no gain, see `rtl-review.md` |
| What happens if both engines drive a pin? | Engine 1 wins, and STATUS bit 4 shows the conflict |
| How do you know the RTL matches the spec? | It is compared with a separate Python model in every clock. Five blocks also have formal proofs, which cover all inputs and not only the tested ones |

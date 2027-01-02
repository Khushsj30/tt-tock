# Formal proofs

Run: `cd formal && sby -f tock.sby` (cloud session: `~/.local/bin/formal sby -f tock.sby`). All six tasks pass by k-induction on 2 Jan 2027, so they hold for every program, configuration, pin activity and host access, in any clock.

| Task | Proves |
|---|---|
| `engine` | isa.md 1.6: only ticks change state; an instruction takes 1 + delay ticks; a stall holds the PC; side-set acts once; instructions that cannot stall never do |
| `fifo`, `fifo_capture` | No overflow or underflow, exact level, words come out in order. Two sizes: 4 x 16 (engines) and 16 x 32 (capture unit) |
| `fault` | The slot fires exactly when the chosen instruction begins for the (SKIP + 1)th time, once per arming. LATE holds for exactly ARG ticks, FLIP and MUTE last until the instruction completes, STOP acts in one tick. Otherwise there is no effect |
| `pins` | No bidirectional pin is driven from reset until an engine runs, and never one that nobody owns |
| `pinmap` | The pin mapper equals the sentence in isa.md 3.4, written as a loop |

Not proven: instruction results (lockstep covers them), the SPI host port, when the capture unit records, the divider's average rate.

The properties are in `tock_props.v`. The RTL instantiates them inside `ifdef FORMAL` and only connects signals. A halted engine keeps driving its pins (decision D19), so there is no "released while halted" property.

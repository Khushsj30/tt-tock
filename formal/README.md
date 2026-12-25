# Formal proofs

Run: `cd formal && sby -f tock.sby` (cloud session: `~/.local/bin/formal sby -f tock.sby`). All five tasks pass by k-induction on 23 Dec 2026, so they hold for every program, configuration, pin activity and host access, in any clock.

| Task | Proves |
|---|---|
| `engine` | isa.md 1.6: only ticks change state; an instruction takes 1 + delay ticks; a stall holds the PC; side-set acts once; instructions that cannot stall never do |
| `fifo` | No overflow or underflow, exact level, words come out in order (4 x 16 size) |
| `fault` | A disarmed, idle fault slot has no effect; it fires at most once per arming |
| `pins` | No bidirectional pin is driven from reset until an engine runs, and never one that nobody owns |
| `pinmap` | The pin mapper equals the sentence in isa.md 3.4, written as a loop |

Not proven: instruction results (lockstep covers them), the SPI host port, the capture unit, the divider's average rate.

The properties are in `tock_props.v`. The RTL instantiates them inside `ifdef FORMAL` and only connects signals. A halted engine keeps driving its pins (decision D19), so there is no "released while halted" property.

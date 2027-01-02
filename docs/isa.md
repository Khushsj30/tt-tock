# TOCK ISA v0

Status: **v0.2, last edited 2026-12-27** (v0 plus the clarifications in decisions D12-D15, D20 and D27, plus the fault slot D21). This file is the single source of truth: the assembler (`tools/tock_asm.py`), the ISS (`tools/tock_iss.py`) and the RTL are all written from it. If any of them disagrees with this file, that is a bug in that code or in this file, never "the RTL is right". Every change gets a line in `docs/decisions.md`.

Lineage: the programmer's model is derived from the RP2040 PIO (RP2040 datasheet ch. 3). The pattern WAIT is credited to `waitp` in [LOOM](https://github.com/rajesh963/loom-protocol-emulator). The Pulse Classifier (`MEASURE`, section 4) is an ordinary instruction. The fault slot (section 4b) is the headline feature (decision D21).

---

## 1. Programmer's model

### 1.1 Chip level

| Item | Value |
|---|---|
| Engines | 2 (`E0`, `E1`), identical, run concurrently |
| Instruction width | 16 bits |
| Instruction memory | 64 words per engine (6-bit PC), flip-flops, written only by the host while the engine is halted |
| Data width | 16 bits (X, Y, ISR, OSR, FIFO entries) |
| FIFOs per engine | TX (host → engine) 4×16, RX (engine → host) 4×16 |
| Shared flags | 8 bits `F[7:0]`, readable/writable by both engines and the host |
| Host link | SPI target, mode 0, on `ui_in[0]` SCK, `ui_in[1]` MOSI, `ui_in[2]` CSn, `uo_out[7]` MISO (section 6) |
| Clock | `clk` = 60 MHz target (decision 4), every timing number below is in `clk` cycles or engine ticks |

### 1.2 Pin spaces

Engines see a 16-entry **input space** `I[15:0]` and a 16-entry **output space** `O[15:0]`. These are fixed wirings, not configurable.

| Index | Input `I[n]` | Output `O[n]` |
|---|---|---|
| 0-7 | `uio_in[0..7]` (through a 2-flop synchronizer) | `uio_out[0..7]` with `uio_oe[0..7]` from PINDIR |
| 8 | `ui_in[3]` (sync) | `uo_out[0]` |
| 9 | `ui_in[4]` (sync) | `uo_out[1]` |
| 10 | `ui_in[5]` (sync) | `uo_out[2]` |
| 11 | `ui_in[6]` (sync) | `uo_out[3]` |
| 12 | `ui_in[7]` (sync) | `uo_out[4]` |
| 13-14 | reads 0 | `uo_out[5..6]` |
| 15 | reads 0 | not connected (writes are dropped) |

- `uo_out` pins (O8-O14) are always driven. PINDIR bits 8-15 are stored but have no effect.
- `uo_out[7]` is the host MISO and is never engine-controlled.
- TT's demo board UART bridge uses `ui_in[3]` RX and `uo_out[4]` TX (TT pinouts page, "UART to USB"). Those are `I8` and `O12`, so a UART program on those pins talks to the board's USB serial with no Pmod.
- **Input latency:** a pad change is visible in `I[]` 2 `clk` cycles later (synchronizer), or 3 on silicon if it comes close to the clock edge.
- **Input skew:** every pin has its own synchronizer. Two pads that change together can therefore be seen 1 clk apart, in either order, plus the skew outside the chip. For that time `I[]` shows an old level of one pin with a new level of the other. Instructions that look at one pin are not affected. `WAIT PAT`, `IN PINS` and `MOV x, PINS` over several pins are. A program must do one of these:
  1. wait on one pin (strobe, clock) and read the others when they have settled;
  2. wait for a pattern that no mix of old and new levels gives. USB J (D- high) to K (D+ high): a mix has both pins equal, so `WAIT PAT` K never matches early;
  3. look again one or more clks later before it acts.

  From 01 to 10, a `WAIT PAT` for 11 or 00 can match (`test/test_at_the_pins.py`). Simulation without skew never shows this.
- **Output latency:** a pin write executed in `clk` cycle *c* appears on the pad after the clock edge that ends cycle *c* + 1 (one output register stage after the engine register). Constant, never data-dependent.

### 1.3 Output ownership and merge

Each engine has a 16-bit `OWN` register (host-written). For each output pin *p*:

1. if `OWN1[p]`: pad value = `E1.PINVAL[p]`, enable = `E1.PINDIR[p]`
2. else if `OWN0[p]`: from `E0`
3. else value 0, enable 0 (pin released)

Engine 1 wins a conflict, the same rule as PIO's "highest-numbered state machine wins" (RP2040 datasheet §3.5.6). The host should never set both; `STATUS.OWN_CONFLICT` is a read-only indicator `|(OWN0 & OWN1)`.

**Open drain** (I2C, 1-Wire, DHT22) uses the PIO idiom with no extra hardware: `SET PINS, 0` once, then drive low with `SET PINDIRS, 1` and release with `SET PINDIRS, 0`. It works only on O0-O7 (`uio`), because `uo_out` has no enable. An external pull-up is required.

### 1.4 Engine state

| Register | Width | Reset | Notes |
|---|---|---|---|
| PC | 6 | 0 | |
| X, Y | 16 | 0 | scratch, loop counters |
| OSR, OSR_CNT | 16, 5 | 0, 16 | OSR_CNT = bits shifted out since last load; 16 = empty |
| ISR, ISR_CNT | 16, 5 | 0, 0 | ISR_CNT = bits shifted in since last clear |
| PINVAL, PINDIR | 16, 16 | 0, 0 | engine's view of output values and enables |
| DELAY_CNT | 4 | 0 | remaining delay ticks |
| MCOUNT | 16 | 0 | width of the last MEASURE, in ticks |
| MCLASS | 2 | 0 | class of the last MEASURE |
| Divider | 16.8 | INT=1, FRAC=0 | section 1.5 |
| RUN | 1 | 0 | set/cleared by host CTRL, cleared by HALT |

### 1.5 Ticks and the clock divider

An engine executes on **ticks**. A tick is a one-cycle enable produced by the engine's fractional divider: average period `DIV_INT + DIV_FRAC/256` clocks, `DIV_INT ≥ 1`. With `DIV_INT=1, DIV_FRAC=0` the engine ticks every clock. Implementation (normative, so the ISS and RTL agree cycle-for-cycle):

```
each clk cycle while RUN:
    if cnt == 0:
        tick = 1
        acc  = acc + DIV_FRAC            (9-bit sum)
        cnt  = DIV_INT - 1 + carry(acc)  (acc keeps low 8 bits)
    else:
        tick = 0
        cnt  = cnt - 1
```
`cnt` and `acc` reset to 0 when the engine is started (CTRL run 0→1), so the first tick is the first clock cycle after start.

`SYS RESYNC` (section 3.8) reloads `cnt` so the next tick is a full or half period away. Note what it cannot do: WAIT sees an edge only on a tick, so the edge is already 0-1 tick old when RESYNC runs. RESYNC half removes the average half-tick lateness, not the 1-tick spread. A receiver gets precision from more ticks per bit (`examples/uart_rx.tasm` uses 8 and needs no RESYNC).

### 1.6 Timing contract (the property the formal checks prove)

1. A non-stalling instruction occupies exactly `1 + delay` ticks.
2. A stalling instruction (WAIT, MEASURE, blocking PUSH/PULL, autopull/autopush stall) occupies `k + delay` ticks, where *k* ≥ 1 is the number of ticks until its condition is met. The delay starts only after the stall ends.
3. Side-set is applied in the instruction's **first** tick, even if it then stalls (same as PIO).
4. Only ticks advance state. Between ticks nothing in the engine changes (except the divider and the synchronizers).
5. A LATE fault (section 4b) adds ARG ticks to one execution. No other fault kind changes how long an instruction takes; STOP ends the run.

---

## 2. Instruction format

```
 15  13 12        9 8                      0
+------+-----------+------------------------+
|  op  | side/delay|        operand         |
+------+-----------+------------------------+
```

- **side/delay [12:9]**: with `SIDE_COUNT = s` (0, 1 or 2, host config), the top *s* bits are the side-set value and the low `4-s` bits are the delay. So the max delay is 15, 7 or 3 ticks. Side-set bit *i* writes `PINVAL[(SIDE_BASE + i) mod 16]`. Side-set is not optional per instruction: when `s > 0`, every instruction drives it. If side-set and the main operation write the same pin in the same tick, side-set wins.
- **Reserved bits** must be 0. The assembler never sets them. Hardware ignores them (no trap).
- **Reserved codes** (marked "rsvd") execute as a no-op that still applies its side-set and delay, and set the sticky `ERR.ILLEGAL` bit for that engine. The bit is set in the tick the instruction completes.

### 2.1 Encoding table

| op | Mnemonic | [8:6] | [5:4] | [3:0] | Notes |
|---|---|---|---|---|---|
| 000 | `JMP cond, addr` | cond | addr[5:4] | addr[3:0] | 6-bit absolute address |
| 001 | `WAIT pol, src, idx` | {pol, src[1:0]} | 00 | idx | |
| 010 | `IN src, cnt` | src | 00 | cnt (0 = 16) | |
| 011 | `OUT dst, cnt` | dst | 00 | cnt (0 = 16) | |
| 100 | `PUSH`/`PULL` | {dir, if, blk} | 00 | 0000 | dir 0 = PUSH, 1 = PULL |
| 101 | `MOV dst, op, src` | dst | op | {0, src} | src is [2:0] |
| 110 | `SET dst, data` | dst | 0, data[4] | data[3:0] | 5-bit immediate 0-31 |
| 111 | `SYS sub, ...` | sub | see 3.8 | see 3.8 | MEASURE, FLAG, RESYNC, HALT, NOP |

Field codes:

| Field | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| JMP cond | always | `!X` | `X--` | `!Y` | `Y--` | `X!=Y` | `PIN` | `MERR` |
| WAIT src | `GPIO` (abs) | `PIN` (rel IN_BASE) | `FLAG` | `PAT` | - | - | - | - |
| IN src | `PINS` | `X` | `Y` | `NULL` | rsvd | rsvd | rsvd | rsvd |
| OUT dst | `PINS` | `X` | `Y` | `NULL` | `PINDIRS` | `PC` | `ISR` | rsvd |
| MOV dst | `PINS` | `X` | `Y` | `PINDIRS` | `PC` | `ISR` | `OSR` | rsvd |
| MOV src | `PINS` | `X` | `Y` | `NULL` | `STATUS` | `ISR` | `OSR` | `MCOUNT` |
| MOV op | none | invert (`!`) | bit-reverse (`::`) | rsvd | | | | |
| SET dst | `PINS` | `X` | `Y` | rsvd | `PINDIRS` | rsvd | rsvd | rsvd |
| SYS sub | `MEASURE` | `FLAG` | `RESYNC` | `HALT` | `NOP` | rsvd | rsvd | rsvd |

---

## 3. Instruction semantics

Notation: `IPINS = rotr(I, IN_BASE)` (bit 0 = `I[IN_BASE]`). `osr_empty = OSR_CNT ≥ PULL_THRESH`. `isr_full = ISR_CNT ≥ PUSH_THRESH`. Thresholds encode 0 as 16.

### 3.1 JMP cond, addr
Evaluate cond. If true, `PC ← addr`, else `PC ← next`. Then delay.
- `X--` / `Y--`: true if the register ≠ 0 **before** the decrement. The register is always decremented (0 wraps to 0xFFFF). Same as PIO.
- `PIN`: `I[JMP_PIN]`.
- `MERR`: last MEASURE class was 0 (glitch) or 3 (timeout). MCLASS resets to 0, so MERR is true until the first MEASURE completes.

`next` is `PC+1`, except when `PC == WRAP_TOP`, then it is `WRAP_BOTTOM` (free loop, no tick cost). This wrap rule applies to every instruction that does not write PC.

### 3.2 WAIT pol, src, idx
Stall until the condition equals `pol`, checked every tick, including the first.
- `GPIO`: `I[idx]`.
- `PIN`: `I[(IN_BASE + idx) mod 16]`.
- `FLAG`: `F[idx[2:0]]`. When a `WAIT 1 FLAG` completes, it **clears** that flag (handshake semantics, like PIO's IRQ wait).
- `PAT`: `(IPINS[7:0] & PAT_MASK) == PAT_MATCH`. `pol=1` waits for a match, `pol=0` waits for a mismatch. Cost: 16 config flops. Credited to LOOM `waitp`.

### 3.3 IN src, cnt
Shift `cnt` bits of src into ISR. `IN_DIR=0` (left): `ISR ← (ISR << cnt) | src[cnt-1:0]`. `IN_DIR=1` (right): `ISR ← (ISR >> cnt) | (src[cnt-1:0] << (16-cnt))`. `ISR_CNT ← min(16, ISR_CNT + cnt)`.
Then **autopush** (if `AUTOPUSH` and `isr_full`): push ISR to the RX FIFO and clear `ISR`, `ISR_CNT`. If the RX FIFO is full, the instruction stalls in a push-pending state (the shift has already happened). It retries every tick and completes when the push succeeds.

### 3.4 OUT dst, cnt
First **autopull** (if `AUTOPULL` and `osr_empty`): if the TX FIFO is empty, stall. Otherwise `OSR ← pop`, `OSR_CNT ← 0`, and continue in the same tick.
Then take `data` = `cnt` bits from OSR. `OUT_DIR=1` (right): `data = OSR[cnt-1:0]`, `OSR >>= cnt`. `OUT_DIR=0` (left): `data = OSR[15:16-cnt]`, `OSR <<= cnt`. `OSR_CNT ← min(16, OSR_CNT + cnt)`. Destinations:
- `PINS`: `PINVAL[(OUT_BASE+i) mod 16] ← data[i]` for `i < OUT_COUNT`, with data zero-extended above `cnt`.
- `PINDIRS`: the same mapping into PINDIR.
- `X`, `Y`: zero-extended.
- `NULL`: discard.
- `PC`: `PC ← data[5:0]` (computed jump; no wrap).
- `ISR`: `ISR ← data`, `ISR_CNT ← cnt`.

### 3.5 PUSH / PULL
- `PUSH [iffull] [block|noblock]`: if `iffull` and not `isr_full`, do nothing. Otherwise, if the RX FIFO has space: push ISR, clear ISR and ISR_CNT. If it is full: `block` stalls; `noblock` drops the data, clears ISR and ISR_CNT, and sets sticky `ERR.RX_OVF`.
- `PULL [ifempty] [block|noblock]`: if `ifempty` and not `osr_empty`, do nothing. Otherwise, if the TX FIFO is non-empty: `OSR ← pop`, `OSR_CNT ← 0`. If it is empty: `block` stalls; `noblock` copies `OSR ← X` (PIO behaviour, lets a program fall back to a default value).

### 3.6 MOV dst, op, src
`v = op(src)`, where invert is bitwise NOT and bit-reverse swaps bit *i* with bit 15−*i*.
- `src PINS` = `IPINS`.
- `STATUS` = `{10'b0, RX_LEVEL[2:0], TX_LEVEL[2:0]}`.
- `MCOUNT` = the last measured width.
- `dst PINS` uses the OUT mapping (`OUT_BASE`, `OUT_COUNT`).
- `PINDIRS` likewise.
- `PC` uses `v[5:0]`.
- `ISR` clears ISR_CNT.
- `OSR` clears OSR_CNT (so the OSR counts as full).

### 3.7 SET dst, data
5-bit immediate.
- `PINS`: `PINVAL[(SET_BASE+i) mod 16] ← data[i]` for `i < SET_COUNT` (SET_COUNT ≤ 5).
- `PINDIRS`: likewise.
- `X`, `Y`: zero-extended.

### 3.8 SYS sub, ...

| sub | Syntax | [5] | [4:3] | [2:0] | Meaning |
|---|---|---|---|---|---|
| 0 | `MEASURE pin [, emit] [, inv]` | inv | emit | pin (rel IN_BASE) | Pulse Classifier, section 4 |
| 1 | `FLAG set\|clr, k` | 0 = set, 1 = clear | 00 | k | Write shared flag `F[k]` |
| 2 | `RESYNC full\|half` | 0 = full, 1 = half | 00 | 000 | Next tick in `DIV_INT` clocks (full) or `max(1, DIV_INT>>1)` clocks (half). `acc ← 0` |
| 3 | `HALT` | 0 | 00 | 000 | `RUN ← 0`, PC stays on this instruction. `STATUS.HALTED` set |
| 4 | `NOP` | 0 | 00 | 000 | No operation (side-set and delay still apply) |
| 5-7 | rsvd | | | | ILLEGAL |

If both engines write the same flag in the same clock, set wins over clear. A host write in the same clock wins over both.

---

## 4. Pulse Classifier: `MEASURE`

**Purpose.** One instruction measures how long a pin stays at its current level and classifies the width into 4 classes using 3 host-set thresholds. The class can be shifted straight into the ISR. Pulse-width and pulse-distance codes (sensor one-wire buses, IR remotes, RC PWM, LED-chain read-back, Manchester half-bits) then cost 1 instruction per symbol, and the timing tolerance lives in registers, not in hand-counted loops.

**Config (per engine, host-written):** `T_LO`, `T_MID`, `T_HI`, each 16-bit, in ticks. The software contract is `T_LO ≤ T_MID ≤ T_HI`. The hardware does not check it, and the class rule below is still well-defined if it is violated.

**Semantics.** Let the instruction begin at tick *t0*. Let `L = I[(IN_BASE + pin) mod 16]` sampled at *t0*.

```
at each tick t >= t0:
    W = t - t0
    if I[pin](t) != L  or  W >= T_HI:
        complete with width W
    else:
        stall
```

Note that `W ≥ 1` whenever an edge ended the measurement, because at *t0* the level equals L by definition. The exception is `T_HI = 0`, which completes at *t0* with `W = 0`, class 3.

On completion:

| Class | Condition | Meaning |
|---|---|---|
| 0 | `W < T_LO` | glitch / too short |
| 1 | `T_LO ≤ W < T_MID` | short |
| 2 | `T_MID ≤ W < T_HI` | long |
| 3 | `W ≥ T_HI` | timeout (no edge seen in time; the level may still be L) |

Class 3 is checked first, then 0, 1, 2. The order matters only when the thresholds break the contract `T_LO ≤ T_MID ≤ T_HI`.

- `MCOUNT ← W` (saturates at 0xFFFF; only reachable if `T_HI = 0xFFFF`).
- `MCLASS ← class`.
- `MERR ← (class == 0 || class == 3)`.
- Emit (`[4:3]`):
  - `00`: nothing.
  - `01`: shift 1 bit into ISR: `b = (class == 2)`, or `(class == 1)` when `inv=1`.
  - `10`: shift 2 bits, `class[1:0]`.
  - `11`: rsvd (treated as `00`, sets ILLEGAL).
- The shift uses the IN rules (direction, `ISR_CNT`, autopush, push-pending stall) from 3.3.
- The delay applies after completion.

**Alignment (read this before choosing thresholds).** W counts from MEASURE's own first tick. In the usual idiom `wait 1 pin n` then `measure n`, the WAIT completes on the first tick that sees the high level, and MEASURE starts on the next tick. So for an edge-ended pulse **W = (pulse width in ticks) − 1**. Set thresholds on that basis: the wanted width in ticks, minus 1. This is checked in `tools/tests/test_tools.py::test_measure_classes`.

**Resolution and range.** Resolution is one tick. Range is up to 65535 ticks. At 60 MHz with `DIV_INT=60` (1 µs ticks), the range is 65.5 ms at 1 µs resolution.

**Area [estimate, confirm in budget.md]:** per engine, a 16-bit width counter, 3×16 threshold registers, a 2-bit class and 3 16-bit comparators, about 70 flops.

**Example: pulse-width-coded receiver skeleton** (generic; not the post-freeze demo program):
```
; config: IN_BASE = data pin, T_LO/T_MID/T_HI set by host, AUTOPUSH on, PUSH_THRESH = 8
.program pwc_rx
    wait 0 pin 0              ; line idles high: wait for the low gap
.wrap_target
    wait 1 pin 0              ; rising edge = start of a data pulse
    measure 0, bit            ; time the high pulse; long = 1, short = 0; ISR gets the bit
    jmp merr, error           ; glitch or timeout -> resync
.wrap
error:
    flag set, 0               ; tell the host
    jmp 0
```

---

## 4b. Fault slot

Break one chosen execution of one chosen instruction, in one known way, without editing the program. One slot per engine.

### Registers (engine offsets)

| r | Name | Bits |
|---|---|---|
| 0x16 | `FAULT_AT` (R/W) | `[5:0]` PC, `[15:8]` SKIP |
| 0x17 | `FAULT_CTL` (R/W) | `[1:0]` KIND, `[7]` ARM, `[15:8]` ARG |
| 0x18 | `FAULT_STAT` (R) | `[0]` armed, `[1]` fired |

Unused bits read 0. SKIP and ARG count down in place, so they read back their remaining value. `FAULT_CTL[7]` reads as armed. Any write to `FAULT_CTL` sets armed to bit 7, clears fired and ends a fault in progress. Write `FAULT_AT` first, then `FAULT_CTL`, while the engine is stopped or waits at another instruction. `rst_n` and an engine restart clear the whole slot, so the order is restart, arm, run.

### Behaviour

An **opportunity** is a tick in which the engine would begin an instruction (its first tick: not in delay, not already stalling, not held by LATE) with `PC == FAULT_AT.PC` while armed.

- SKIP != 0: SKIP decrements and the instruction runs normally.
- SKIP = 0: the fault **fires**. armed <- 0, fired <- 1, and KIND applies to this one execution.

| KIND | Name | Effect |
|---|---|---|
| 0 | LATE | The engine does nothing for ARG ticks, counting this one. Then the instruction begins normally. ARG = 0 has no effect except setting fired |
| 1 | FLIP | The instruction's main write to PINS or PINDIRS (OUT, MOV, SET) uses inverted data, over the same mapped pins only. Side-set is untouched. No effect on other instructions |
| 2 | MUTE | The instruction makes no change to PINVAL or PINDIR, main write and side-set included. Everything else happens: shifts, counters, FIFOs, jumps, delay |
| 3 | STOP | RUN <- 0 before the instruction does anything. PC stays, HALTED is not set, pins keep their state (corner case 10). Setting RUN again runs the instruction normally |

Corner cases:

1. FLIP and MUTE last until the instruction **completes**. An `OUT PINS` that stalls on autopull and writes 100 ticks later is still faulted.
2. An instruction that is already stalling is never hit: its opportunity was its first tick.
3. Clearing RUN during a LATE hold freezes the hold. Setting RUN continues it.
4. Same-clock host writes win (section 6.3 rule 1).
5. Disarmed and not in progress, the chip behaves exactly as if the slot did not exist.
6. `FAULT_CTL` reads back KIND, ARM (= armed) and the remaining ARG. Writing it with ARM=1 while an instruction is already stalling does not hit that instruction.
7. LATE with ARG = n holds for n ticks: nothing changes except ARG counting down and hold. The hold bit is set by the first held tick and clears in the tick that brings ARG to 0, so at the start of a clock it means another held tick is still to come (for n = 1 it is never seen). Then the instruction has its own first tick, which is not a new opportunity. ARG = 0 starts the instruction in the same tick. After a LATE, ARG reads 0; FLIP, MUTE and STOP leave ARG alone.
8. STOP clears RUN in the clock of the opportunity. A CTRL run=1 write in that same clock starts the engine again (as for HALT).
   CTRL always writes both RUN bits. So a host that reads STATUS, then writes CTRL to start or stop the **other** engine,
   undoes a STOP that fired in between. While a STOP fault is armed, start both engines in one write and leave CTRL alone.
9. FLIP and MUTE set the internal `active` bit only if the instruction stalls in its first tick. If it completes there, the bit stays 0.
10. **STOP freezes, it does not release.** A pin that the engine drives stays driven, so a program stopped while it holds I2C
    SCL or SDA low blocks the bus until the host acts. That is the fault: a device that hangs. To let go, write CTRL with
    restart = 1 and run = 0 for this engine: PINVAL and PINDIR become 0, which releases `uio` pins and sets the engine's
    `uo` pins to 0. Clearing RUN alone releases nothing, for STOP and for HALT (D19).

State per engine: 6 PC + 8 SKIP + 2 KIND + 8 ARG + armed, fired, hold (LATE in progress), active (FLIP/MUTE waiting to complete) = 28 flops [estimate].

---

## 4c. Capture unit

Records how the other chip reacts, and marks when a fault fired. One per chip. 16 records (a parameter).

### Record (32 bits)

| Bits | Field | Meaning |
|---|---|---|
| 31:16 | `DT` | clks since the previous record; 0 in the first record of a capture |
| 15 | `F1` | E1's fault fires in this clk |
| 14 | `F0` | E0's fault fires in this clk |
| 13 | 0 | |
| 12:0 | `I` | the synchronized input space `I[12:0]` the engines see in this clk |

### Behaviour, per clk while `en = 1`

```
go    = started or start_at_fault = 0 or F0 or F1
first = not started
rec   = go and (first or ((I xor prev) and MASK) != 0 or F0 or F1 or dt = 0xFFFF)
if rec and FIFO full:     ERR[6] set, en <- 0, nothing stored (dt and started unchanged)
if rec and FIFO not full: push {first ? 0 : dt, F1, F0, 0, I};  dt <- 1;  started <- 1
if go and not rec:        dt <- dt + 1
prev <- I
```

**What the time of a fault mark means.** F0 and F1 mark the clk in which the fault fires inside the engine: the first tick of
the chosen instruction. It is not the time at the pads. If the faulted instruction writes its pin in that tick, the pad changes
2 clks after the mark (1.2), and if that pad is wired straight back to an input, the change is recorded 4 clks after the
mark, or 5 on silicon. So to get the reaction time of the other chip, counted from the pad, subtract 4 from the sum of the
DTs since the mark. After LATE, subtract the ARG ticks as well. Measured by wiring an output back to its input (`test/test_at_the_pins.py`).

So the first record holds the starting levels, and capture stops at the first lost record, which means a stored DT is never wrong.

### Registers

| Addr | Name | Access | Content |
|---|---|---|---|
| 0x08 | `CAP_CTRL` | R/W | write `[0]` en, `[1]` start at the first fault, `[2]` = 1 empties the FIFO. Read `{3'b0, level[4:0], 6'b0, start_at_fault, en}` |
| 0x09 | `CAP_MASK` | R/W | `[12:0]` watched bits of `I` |
| 0x0A | `CAP_DT` | R | DT of the oldest record, 0 when empty |
| 0x0B | `CAP_PINS` | R | flags and `I` of the oldest record, 0 when empty; the read removes it |

Every write of `CAP_CTRL` with `[0]` = 1 also clears `started`. A write takes effect in the next clk and the host wins over a stop. Records stay unless `[2]` = 1. Read a record as a two-word burst from 0x0A: reading only 0x0A also removes it, because the burst prefetch reads 0x0B. **Check the level in `CAP_CTRL` first and burst only if it is not 0.** The two words are fetched 16 SCK apart, so on an empty FIFO a record that arrives in between is removed with its `DT` read as 0. Full and empty use the level at the start of the clk. `STATUS[7:5]` = `level[4:2]`. Reset: en 0, start_at_fault 0, MASK 0, empty. An engine restart does not touch the capture unit.

---

## 5. Configuration registers (per engine)

| Register | Bits | Reset | Used by |
|---|---|---|---|
| `DIV_INT` | 16 | 1 | divider (0 is treated as 1 and sets `ERR.BAD_DIV`) |
| `DIV_FRAC` | 8 | 0 | divider |
| `OUT_BASE`, `OUT_COUNT` | 4, 5 (0-16; above 16 acts as 16) | 0, 0 | OUT/MOV PINS |
| `SET_BASE`, `SET_COUNT` | 4, 3 (0-5; 6-7 act as 5) | 0, 0 | SET PINS |
| `SIDE_BASE`, `SIDE_COUNT` | 4, 2 (0-2; 3 acts as 2) | 0, 0 | side-set |
| `IN_BASE` | 4 | 0 | IN PINS, WAIT PIN, MOV PINS, MEASURE |
| `JMP_PIN` | 4 | 0 | JMP PIN |
| `SHIFTCTRL` | `[0]` IN_DIR, `[1]` OUT_DIR, `[2]` AUTOPUSH, `[3]` AUTOPULL, `[7:4]` PUSH_THRESH, `[11:8]` PULL_THRESH | 0 | IN/OUT |
| `WRAP` | `[5:0]` WRAP_BOTTOM, `[11:6]` WRAP_TOP | bottom 0, top 63 | PC sequencing |
| `OWN` | 16 | 0 | output merge |
| `T_LO`, `T_MID`, `T_HI` | 16 each | 0 | MEASURE |
| `PAT_MASK`, `PAT_MATCH` | 8 each (one 16-bit reg) | 0 | WAIT PAT |
| `FAULT_AT`, `FAULT_CTL` | 16 each (section 4b) | 0 | fault slot |

---

## 6. Host interface (SPI target)

- Mode 0 (CPOL=0, CPHA=0), MSB first, CSn active low.
- SCK, MOSI and CSn are synchronised into `clk` and edge-detected, so `f_SCK ≤ clk / 4` for writes and `≤ clk / 8` for reads in simulation (section 6.4).
- A **frame** is CSn low, then one or more 32-bit words, then CSn high:

```
bit 31     : 1 = write, 0 = read
bits 30-24 : 0
bits 23-16 : address A
bits 15-0  : write data (write) / don't care (read)
```

- **Read.** After the 16th SCK rising edge (address complete), the target latches `reg[A]` and drives its bit 15 on MISO after the 16th falling edge, then bits 14..0 on the following falling edges. The host samples on rising edges 17-32.
- **Burst.** If CSn stays low after 32 bits, the next 16 bits are data for address `A+1` (same direction), and so on. This loads a 64-word program in one frame. The header is sent once.
- A frame cut short (CSn high mid-word) discards the partial word. A read acts when its address is complete (16 bits), so a
  cut read of a FIFO or of `CAP_PINS` still removes the word.
- A burst past 0xFF continues at 0x00, which is `CTRL`: end a program load at 0xFF.

### 6.1 Address map (8-bit)

| Address | Name | Access | Content |
|---|---|---|---|
| 0x00 | `CTRL` | W | `[0]` run E0, `[1]` run E1, `[2]` restart E0, `[3]` restart E1. Restart = PC←0, clear regs, FIFOs, ISR/OSR, divider, MEASURE, fault slot, HALTED; config, IMEM and RUN unchanged. Reads 0 |
| 0x01 | `STATUS` | R | `[0]` E0 running, `[1]` E1 running, `[2]` E0 halted by HALT, `[3]` E1 halted, `[4]` OWN conflict, `[7:5]` capture level (MSBs) |
| 0x02 | `ERR` | R/W1C | `[0]` E0 ILLEGAL, `[1]` E1 ILLEGAL, `[2]` E0 RX_OVF, `[3]` E1 RX_OVF, `[4]` BAD_DIV, `[5]` IMEM write while running, `[6]` capture overflow |
| 0x03 | `FLAGS` | R/W | `F[7:0]` |
| 0x04 | `ID` | R | `0x70C0` (TOCK v0) |
| 0x08-0x0B | capture unit | | `CAP_CTRL`, `CAP_MASK`, `CAP_DT`, `CAP_PINS` (section 4c) |
| 0x20 + r | E0 register *r* | | see the table below |
| 0x40 + r | E1 register *r* | | |
| 0x80-0xBF | E0 IMEM | W (R for debug) | while E0 runs a write is ignored (`ERR[5]`) and a read returns 0 |
| 0xC0-0xFF | E1 IMEM | | |

Engine register offsets *r*:

| r | Register | r | Register |
|---|---|---|---|
| 0x00 | TX FIFO push (W) / RX FIFO pop (R) | 0x0B | SHIFTCTRL |
| 0x01 | FIFO status `[2:0]` TX level, `[5:3]` RX level | 0x0C | WRAP |
| 0x02 | DIV_INT | 0x0D | OWN |
| 0x03 | DIV_FRAC | 0x0E | T_LO |
| 0x04 | OUT_BASE | 0x0F | T_MID |
| 0x05 | OUT_COUNT | 0x10 | T_HI |
| 0x06 | SET_BASE | 0x11 | PAT (`[7:0]` MASK, `[15:8]` MATCH) |
| 0x07 | SET_COUNT | 0x12 | PC (R) |
| 0x08 | `[3:0]` SIDE_BASE, `[5:4]` SIDE_COUNT | 0x13 | X (R) |
| 0x09 | IN_BASE | 0x14 | Y (R) |
| 0x0A | JMP_PIN | 0x15 | `[15:0]` MCOUNT (R) |

Offsets 0x16-0x18 are the fault slot: `FAULT_AT`, `FAULT_CTL`, `FAULT_STAT` (section 4b).

Config writes take effect at once. The host should write config only while the engine is halted; doing so while running is legal but its timing is not specified.

### 6.2 FIFO and status details

- A TX FIFO push while it is full is dropped, with no error bit: the host checks the level first. A pop of an empty RX FIFO returns 0.
- `STATUS` halted bits clear on restart and on any CTRL write with that engine's run bit set.
- A read frame fetches the next address after every 16 bits (burst). So a read that ends at 0x1F or 0x3F also pops an RX FIFO, and one that ends at 0x0A also removes a capture record: never end a read there. `board/tock_board.py` refuses such reads.

- Every config register (offsets 0x02-0x11, and the fault slot 0x16-0x18 as in 4b) reads back its stored value, unused bits 0, after clamping: DIV_INT 0 stores 1, OUT_COUNT above 16 stores 16, SET_COUNT 6-7 stores 5, SIDE_COUNT 3 stores 2.
- CTRL and every unmapped address read 0. (0x1F and 0x3F return 0 but, in a read frame, the burst's next fetch pops an RX FIFO, as above.)
- Clearing RUN mid-instruction freezes the engine. Setting it again without restart resumes that instruction (remaining delay, pending push, stall and MEASURE width kept); only the divider restarts.

### 6.3 Same-clock rules

When a host access and an engine act in the same clock:

1. The engine sees the state from the start of the clock. The host's write lands after the engine's update, so the host wins (this includes RUN against HALT). So a CTRL write of run=1 in the clock of a HALT leaves RUN 1 and HALTED 0, and counts as a 0 to 1 start: the divider restarts. A write of run=0 in that clock leaves HALTED 1.
2. A host read returns the state from the start of the clock.
3. FIFO full/empty decisions, on both sides, use the level at the start of the clock. A host push into a full FIFO is dropped even if the engine pops in that clock.
4. `ERR` is the one exception to rule 1: an error raised in the clock of a W1C write stays set.
5. An IMEM write is ignored if the engine was running at the start of the clock.

### 6.4 Host access timing

Let `p` be the first clock in which the pad shows the SCK rising edge that completes an access (bit 16 of the header for a read, bit 16 of a data word for a write or a burst read). The access happens in clock `p + 3`: 2 clocks of synchronizer, then the edge detector's registered strobe. "Happens in clock c" means a read samples the state at the start of c and a write is visible to the engines in c + 1. The lockstep test depends on this number (`test/host_port.py`, `HOST_LATENCY`).

MISO changes 3 clocks after the pad's SCK falling edge. The host samples on the next rising edge, so an SCK half period must be longer than 3 clocks for reads: 4 clocks, `clk / 8` = 7.5 MHz at 60 MHz. Writes have no return path and run at `clk / 4`.

`clk / 8` assumes SCK is in step with `clk`. On silicon the RP2350's SCK is unrelated, so the synchronizer can add one clock, and the pads and TT mux add about 10 ns round trip (rules p.8). On the board use at most `clk / 12` for reads (5 MHz at 60 MHz) [estimate, no margin measured].

### 6.5 Reset

`rst_n` low: both engines stopped, all config at reset values, FIFOs empty, flags 0, all `uio_oe = 0`, `uo_out[6:0] = 0`. **IMEM has no reset**: every CMOS5L flop has a reset pin anyway, so this saves about 2,048 reset loads, not cell area. Unloaded words are random on silicon, so the host loader fills every unused word with `HALT` (0xE0C0), and after loading a new program into a stopped engine it uses restart (otherwise the engine resumes the old instruction's remaining delay, pending push or MEASURE width on the new code). The ISS models unloaded IMEM as 0x0000 (`JMP always, 0`), and tests never rely on it.

**The host port during reset.** Keep CSn high and SCK low from before `rst_n` rises until at least 4 clks after. Reset forgets the
frame in progress. If CSn is still low when it ends, the next 16 bits are taken for a header, so the rest of an old frame can
become a write to any register. `test/test_at_the_pins.py` starts a reset in every clock of a frame, and shows the wrong
write if the rule is broken.

---

## 7. Assembly language

```
; comment                      (also //)
.program name                  start a program (one per file in v0)
.side_set n                    SIDE_COUNT = n (0-2)
.define NAME value             constant
.wrap_target / .wrap           set WRAP_BOTTOM / WRAP_TOP
.origin n                      load address (default 0)
label:
    mnemonic operands [side v] [delay]
```

`side` comes before the delay, and the delay's square brackets are typed: `nop side 1 [3]` takes 4 ticks. `side v` is
required on every instruction when `.side_set` is not 0. A complete example is in
[`your-own-program.md`](your-own-program.md).

Numbers: decimal, `0x..`, `0b..`. Operands are case-insensitive.

| Instruction | Syntax |
|---|---|
| JMP | `jmp [cond,] target` (cond: `!x x-- !y y-- x!=y pin merr`) |
| WAIT | `wait 0\|1 gpio n` · `wait 0\|1 pin n` · `wait 0\|1 flag k` · `wait 0\|1 pat` |
| IN | `in pins\|x\|y\|null, cnt` |
| OUT | `out pins\|x\|y\|null\|pindirs\|pc\|isr, cnt` |
| PUSH/PULL | `push [iffull] [block\|noblock]` · `pull [ifempty] [block\|noblock]` (default block) |
| MOV | `mov dst, [!\|::]src` |
| SET | `set pins\|x\|y\|pindirs, value` |
| SYS | `measure pin[, bit\|bitinv\|class]` · `flag set\|clr, k` · `resync full\|half` · `halt` · `nop` |

Output: the assembler writes a JSON image `{name, words[], wrap_bottom, wrap_top, side_count, origin}`. Host scripts merge it with pin config.

---

## 8. Reference card (1 page)

```
TOCK v0 · 16-bit · 2 engines · 64 words each · tick = clk / (INT + FRAC/256)
+------+---------+-----------------------------------------------------------+
| op   | [12:9]  | [8:0]                                                     |
| 000  | sd/dly  | JMP   cond3 addr6     always !x x-- !y y-- x!=y pin merr  |
| 001  | sd/dly  | WAIT  pol src2 00 idx4   src: gpio pin flag pat           |
| 010  | sd/dly  | IN    src3 00 cnt4       src: pins x y null               |
| 011  | sd/dly  | OUT   dst3 00 cnt4       dst: pins x y null pindirs pc isr|
| 100  | sd/dly  | PUSH/PULL dir if blk 000000                               |
| 101  | sd/dly  | MOV   dst3 op2 0 src3    dst: pins x y pindirs pc isr osr |
|      |         |                          src: pins x y null status isr    |
|      |         |                               osr mcount ; op: ! ::       |
| 110  | sd/dly  | SET   dst3 0 imm5        dst: pins x y - pindirs          |
| 111  | sd/dly  | SYS   sub3 ...           measure flag resync halt nop     |
+------+---------+-----------------------------------------------------------+
side/delay: top SIDE_COUNT bits = side-set, rest = delay (0-15)
cnt 0 = 16 · X--/Y-- test before decrement · side-set wins over main write
MEASURE pin,[bit|bitinv|class]: W = ticks at level; class 0 <T_LO, 1 <T_MID,
  2 <T_HI, 3 timeout (stops at T_HI). MERR = class 0|3. MCOUNT = W.
Timing: (1 + delay) ticks, stalls add ticks before delay; side-set in tick 1.
Pins: I0-7 uio_in, I8-12 ui_in[3:7]; O0-7 uio (dir), O8-14 uo_out[0:6].
Host SPI mode 0: ui_in[0] SCK, [1] MOSI, [2] CSn; uo_out[7] MISO.
Frame: W/R | 0000000 | addr8 | data16, burst auto-increments.
```

---

## 9. Former open questions (all closed, decisions D25)

1. FIFO depth: **4**. One 4 x 16 FIFO is 5,579 um2 and area is not short, so there is no reason to shrink.
2. MEASURE glitch filter: **none**. The program decides through `MERR`.
3. IMEM read port: **combinational fetch**, not registered.
4. Capture unit register map: section 4c.
5. Output pins read 0 from reset until a program drives them: **documented only**, no reset-level register (section 9.1).

### 9.1 Pin levels at reset and on reload

- A stopped engine holds its pin levels.
- **A restart clears an armed fault.** To use the fault slot: restart, write `FAULT_AT` and `FAULT_CTL`, then run without the
  restart bit. If the line must stay high in between, start the program first, let it wait in `pull block`, arm, and then
  push the data.
- **Reload without a glitch to speak of:** CTRL run=0, write IMEM, then restart and run in **one** CTRL write (0x0005 for
  E0). An idle-high output is then low for 1 clk (17 ns at 60 MHz), measured on the RTL with `uart_tx.tasm` at
  DIV_INT 1, 65 and 520. Restart and run in two writes leaves it low for the whole host access between them.
- The long low period is only from chip reset until the first program drives the pin, and no register set by the host
  could remove it. Either hold the target chip in reset until TOCK drives idle, or put the line on a `uio` pin with a
  pull-up: `uio` pins are not driven until a program sets their direction.

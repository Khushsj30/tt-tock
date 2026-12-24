#!/usr/bin/env python3
"""TOCK v0 instruction-set simulator (ISS). Single file, standard library only.

Cycle-accurate at the chip pins: it models the 2-flop input synchronizer,
the per-engine fractional divider, every instruction from docs/isa.md and the
one-register output stage. The cocotb lockstep test compares the RTL against
this model every clock.

Rule: written from docs/isa.md only, never from the RTL. If they disagree,
isa.md decides which one is wrong.

The host interface is modelled at register level (write/read by address).
The SPI bit protocol is not modelled here; the cocotb SPI driver covers it.

Quick use:
    from tock_asm import assemble
    from tock_iss import Chip
    chip = Chip()
    chip.load(0, assemble(open("examples/uart_tx.tasm").read()))
    chip.write(0x20 + 0x02, 65)          # E0 DIV_INT
    ...
    chip.write(0x00, 0b01)                # run E0
    for _ in range(1000): chip.step()
"""

MASK16 = 0xFFFF

# ---- register map (isa.md 6.1) -------------------------------------------
A_CTRL, A_STATUS, A_ERR, A_FLAGS, A_ID = 0x00, 0x01, 0x02, 0x03, 0x04
ENG_BASE = (0x20, 0x40)
IMEM_BASE = (0x80, 0xC0)
CHIP_ID = 0x70C0
A_CAP_CTRL, A_CAP_MASK, A_CAP_DT, A_CAP_PINS = 0x08, 0x09, 0x0A, 0x0B      # capture unit, isa.md 4c
CAP_DEPTH = 16
ERR_CAP_OVF = 1 << 6

R_FIFO, R_FSTAT, R_DIV_INT, R_DIV_FRAC = 0x00, 0x01, 0x02, 0x03
R_OUT_BASE, R_OUT_COUNT, R_SET_BASE, R_SET_COUNT = 0x04, 0x05, 0x06, 0x07
R_SIDE, R_IN_BASE, R_JMP_PIN, R_SHIFTCTRL, R_WRAP, R_OWN = 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D
R_T_LO, R_T_MID, R_T_HI, R_PAT = 0x0E, 0x0F, 0x10, 0x11
R_PC, R_X, R_Y, R_MCOUNT = 0x12, 0x13, 0x14, 0x15
R_FAULT_AT, R_FAULT_CTL, R_FAULT_STAT = 0x16, 0x17, 0x18     # fault slot, isa.md 4b
F_LATE, F_FLIP, F_MUTE, F_STOP = 0, 1, 2, 3

ERR_ILLEGAL = (1 << 0, 1 << 1)
ERR_RX_OVF = (1 << 2, 1 << 3)
ERR_BAD_DIV = 1 << 4
ERR_IMEM_RUN = 1 << 5

FIFO_DEPTH = 4
IMEM_DEPTH = 64


def rotr16(v, n):
    n &= 15
    return ((v >> n) | (v << (16 - n))) & MASK16 if n else v & MASK16


def bitrev16(v):
    return int(f"{v & MASK16:016b}"[::-1], 2)


class Engine:
    def __init__(self, idx, chip):
        self.idx = idx
        self.chip = chip
        self.imem = [0] * IMEM_DEPTH   # unloaded IMEM modelled as 0x0000 (isa.md 6.2)
        self.on_exec = None            # optional coverage hook: f(engine, word, first_tick, done, next_pc)
        self.reset_config()
        self.restart()
        self.run = False

    # -- configuration -------------------------------------------------------
    def reset_config(self):
        self.div_int, self.div_frac = 1, 0
        self.out_base = self.out_count = 0
        self.set_base = self.set_count = 0
        self.side_base = self.side_count = 0
        self.in_base = self.jmp_pin = 0
        self.shiftctrl = 0
        self.wrap_bottom, self.wrap_top = 0, IMEM_DEPTH - 1
        self.own = 0
        self.t_lo = self.t_mid = self.t_hi = 0
        self.pat_mask = self.pat_match = 0

    def restart(self):
        """CTRL restart: PC<-0, clear regs, FIFOs, shift regs, divider, HALTED, fault slot."""
        self.f_pc = self.f_skip = self.f_kind = self.f_arg = 0
        self.f_armed = self.f_fired = 0
        self.f_hold = 0              # LATE in progress
        self.f_active = 0            # FLIP/MUTE until the instruction completes
        self.fired_now = 0           # the fault fired in this clk (read by the capture unit)
        self.halted = False
        self.pc = 0
        self.x = self.y = 0
        self.osr, self.osr_cnt = 0, 16
        self.isr, self.isr_cnt = 0, 0
        self.pinval = self.pindir = 0
        self.delay_cnt = 0
        self.mcount, self.mclass = 0, 0
        self.txf, self.rxf = [], []
        self.div_cnt = self.div_acc = 0
        self.stalling = False        # current instruction already had its first tick
        self.push_pending = False    # IN/MEASURE shifted, autopush waiting on a full RX FIFO
        self.m_w = self.m_level = 0  # MEASURE in progress

    # shift-control fields
    @property
    def in_dir(self): return self.shiftctrl & 1
    @property
    def out_dir(self): return (self.shiftctrl >> 1) & 1
    @property
    def autopush(self): return (self.shiftctrl >> 2) & 1
    @property
    def autopull(self): return (self.shiftctrl >> 3) & 1
    @property
    def push_thresh(self): return ((self.shiftctrl >> 4) & 0xF) or 16
    @property
    def pull_thresh(self): return ((self.shiftctrl >> 8) & 0xF) or 16

    # -- divider (isa.md 1.5) ----------------------------------------------
    def divider(self):
        if self.div_cnt == 0:
            s = self.div_acc + self.div_frac
            carry, self.div_acc = s >> 8, s & 0xFF
            self.div_cnt = max(1, self.div_int) - 1 + carry
            return True
        self.div_cnt -= 1
        return False

    # -- helpers ------------------------------------------------------------
    def next_pc(self):
        return self.wrap_bottom if self.pc == self.wrap_top else (self.pc + 1) % IMEM_DEPTH

    def main_write(self, base, count, data, dirs=False):
        """Pin write of OUT/MOV/SET: the only write FLIP inverts."""
        if self.f_active and self.f_kind == F_FLIP:
            data = ~data
        self.write_pins(base, count, data, dirs)

    def write_pins(self, base, count, data, dirs=False):
        if self.f_active and self.f_kind == F_MUTE:
            return
        for i in range(count):
            p = (base + i) % 16
            b = (data >> i) & 1
            if dirs:
                self.pindir = (self.pindir & ~(1 << p)) | (b << p)
            else:
                self.pinval = (self.pinval & ~(1 << p)) | (b << p)

    def shift_in(self, data, cnt):
        data &= (1 << cnt) - 1
        if self.in_dir == 0:
            self.isr = ((self.isr << cnt) | data) & MASK16
        else:
            self.isr = ((self.isr >> cnt) | (data << (16 - cnt))) & MASK16
        self.isr_cnt = min(16, self.isr_cnt + cnt)
        if self.autopush and self.isr_cnt >= self.push_thresh:
            self.push_pending = True
        return self.try_pending_push()

    def try_pending_push(self):
        """True when nothing is pending (instruction may complete)."""
        if not self.push_pending:
            return True
        if len(self.rxf) < FIFO_DEPTH:
            self.rxf.append(self.isr)
            self.isr, self.isr_cnt = 0, 0
            self.push_pending = False
            return True
        return False

    def illegal(self):
        self.chip.err |= ERR_ILLEGAL[self.idx]

    # -- one tick (isa.md 1.6 and 3) -------------------------------------
    def tick(self, I, flags_in):
        """Execute one tick. Returns (flag_set_mask, flag_clr_mask, resync)."""
        fset = fclr = 0
        resync = None
        if self.delay_cnt:
            self.delay_cnt -= 1
            return fset, fclr, resync

        if self.f_hold:                                      # LATE: not yet begun
            self.f_arg -= 1
            self.f_hold = int(self.f_arg != 0)               # clears in the tick that brings ARG to 0
            return fset, fclr, resync
        elif self.f_armed and not self.stalling and self.pc == self.f_pc:
            if self.f_skip:
                self.f_skip -= 1
            else:
                self.f_armed, self.f_fired, self.fired_now = 0, 1, 1
                if self.f_kind == F_STOP:
                    self.run = False
                    return fset, fclr, resync
                if self.f_kind != F_LATE:
                    self.f_active = 1
                elif self.f_arg:                             # ARG ticks, counting this one
                    self.f_arg -= 1
                    self.f_hold = int(self.f_arg != 0)
                    return fset, fclr, resync

        w = self.imem[self.pc]
        op, sd, opr = (w >> 13) & 7, (w >> 9) & 0xF, w & 0x1FF
        s = self.side_count
        delay = sd & ((1 << (4 - s)) - 1)
        side_val = sd >> (4 - s) if s else None

        ipins = rotr16(I, self.in_base)
        done, new_pc = True, None
        hi3, mid2, lo4 = (opr >> 6) & 7, (opr >> 4) & 3, opr & 0xF

        if op == 0:  # JMP
            cond, addr = hi3, opr & 0x3F
            if cond == 0: take = True
            elif cond == 1: take = self.x == 0
            elif cond == 2: take = self.x != 0; self.x = (self.x - 1) & MASK16
            elif cond == 3: take = self.y == 0
            elif cond == 4: take = self.y != 0; self.y = (self.y - 1) & MASK16
            elif cond == 5: take = self.x != self.y
            elif cond == 6: take = bool((I >> self.jmp_pin) & 1)
            else: take = self.mclass in (0, 3)
            if take:
                new_pc = addr

        elif op == 1:  # WAIT
            pol, src, idx = (opr >> 8) & 1, (opr >> 6) & 3, lo4
            if src == 0: c = (I >> idx) & 1
            elif src == 1: c = (I >> ((self.in_base + idx) % 16)) & 1
            elif src == 2: c = (flags_in >> (idx & 7)) & 1
            else: c = int((ipins & 0xFF & self.pat_mask) == self.pat_match)
            done = c == pol
            if done and src == 2 and pol == 1:
                fclr |= 1 << (idx & 7)

        elif op == 2:  # IN
            if self.push_pending:
                done = self.try_pending_push()
            else:
                cnt = lo4 or 16
                src = {0: ipins, 1: self.x, 2: self.y, 3: 0}.get(hi3)
                if src is None:
                    self.illegal()
                else:
                    done = self.shift_in(src, cnt)

        elif op == 3:  # OUT
            cnt = lo4 or 16
            if hi3 == 7:
                self.illegal()
            else:
                ok = True
                if self.autopull and self.osr_cnt >= self.pull_thresh:
                    if self.txf:
                        self.osr, self.osr_cnt = self.txf.pop(0), 0
                    else:
                        ok = False
                if not ok:
                    done = False
                else:
                    if self.out_dir:
                        data = self.osr & ((1 << cnt) - 1)
                        self.osr = (self.osr >> cnt) & MASK16 if cnt < 16 else 0
                    else:
                        data = (self.osr >> (16 - cnt)) & ((1 << cnt) - 1)
                        self.osr = (self.osr << cnt) & MASK16 if cnt < 16 else 0
                    self.osr_cnt = min(16, self.osr_cnt + cnt)
                    if hi3 == 0: self.main_write(self.out_base, self.out_count, data)
                    elif hi3 == 1: self.x = data
                    elif hi3 == 2: self.y = data
                    elif hi3 == 4: self.main_write(self.out_base, self.out_count, data, dirs=True)
                    elif hi3 == 5: new_pc = data & 0x3F
                    elif hi3 == 6: self.isr, self.isr_cnt = data, cnt

        elif op == 4:  # PUSH / PULL
            is_pull, ifc, blk = (opr >> 8) & 1, (opr >> 7) & 1, (opr >> 6) & 1
            if not is_pull:
                if ifc and self.isr_cnt < self.push_thresh:
                    pass
                elif len(self.rxf) < FIFO_DEPTH:
                    self.rxf.append(self.isr); self.isr, self.isr_cnt = 0, 0
                elif blk:
                    done = False
                else:
                    self.isr, self.isr_cnt = 0, 0
                    self.chip.err |= ERR_RX_OVF[self.idx]
            else:
                if ifc and self.osr_cnt < self.pull_thresh:
                    pass
                elif self.txf:
                    self.osr, self.osr_cnt = self.txf.pop(0), 0
                elif blk:
                    done = False
                else:
                    self.osr, self.osr_cnt = self.x, 0

        elif op == 5:  # MOV
            dst, mop, src = hi3, mid2, opr & 7
            v = [ipins, self.x, self.y, 0,
                 ((len(self.rxf) & 7) << 3) | (len(self.txf) & 7),
                 self.isr, self.osr, self.mcount][src]
            if mop == 1: v = ~v & MASK16
            elif mop == 2: v = bitrev16(v)
            if mop == 3 or dst == 7: self.illegal()      # reserved code: no-op (isa.md 2)
            elif dst == 0: self.main_write(self.out_base, self.out_count, v)
            elif dst == 1: self.x = v
            elif dst == 2: self.y = v
            elif dst == 3: self.main_write(self.out_base, self.out_count, v, dirs=True)
            elif dst == 4: new_pc = v & 0x3F
            elif dst == 5: self.isr, self.isr_cnt = v, 0
            elif dst == 6: self.osr, self.osr_cnt = v, 0

        elif op == 6:  # SET
            v = opr & 0x1F
            if hi3 == 0: self.main_write(self.set_base, min(5, self.set_count), v)
            elif hi3 == 1: self.x = v
            elif hi3 == 2: self.y = v
            elif hi3 == 4: self.main_write(self.set_base, min(5, self.set_count), v, dirs=True)
            else: self.illegal()

        else:  # SYS
            sub = hi3
            if sub == 0:  # MEASURE (isa.md 4)
                if self.push_pending:
                    done = self.try_pending_push()
                else:
                    pin = (self.in_base + (opr & 7)) % 16
                    lvl = (I >> pin) & 1
                    if not self.stalling:
                        self.m_level, self.m_w = lvl, 0
                    else:
                        self.m_w += 1
                    W = self.m_w
                    if (self.stalling and lvl != self.m_level) or W >= self.t_hi:
                        self.mcount = min(W, MASK16)
                        cls = 3 if W >= self.t_hi else 0 if W < self.t_lo else 1 if W < self.t_mid else 2
                        self.mclass = cls
                        emit, inv = (opr >> 3) & 3, (opr >> 5) & 1
                        if emit == 1:
                            done = self.shift_in(int(cls == (1 if inv else 2)), 1)
                        elif emit == 2:
                            done = self.shift_in(cls, 2)
                        elif emit == 3:
                            self.illegal()
                    else:
                        done = False
            elif sub == 1:  # FLAG
                k = opr & 7
                if (opr >> 5) & 1: fclr |= 1 << k
                else: fset |= 1 << k
            elif sub == 2:  # RESYNC
                resync = "half" if (opr >> 5) & 1 else "full"
            elif sub == 3:  # HALT: PC stays on this instruction
                self.run, self.halted = False, True
                new_pc, delay = self.pc, 0
            elif sub == 4:  # NOP
                pass
            else:
                self.illegal()

        # side-set wins over the main write to the same pin (isa.md 2)
        if s and not self.stalling:
            self.write_pins(self.side_base, s, side_val)

        if self.on_exec:
            self.on_exec(self, w, not self.stalling, done, new_pc)
        if done:
            self.f_active = 0
            self.stalling = False
            self.pc = new_pc if new_pc is not None else self.next_pc()
            self.delay_cnt = delay
        else:
            self.stalling = True
        return fset, fclr, resync


class Chip:
    def __init__(self):
        self.eng = [Engine(0, self), Engine(1, self)]
        self.flags = 0
        self.err = 0
        self.cap_en = self.cap_start_fault = self.cap_started = 0
        self.cap_mask = self.cap_prev = self.cap_dt = 0
        self.capf = []                 # [(dt, pins word)]
        self.sync1 = self.sync2 = 0    # input synchronizer stages, 16-bit I-space
        self.host_rdata = 0            # result of the last same-clock host read
        self.pad = (0, 0, 0)           # registered (uo_out[6:0], uio_out, uio_oe)
        self.cycle = 0
        self.ui_in = 0                 # pad levels the testbench drives
        self.uio_in = 0
        self.trace = []                # [(cycle, uo_out, uio_out, uio_oe)] on change

    # -- host register access (isa.md 6.1) --------------------------------
    def load(self, e, img):
        for i, w in enumerate(img["words"]):
            self.write(IMEM_BASE[e] + img["origin"] + i, w)
        self.write(ENG_BASE[e] + R_WRAP, (img["wrap_top"] << 6) | img["wrap_bottom"])
        self.write(ENG_BASE[e] + R_SIDE, (img["side_count"] << 4) | (self.eng[e].side_base & 0xF))

    def write(self, a, v):
        v &= MASK16
        if a == A_CTRL:
            for e in (0, 1):
                if (v >> (2 + e)) & 1:
                    self.eng[e].restart()
            for e in (0, 1):
                new = bool((v >> e) & 1)
                eng = self.eng[e]
                if new and not eng.run:
                    eng.div_cnt = eng.div_acc = 0
                if new:
                    eng.halted = False
                eng.run = new
        elif a == A_ERR:
            self.err &= ~v
        elif a == A_FLAGS:
            self.flags = v & 0xFF
        elif a == A_CAP_CTRL:
            self.cap_en, self.cap_start_fault = v & 1, v >> 1 & 1
            if v & 4:
                self.capf = []
            if v & 1:
                self.cap_started = 0
        elif a == A_CAP_MASK:
            self.cap_mask = v & 0x1FFF
        elif a >= 0x80:
            e = 0 if a < 0xC0 else 1
            if self.eng[e].run:
                self.err |= ERR_IMEM_RUN
            else:
                self.eng[e].imem[a - IMEM_BASE[e]] = v
        elif 0x20 <= a < 0x60:
            e = 0 if a < 0x40 else 1
            self._write_eng(self.eng[e], a - ENG_BASE[e], v)

    def _write_eng(self, g, r, v):
        if r == R_FIFO:
            if len(g.txf) < FIFO_DEPTH:
                g.txf.append(v)
        elif r == R_DIV_INT:
            if v == 0:
                self.err |= ERR_BAD_DIV
            g.div_int = max(1, v)
        elif r == R_DIV_FRAC: g.div_frac = v & 0xFF
        elif r == R_OUT_BASE: g.out_base = v & 0xF
        elif r == R_OUT_COUNT: g.out_count = min(16, v & 0x1F)
        elif r == R_SET_BASE: g.set_base = v & 0xF
        elif r == R_SET_COUNT: g.set_count = min(5, v & 0x7)
        elif r == R_SIDE: g.side_base, g.side_count = v & 0xF, min(2, (v >> 4) & 3)
        elif r == R_IN_BASE: g.in_base = v & 0xF
        elif r == R_JMP_PIN: g.jmp_pin = v & 0xF
        elif r == R_SHIFTCTRL: g.shiftctrl = v & 0xFFF
        elif r == R_WRAP: g.wrap_bottom, g.wrap_top = v & 0x3F, (v >> 6) & 0x3F
        elif r == R_OWN: g.own = v
        elif r == R_T_LO: g.t_lo = v
        elif r == R_T_MID: g.t_mid = v
        elif r == R_T_HI: g.t_hi = v
        elif r == R_PAT: g.pat_mask, g.pat_match = v & 0xFF, (v >> 8) & 0xFF
        elif r == R_FAULT_AT: g.f_pc, g.f_skip = v & 0x3F, v >> 8
        elif r == R_FAULT_CTL:                               # ends any fault in progress
            g.f_kind, g.f_armed, g.f_arg = v & 3, (v >> 7) & 1, v >> 8
            g.f_fired = g.f_hold = g.f_active = 0

    def read(self, a):
        """Host read, including the RX FIFO pop side effect."""
        v = self.peek(a)
        if a == A_CAP_PINS and self.capf:
            self.capf.pop(0)
        for e in (0, 1):
            if a == ENG_BASE[e] + R_FIFO and self.eng[e].rxf:
                self.eng[e].rxf.pop(0)
        return v

    def peek(self, a):
        """Register value with no side effect."""
        if a == A_STATUS:
            e0, e1 = self.eng
            return (e0.run | e1.run << 1 | e0.halted << 2 | e1.halted << 3
                    | int(bool(e0.own & e1.own)) << 4 | (len(self.capf) >> 2) << 5)
        if a == A_ERR: return self.err
        if a == A_FLAGS: return self.flags
        if a == A_ID: return CHIP_ID
        if a == A_CAP_CTRL: return len(self.capf) << 8 | self.cap_start_fault << 1 | self.cap_en
        if a == A_CAP_MASK: return self.cap_mask
        if a == A_CAP_DT: return self.capf[0][0] if self.capf else 0
        if a == A_CAP_PINS: return self.capf[0][1] if self.capf else 0
        if a >= 0x80:
            e = 0 if a < 0xC0 else 1
            return 0 if self.eng[e].run else self.eng[e].imem[a - IMEM_BASE[e]]
        if 0x20 <= a < 0x60:
            e = 0 if a < 0x40 else 1
            g, r = self.eng[e], a - ENG_BASE[e]
            if r == R_FIFO: return g.rxf[0] if g.rxf else 0
            if r == R_FSTAT: return (len(g.rxf) << 3) | len(g.txf)
            return {R_DIV_INT: g.div_int, R_DIV_FRAC: g.div_frac,
                    R_OUT_BASE: g.out_base, R_OUT_COUNT: g.out_count,
                    R_SET_BASE: g.set_base, R_SET_COUNT: g.set_count,
                    R_SIDE: g.side_count << 4 | g.side_base, R_IN_BASE: g.in_base,
                    R_JMP_PIN: g.jmp_pin, R_SHIFTCTRL: g.shiftctrl,
                    R_WRAP: g.wrap_top << 6 | g.wrap_bottom, R_OWN: g.own,
                    R_T_LO: g.t_lo, R_T_MID: g.t_mid, R_T_HI: g.t_hi,
                    R_PAT: g.pat_match << 8 | g.pat_mask,
                    R_FAULT_AT: g.f_skip << 8 | g.f_pc,
                    R_FAULT_CTL: g.f_arg << 8 | g.f_armed << 7 | g.f_kind,
                    R_FAULT_STAT: g.f_fired << 1 | g.f_armed,
                    R_PC: g.pc, R_X: g.x, R_Y: g.y, R_MCOUNT: g.mcount}.get(r, 0)
        return 0

    # -- pins ---------------------------------------------------------------
    def _i_space(self):
        """Raw (pre-sync) 16-bit I-space from pad levels (isa.md 1.2)."""
        return (self.uio_in & 0xFF) | (((self.ui_in >> 3) & 0x1F) << 8)

    def _merge(self):
        e0, e1 = self.eng
        val = dirs = 0
        for p in range(16):
            if (e1.own >> p) & 1: g = e1
            elif (e0.own >> p) & 1: g = e0
            else: continue
            val |= ((g.pinval >> p) & 1) << p
            dirs |= ((g.pindir >> p) & 1) << p
        uio_out, uio_oe = val & 0xFF, dirs & 0xFF
        owned = (e0.own | e1.own)
        uo = (val >> 8) & 0x7F & (owned >> 8)
        return uo, uio_out, uio_oe & (owned & 0xFF)

    # -- one clk cycle -----------------------------------------------------
    def step(self, host=None):
        """Advance one clk cycle. Returns the pad outputs visible during this cycle.

        host: optional (is_write, addr, data) register access in this same clock,
        ordered by isa.md 6.3 (this is what the lockstep test uses). A read result
        lands in self.host_rdata. Chip.write()/read() between steps are a backdoor
        that acts before the next clock."""
        visible = self.pad
        if host:
            start = (self.err, [g.run for g in self.eng],
                     [len(g.txf) for g in self.eng], [len(g.rxf) for g in self.eng])
            if not host[0]:
                self.host_rdata = self.peek(host[1])
            elif host[1] == A_ERR:
                self.err = 0           # collects only what is raised in this clock (6.3 rule 4)
        nxt_pad = self._merge()                 # PINVAL as of the start of this cycle
        I = self.sync2
        flags_in = self.flags
        fset = fclr = 0
        cap_level = len(self.capf)          # full/empty use the level at the start of the clk
        for g in self.eng:
            g.fired_now = 0
            if not g.run:
                continue
            if g.divider():
                s, c, rs = g.tick(I, flags_in)
                fset |= s; fclr |= c
                if rs:
                    n = g.div_int if rs == "full" else max(1, g.div_int >> 1)
                    g.div_cnt, g.div_acc = n - 1, 0
        self.flags = ((self.flags & ~fclr) | fset) & 0xFF   # set wins over clear
        if self.cap_en:
            self._capture(I & 0x1FFF)
        if host:
            self._host_same_clock(host, start, cap_level)
        self.pad = nxt_pad
        self.sync2, self.sync1 = self.sync1, self._i_space()
        if not self.trace or self.trace[-1][1:] != visible:
            self.trace.append((self.cycle,) + visible)
        self.cycle += 1
        return visible

    def _capture(self, I):
        """One clk of the capture unit (isa.md 4c)."""
        f0, f1 = self.eng[0].fired_now, self.eng[1].fired_now
        if self.cap_started or not self.cap_start_fault or f0 or f1:
            first = not self.cap_started
            if first or (I ^ self.cap_prev) & self.cap_mask or f0 or f1 or self.cap_dt == MASK16:
                if len(self.capf) >= CAP_DEPTH:
                    self.err |= ERR_CAP_OVF
                    self.cap_en = 0
                else:
                    self.capf.append((0 if first else self.cap_dt, f1 << 15 | f0 << 14 | I))
                    self.cap_dt, self.cap_started = 1, 1
            else:
                self.cap_dt += 1
        self.cap_prev = I

    def _host_same_clock(self, host, start, cap_level):
        """Second half of a same-clock host access (isa.md 6.3): decisions use the
        state at the start of the clock, effects land after the engines' updates."""
        is_write, a, v = host
        err0, run0, tx0, rx0 = start
        e = int(a >= 0xC0) if a >= 0x80 else int(a >= 0x40)
        if not is_write:
            if a == A_CAP_PINS and cap_level:
                self.capf.pop(0)
            if a == ENG_BASE[e] + R_FIFO and rx0[e]:
                self.eng[e].rxf.pop(0)
            return
        if a == A_ERR:
            self.err |= err0 & ~v        # an error raised this clock survives, even if it was already set
        elif a == ENG_BASE[e] + R_FIFO:
            if tx0[e] < FIFO_DEPTH:
                self.eng[e].txf.append(v & MASK16)
        elif a >= 0x80:
            if run0[e]:
                self.err |= ERR_IMEM_RUN
            else:
                self.eng[e].imem[a - IMEM_BASE[e]] = v & MASK16
        elif a == A_CTRL:
            self.write(a, v)          # lands after HALT: the host wins and run 0->1 restarts the divider
        else:
            self.write(a, v)

    def run_cycles(self, n):
        for _ in range(n):
            self.step()

    def edges(self, which, bit):
        """[(cycle, level)] for one output bit. which: 'uo' or 'uio'."""
        k = 1 if which == "uo" else 2
        out, last = [], None
        for c, *vals in self.trace:
            lvl = (vals[k - 1] >> bit) & 1
            if lvl != last:
                out.append((c, lvl))
                last = lvl
        return out


if __name__ == "__main__":
    print("tock_iss: import this module; see examples/run_uart_tx.py")

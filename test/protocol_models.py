"""Device-side protocol models. Pure Python, one call per clk, no simulator needed.

These are the independent oracles of verification-plan.md layer 4: they are written
from the protocols' own rules and see only pin levels. They must never import the
ISS, the assembler or anything in examples/. The same objects run under pytest
(against the ISS) and under cocotb (against RTL and gate level).

Every model has step(...) called once per clk cycle with the pad levels of that
cycle, and collects rule violations in .errors (empty = clean).
"""
import random


# ---------------------------------------------------------------- UART ----
class UartSender:
    """8N1 line driver. bit_clk is a real number, so baud error is easy to inject.
    items: byte values, or (byte, {"stop": 0/1, "gap": extra idle bits})."""

    def __init__(self, items, bit_clk, t0):
        self.segs, t = [], float(t0)
        for it in items:
            b, opt = it if isinstance(it, tuple) else (it, {})
            bits = [0] + [(b >> i) & 1 for i in range(8)] + [opt.get("stop", 1)]
            for lvl in bits:
                self.segs.append((t, lvl))
                t += bit_clk
            self.segs.append((t, 1))
            t += opt.get("gap", 0) * bit_clk
        self.end = t
        self.t = 0
        self.i = -1

    def step(self):
        while self.i + 1 < len(self.segs) and self.segs[self.i + 1][0] <= self.t:
            self.i += 1
        self.t += 1
        return 1 if self.i < 0 else self.segs[self.i][1]


class UartMonitor:
    """8N1 receiver: samples each bit at its centre. .bytes = [(byte, stop_ok)]."""

    def __init__(self, bit_clk):
        self.bit, self.prev, self.t, self.start = bit_clk, 1, 0, None
        self.n = self.acc = 0
        self.bytes = []

    def step(self, level):
        if self.start is None:
            if self.prev == 1 and level == 0:
                self.start, self.n, self.acc = self.t, 0, 0
        elif self.t >= self.start + (self.n + 0.5) * self.bit:
            if self.n == 0 and level:
                self.start = None                     # glitch
            elif 1 <= self.n <= 8:
                self.acc |= level << (self.n - 1)
            elif self.n == 9:
                self.bytes.append((self.acc, bool(level)))
                self.start = None
            self.n += 1
        self.prev, self.t = level, self.t + 1


# ----------------------------------------------------------------- SPI ----
class SpiTarget:
    """SPI peripheral, any mode, MSB first, 8-bit words.
    miso_delay: clks from the edge that shifts data to the new MISO level."""

    def __init__(self, mode, tx, miso_delay=0, min_setup=1, min_hold=1):
        self.cpol, self.cpha = mode >> 1, mode & 1
        self.tx, self.delay = list(tx), miso_delay
        self.min_setup, self.min_hold = min_setup, min_hold
        self.rx, self.frames, self.errors, self.pending = [], [], [], []
        self.cs, self.sck, self.mosi = 1, self.cpol, 0
        self.t = 0
        self.mosi_t = self.sample_t = -10**9
        self.miso, self.byte_i, self.bits, self.shift = 1, 0, 0, 0
        self.lead_t, self.periods = None, []

    def _next_miso(self):
        """Put bit number self.out_n on MISO."""
        byte, bit = divmod(self.out_n, 8)
        v = self.tx[byte] if byte < len(self.tx) else 0xFF
        self.pending.append((self.t + self.delay, (v >> (7 - bit)) & 1))
        self.out_n += 1

    def step(self, cs, sck, mosi):
        if mosi != self.mosi:
            if not self.cs and self.t - self.sample_t < self.min_hold:
                self.errors.append(f"t={self.t}: MOSI hold {self.t - self.sample_t} clk")
            self.mosi_t = self.t
        if cs != self.cs:
            if sck != self.cpol or self.sck != self.cpol:
                self.errors.append(f"t={self.t}: CS changed while SCK not idle")
            if cs == 0:
                self.cur, self.bits, self.shift, self.out_n = [], 0, 0, 0
                self.lead_t = None
                if self.cpha == 0:
                    self._next_miso()                 # first bit is out before any edge
            else:
                if self.bits % 8:
                    self.errors.append(f"t={self.t}: frame of {self.bits} bits")
                self.frames.append(self.cur)
                self.rx += self.cur
        elif not cs and sck != self.sck:
            leading = sck != self.cpol
            if leading:
                if self.lead_t is not None:
                    self.periods.append(self.t - self.lead_t)
                self.lead_t = self.t
            if leading == (self.cpha == 0):           # sampling edge
                if self.t - self.mosi_t < self.min_setup:
                    self.errors.append(f"t={self.t}: MOSI setup {self.t - self.mosi_t} clk")
                self.sample_t = self.t
                self.shift = (self.shift << 1 | mosi) & 0xFF
                self.bits += 1
                if self.bits % 8 == 0:
                    self.cur.append(self.shift)
            else:
                self._next_miso()
        elif cs and sck != self.sck:
            self.errors.append(f"t={self.t}: SCK edge with CS high")
        self.cs, self.sck, self.mosi = cs, sck, mosi
        while self.pending and self.pending[0][0] <= self.t:
            self.miso = self.pending.pop(0)[1]
        self.t += 1
        return self.miso


class SpiController:
    """Mode 0 controller. frames: lists of bytes, or (bytes, bits to send) to cut a frame short.
    half: clks per SCK half period. .got = the bytes read in each frame."""

    def __init__(self, frames, half, gap=100):
        self.got, self.done = [], False
        self.gen = self._run(frames, half, gap)
        next(self.gen)

    def _run(self, frames, half, gap):
        miso = yield 1, 0, 0
        for f in frames:
            data, nbits = f if isinstance(f, tuple) else (f, 8 * len(f))
            for _ in range(gap):
                miso = yield 1, 0, 0
            bits = []
            for n in range(nbits):
                mosi = data[n // 8] >> (7 - n % 8) & 1
                for _ in range(half):
                    miso = yield 0, 0, mosi
                bits.append(miso)                     # the level just before the rising edge
                for _ in range(half):
                    miso = yield 0, 1, mosi
            for _ in range(half):
                miso = yield 0, 0, 0
            self.got.append([int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, nbits - 7, 8)])
        self.done = True
        while True:
            yield 1, 0, 0

    def step(self, miso):
        """MISO of this clk -> (cs, sck, mosi) for the next one."""
        return self.gen.send(miso)


# ------------------------------------------------------- low-speed USB ----
USB_J, USB_K, USB_SE0 = 2, 1, 0                       # {D-, D+}; USB 2.0 section 7.1.7


class UsbSender:
    """Drives low-speed packets. packets: byte lists, or raw strings of J, K and 0 (= SE0), one per
    bit. bit_clk is a real number; every edge moves by up to jitter clks, at random."""

    def __init__(self, packets, bit_clk, t0, gap_bits=8, jitter=0, seed=0):
        rnd = random.Random(seed)
        self.segs, t = [], float(t0)
        for p in packets:
            for s in p if isinstance(p, str) else self.encode(p):
                self.segs.append((t + rnd.uniform(-jitter, jitter), {"J": USB_J, "K": USB_K, "0": USB_SE0}[s]))
                t += bit_clk
            self.segs.append((t, USB_J))
            t += gap_bits * bit_clk
        self.end, self.t, self.i = t, 0, -1

    @staticmethod
    def encode(data):
        bits, line, ones, out = [0] * 7 + [1] + [b >> i & 1 for b in data for i in range(8)], "J", 0, ""
        for b in bits:
            if not b:
                line = "K" if line == "J" else "J"
            out += line
            ones = ones + 1 if b else 0
            if ones == 6:
                line, ones = "K" if line == "J" else "J", 0
                out += line
        return out + "00J"

    def step(self):
        while self.i + 1 < len(self.segs) and self.segs[self.i + 1][0] <= self.t:
            self.i += 1
        self.t += 1
        return USB_J if self.i < 0 else self.segs[self.i][1]


class UsbMonitor:
    """Low-speed receiver that measures the time between line changes. .packets = lists of bytes;
    .errors = rule violations, including any edge more than tol clks off the bit grid."""

    def __init__(self, bit_clk, tol=2):
        self.bit, self.tol, self.t, self.line, self.since = bit_clk, tol, 0, USB_J, None
        self.runs, self.packets, self.errors = None, [], []

    def step(self, line):
        if line != self.line:
            if self.runs is None and line == USB_K:
                self.runs = []                        # start of packet
            elif self.runs is not None:
                n = round((self.t - self.since) / self.bit)
                if abs(self.t - self.since - n * self.bit) > self.tol:
                    self.errors.append(f"t={self.t}: edge off the grid by {self.t - self.since - n * self.bit:.1f}")
                self.runs.append((self.line, n))
                if self.line == USB_SE0:
                    self._packet(line)
                    self.runs = None
            self.line, self.since = line, self.t
        self.t += 1

    def _packet(self, after):
        *runs, (_, se0) = self.runs
        if se0 != 2 or after != USB_J:
            self.errors.append(f"t={self.t}: end of packet: SE0 for {se0} bits, then {after}")
        bits, stuffed = [], False
        for _, n in runs:                             # a run is one 0, then n - 1 ones
            if n > 7:
                self.errors.append(f"t={self.t}: {n - 1} ones in a row")
            bits += [1] * (n - 1) if stuffed else [0] + [1] * (n - 1)
            stuffed = n == 7
        if stuffed:
            self.errors.append(f"t={self.t}: no stuffed bit before the end of packet")
        if bits[:8] != [0] * 7 + [1] or len(bits) % 8:
            self.errors.append(f"t={self.t}: bad SYNC or length: {len(bits)} bits")
        self.packets.append([int("".join(map(str, bits[i:i + 8][::-1])), 2) for i in range(8, len(bits) - 7, 8)])


# ----------------------------------------------------------------- I2C ----
class OpenDrainLine:
    """Wired-AND line with a pull-up: falls at once, rises rise_clk after the last release."""

    def __init__(self, rise_clk=0):
        self.rise, self.level, self.cnt = rise_clk, 1, 0

    def step(self, *pull_low):
        if any(pull_low):
            self.level, self.cnt = 0, self.rise
        elif not self.level:
            if self.cnt:
                self.cnt -= 1
            else:
                self.level = 1
        return self.level


class I2cTarget:
    """Register-file target (24Cxx style): write = pointer byte then data; read = from the
    pointer. nack_after: NACK every written byte once that many were taken in a transfer.
    stretch: clks to hold SCL low after each ACK bit. hold: clks from SCL fall to SDA change."""

    def __init__(self, addr, mem=None, nack_after=None, stretch=0, hold=18):
        self.addr, self.mem = addr, dict(mem or {})
        self.nack_after, self.stretch, self.hold = nack_after, stretch, hold
        self.scl = self.sda = 1
        self.sda_low = self.scl_low = False
        self.state, self.n, self.sh, self.ptr = "idle", 0, 0, 0
        self.log, self.t, self.todo, self.stretch_end = [], 0, None, 0

    def _drive(self, low):
        self.todo = (self.t + self.hold, low)

    def step(self, scl, sda):
        if scl and self.scl and sda != self.sda:
            if sda == 0:
                self.log.append("S"); self.state, self.n, self.sh = "addr", 0, 0
            else:
                self.log.append("P"); self.state = "idle"
            self._drive(False)
        elif scl and not self.scl:
            self._rise(sda)
        elif not scl and self.scl:
            self._fall()
        self.scl, self.sda = scl, sda
        if self.todo and self.t >= self.todo[0]:
            self.sda_low, self.todo = self.todo[1], None
        self.scl_low = self.t < self.stretch_end
        self.t += 1
        return self.scl_low, self.sda_low

    def _rise(self, sda):
        if self.state in ("addr", "write") and self.n < 8:
            self.sh = (self.sh << 1 | sda) & 0xFF
        elif self.state == "read" and self.n == 8:
            self.master_ack = sda == 0
        self.n += 1

    def _fall(self):
        st = self.state
        if st == "idle" or self.n == 0:
            return
        if self.n == 8 and st in ("addr", "write"):
            self._drive(self._take_byte())
        elif self.n == 8:
            self._drive(False)                        # read: let the controller ack
        elif self.n == 9:
            self.n = 0
            if self.stretch:
                self.stretch_end = self.t + self.stretch
            if st == "addr":
                self.state = {None: "idle", 0: "write", 1: "read"}[self.rw]
            elif st == "read" and not self.master_ack:
                self.state = "idle"
            if self.state == "read":
                self.sh = self.mem.get(self.ptr, 0xFF)
                self.log.append(("R", self.sh)); self.ptr = (self.ptr + 1) & 0xFF
                self._drive(not self.sh >> 7)
            else:
                self._drive(False)
        elif st == "read":
            self._drive(not (self.sh >> (7 - self.n)) & 1)

    def _take_byte(self):
        """Full byte received: return True to ACK."""
        if self.state == "addr":
            hit = self.sh >> 1 == self.addr
            self.rw = self.sh & 1 if hit else None
            self.log.append(("A", self.sh, hit)); self.taken = 0
            return hit
        ok = self.nack_after is None or self.taken < self.nack_after
        self.log.append(("W", self.sh, ok))
        if ok:
            if self.taken == 0:
                self.ptr = self.sh
            else:
                self.mem[self.ptr] = self.sh; self.ptr = (self.ptr + 1) & 0xFF
            self.taken += 1
        return ok


class I2cController:
    """transfers: lists of ("W", addr, bytes) or ("R", addr, count), joined by repeated START and
    ended by STOP. Waits for a stretched clock. .log = ("W", acks) or ("R", address ack, bytes).
    A NACK ends the transfer. hold: clks from SCL low to an SDA change."""

    def __init__(self, transfers, clk_hz, bus_hz, hold=None):
        s = I2C_SPEC[bus_hz]
        c = {k: int(v * clk_hz / 1e9 * 1.05) + 2 for k, v in s.items()}
        self.low, self.high = c["period"] - c["tHIGH"], c["tHIGH"]
        self.hold = self.low // 4 if hold is None else hold
        self.su_sta, self.hd_sta, self.su_sto, self.buf = c["tSU_STA"], c["tHD_STA"], c["tSU_STO"], c["tBUF"]
        self.log, self.done, self.stretched = [], False, 0
        self.gen = self._run(transfers)
        next(self.gen)

    def _hold(self, n, scl_low, sda_low):
        for _ in range(n):
            self.bus = yield scl_low, sda_low

    def _rise(self, sda_low):
        """Release SCL and wait until it is high."""
        n = 0
        while True:
            self.bus = yield False, sda_low
            if self.bus[0]:
                break
            n += 1
        self.stretched = max(self.stretched, n)

    def _bit(self, b):
        yield from self._hold(self.hold, True, self.sda_low)         # hold the old bit a little
        self.sda_low = not b
        yield from self._hold(self.low - self.hold, True, self.sda_low)
        yield from self._rise(self.sda_low)
        yield from self._hold(self.high // 2, False, self.sda_low)
        got = self.bus[1]
        yield from self._hold(self.high - self.high // 2, False, self.sda_low)
        return got

    def _byte(self, b, ack):
        got = 0
        for i in range(7, -1, -1):
            got = got << 1 | (yield from self._bit(b >> i & 1))
        return got, (yield from self._bit(ack))

    def _start(self, repeated):
        if repeated:
            yield from self._hold(self.low, True, False)
            yield from self._rise(False)
            yield from self._hold(self.su_sta, False, False)
        self.sda_low = True
        yield from self._hold(self.hd_sta, False, True)

    def _run(self, transfers):
        self.bus = (1, 1)
        self.sda_low = False
        for parts in transfers:
            yield from self._hold(self.buf, False, False)
            for n, (kind, addr, arg) in enumerate(parts):
                yield from self._start(n > 0)
                _, nack = yield from self._byte(addr << 1 | (kind == "R"), 1)
                if kind == "R":
                    data = []
                    for i in range(arg if not nack else 0):
                        data.append((yield from self._byte(0xFF, i == arg - 1))[0])
                    self.log.append(("R", not nack, data))
                else:
                    acks = [not nack]
                    for b in arg:
                        if nack:
                            break
                        _, nack = yield from self._byte(b, 1)
                        acks.append(not nack)
                    self.log.append(("W", acks))
                if nack:
                    break
            yield from self._hold(self.low, True, True)              # STOP
            yield from self._rise(True)
            yield from self._hold(self.su_sto, False, True)
            self.sda_low = False
        yield from self._hold(self.buf, False, False)
        self.done = True
        while True:
            yield False, False

    def step(self, scl, sda):
        """Bus levels of this clk -> (scl_low, sda_low) for the next one."""
        return self.gen.send((scl, sda))


# NXP UM10204 rev 7.0, table 11, minimum times in ns.
I2C_SPEC = {
    100e3: dict(tHD_STA=4000, tLOW=4700, tHIGH=4000, tSU_STA=4700, tSU_DAT=250, tHD_DAT=0,
                tSU_STO=4000, tBUF=4700, period=10000),
    400e3: dict(tHD_STA=600, tLOW=1300, tHIGH=600, tSU_STA=600, tSU_DAT=100, tHD_DAT=0,
                tSU_STO=600, tBUF=1300, period=2500),
}


class I2cTimingChecker:
    """Measures the bus from pin levels only. .min[name] = shortest value seen, in ns."""

    def __init__(self, clk_hz):
        self.ns, self.t = 1e9 / clk_hz, 0
        self.scl = self.sda = 1
        self.last, self.min = {}, {}

    def _note(self, name, since):
        if since in self.last:
            v = (self.t - self.last[since]) * self.ns
            self.min[name] = min(v, self.min.get(name, 1e18))

    def step(self, scl, sda):
        if scl and self.scl and sda != self.sda:
            if sda == 0:
                self._note("tBUF", "stop"); self._note("tSU_STA", "scl_r")
                self.last = {"start": self.t}
            else:
                self._note("tSU_STO", "scl_r")
                self.last = {"stop": self.t}
        else:
            if scl and not self.scl:
                self._note("tLOW", "scl_f"); self._note("tSU_DAT", "sda")
                self._note("period", "scl_r"); self.last["scl_r"] = self.t
            if not scl and self.scl:
                self._note("tHIGH", "scl_r"); self._note("tHD_STA", "start")
                self.last.pop("start", None); self.last["scl_f"] = self.t
            if sda != self.sda:
                self._note("tHD_DAT", "scl_f"); self.last["sda"] = self.t
        self.scl, self.sda, self.t = scl, sda, self.t + 1

    def violations(self, bus_hz):
        return [f"{k} = {self.min[k]:.0f} ns < {lim} ns" for k, lim in I2C_SPEC[bus_hz].items()
                if k in self.min and self.min[k] < lim - 0.01]

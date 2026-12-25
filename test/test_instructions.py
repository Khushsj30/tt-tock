"""Layer 3: every instruction encoding, RTL against the ISS in lockstep.

The 12 bits that choose what an instruction does (opcode and operand) have 4096 values, reserved
ones included. Each must complete at least once. The other 4 bits are side-set and delay: every
opcode and field must complete with 0, 1 and 2 side-set pins, each with no delay and with the
longest delay. Every kind of stall must be entered and left.

Both engines run memories full of encodings that are still missing, with random settings, moving
input pins and a host that serves the FIFOs. Encodings that stop the engine get their own runs.
On a netlist (GATES=yes) only a few rounds run, without the completeness check.
"""
import random

import cocotb

from bench import GATES, Bench
from tock_iss import ENG_BASE, IMEM_BASE, R_DIV_FRAC, R_DIV_INT, R_FIFO, R_FSTAT, R_PC
from tock_rand import random_regs

CTRL, FLAGS = 0x00, 0x03
WAIT, INP, OUT, PUSHPULL, SYS = 1, 2, 3, 4, 7
IDLE = 1200                     # clks without anything new: load the next programs


def opcode(enc):
    return enc >> 9


def word(enc, side_delay):
    return opcode(enc) << 13 | side_delay << 9 | enc & 0x1FF


def halts(enc):
    return opcode(enc) == SYS and enc >> 6 & 7 == 3


def never_completes(enc):
    """WAIT 1 on I[13], I[14] or I[15], which always read 0."""
    return opcode(enc) == WAIT and enc >> 6 & 7 == 4 and enc & 15 >= 13


def stall_kind(w):
    op, field = w >> 13, w >> 6 & 7
    if op == WAIT:
        return f"wait src{field & 3} pol{field >> 2}"
    return {INP: "autopush", OUT: "autopull", PUSHPULL: "pull" if field & 4 else "push", SYS: "measure"}[op]


STALLS = {f"wait src{s} pol{p}" for s in range(4) for p in (0, 1)} | {
    "autopush", "autopull", "push", "pull", "measure"}
SPECIAL = [e for e in range(4096) if halts(e) or never_completes(e)]


class Coverage:
    def __init__(self):
        self.encodings = set(range(4096)) - set(SPECIAL)
        self.delays = {(f, s, d) for f in range(64) if f != 0b111011 for s in range(3) for d in ("0", "max")}
        self.stalls = set(STALLS)
        self.new = False

    def on_exec(self, eng, w, first, done, new_pc):
        if not done:
            return
        enc, s = w >> 13 << 9 | w & 0x1FF, eng.side_count
        longest = (1 << 4 - s) - 1
        delay = w >> 9 & longest
        hit = {enc} & self.encodings
        if delay in (0, longest):
            hit |= {(enc >> 6, s, "max" if delay else "0")} & self.delays
        if not first:
            hit |= {stall_kind(w)} & self.stalls
        self.encodings -= hit
        self.delays -= hit
        self.stalls -= hit
        self.new = self.new or bool(hit)

    def missing(self):
        return len(self.encodings) + len(self.delays) + len(self.stalls)


async def begin(b, writes, cov=None):
    await b.reset()
    await b.load(writes)
    b.lockstep(writes)
    if cov:
        for e in b.iss.eng:
            e.on_exec = cov.on_exec


def make_round(r, cov):
    """Settings and 64 words for both engines, filled with encodings that are still missing."""
    todo = sorted(cov.encodings)
    r.shuffle(todo)
    fields = sorted({f for f, _, _ in cov.delays})
    todo += [r.choice(fields) << 6 | r.randrange(64) for _ in range(128) if fields]
    todo += [r.randrange(4096) for _ in range(256)]           # always more than enough to fill
    todo = [enc for enc in todo if enc not in SPECIAL][:128]
    assert len(todo) == 128
    r.shuffle(todo)
    writes = []
    for e in range(2):
        regs = random_regs(r)
        regs[R_DIV_INT], regs[R_DIV_FRAC] = r.choice([(1, 0), (1, 0), (2, 0), (1, 77)])
        words = [word(enc, r.choice([0, 0, 15, r.randrange(16)])) for enc in todo[64 * e:64 * e + 64]]
        writes += [(IMEM_BASE[e] + i, w) for i, w in enumerate(words)]
        writes += [(ENG_BASE[e] + reg, v) for reg, v in regs.items()]
        writes += [(ENG_BASE[e] + R_FIFO, r.randrange(1 << 16)) for _ in range(4)]
    return writes


@cocotb.test()
async def test_every_encoding(dut):
    r, cov, b = random.Random("tock-instructions"), Coverage(), Bench(dut)
    await b.start()
    rounds = 0
    while cov.missing() and rounds < (3 if GATES else 2000):
        rounds += 1
        await begin(b, make_round(r, cov), cov)
        b.write(CTRL, 3)
        last = b.cycle
        while b.cycle - last < IDLE:
            if r.random() < 0.2:
                b.ui_hi ^= (r.getrandbits(5) & r.getrandbits(5)) << 3
                b.uio ^= r.getrandbits(8) & r.getrandbits(8)
            if b.host_idle:
                e = r.choice(ENG_BASE)
                b.write(e + R_FIFO, r.randrange(1 << 16))
                b.read(e + R_FIFO, lambda got: None)
                if r.random() < 0.3:
                    b.write(FLAGS, r.randrange(256))
            await b.tick()
            if cov.new:
                last, cov.new = b.cycle, False
    dut._log.info(f"{rounds} rounds, {4096 - len(SPECIAL) - len(cov.encodings)} encodings completed; missing: "
                  f"{len(cov.encodings)} encodings, {len(cov.delays)} delay cases, {len(cov.stalls)} stalls")
    if not GATES:
        assert not cov.missing(), (sorted(cov.encodings)[:20], sorted(cov.delays)[:20], cov.stalls)


@cocotb.test()
async def test_encodings_that_stop(dut):
    """HALT (with every value of its ignored bits) stops the engine on its own PC. WAIT 1 on an input
    that is always 0 holds it. Neither starts the next instruction."""
    r, b = random.Random("tock-stop"), Bench(dut)
    await b.start()
    for i in range(0, 4 if GATES else len(SPECIAL), 2):
        writes, pair = [], (SPECIAL + SPECIAL[:1])[i:i + 2]
        for e, enc in enumerate(pair):
            nop = word(0b111_100_000000, 0)
            # the marker SET PINS after it must never run
            for k, w in enumerate([nop, word(enc, r.randrange(16)), 0b110 << 13 | 31]):
                writes.append((IMEM_BASE[e] + k, w))
        await begin(b, writes)
        b.write(CTRL, 3)
        pcs = []
        for _ in range(400):
            b.uio = r.getrandbits(8)
            await b.tick()
        for e in (0, 1):
            b.read(ENG_BASE[e] + R_PC, pcs.append)
            b.read(ENG_BASE[e] + R_FSTAT, lambda got: None)
        while not b.host_idle or len(pcs) < 2:
            await b.tick()
        assert pcs == [1, 1]
        for g, enc in zip(b.iss.eng, pair):
            assert (g.halted, g.run) == ((True, False) if halts(enc) else (False, True))

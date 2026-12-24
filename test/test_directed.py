"""Directed tests: fault slot (isa.md 4b) and same-clock rules (isa.md 6.3).

Every test runs in lockstep (the ISS is compared every clk) and also states the expected result.
Same-clock cases sweep the start of the host frame over SWEEP consecutive clocks and assert that the
coincidence really happened. It is detected in the ISS, which the lockstep holds equal to the RTL.

Gate level (GATES=yes): a netlist has no internal names and the lockstep compares pins only. state() then
returns the ISS value, so those asserts say nothing about the chip by themselves; confirm() reads the
registers the host port exposes and compares them with the ISS. PINVAL, OSR, the shift counters and the fault
slot's hold and active flags cannot be read and are checked at RTL only.
"""
import cocotb

from bench import GATES, Bench, Mismatch  # noqa: F401
from test_lockstep import run_seed
import test_lockstep
from tock_asm import assemble
from tock_iss import (ENG_BASE, IMEM_BASE, A_CTRL, A_ERR, A_STATUS, F_FLIP, F_LATE, F_MUTE, F_STOP, R_FAULT_AT,
                      R_FAULT_CTL, R_FAULT_STAT, R_FIFO, R_FSTAT, R_OUT_BASE, R_OUT_COUNT, R_OWN, R_PC, R_SET_BASE,
                      R_SET_COUNT, R_SHIFTCTRL, R_SIDE, R_WRAP, R_X)
from tock_trace import snapshot, unpack

E0 = ENG_BASE[0]
SWEEP = 60
ILLEGAL_WORD = 0xE140                    # SYS sub 5, reserved
ERR_ILL0, ERR_OVF0 = 1 << 0, 1 << 2


def words(src):
    return assemble(src)["words"]


def setup(prog, regs=(), fault=None, side_count=0, wrap=None):
    """(addr, data) writes for E0: program, pins on uo_out[0..], optional fault."""
    w = [(IMEM_BASE[0] + i, x) for i, x in enumerate(prog)]
    bottom, top = wrap or (0, len(prog) - 1)
    w += [(E0 + R_WRAP, top << 6 | bottom), (E0 + R_OWN, 0x7F00),
          (E0 + R_SET_BASE, 8), (E0 + R_SET_COUNT, 1), (E0 + R_OUT_BASE, 8), (E0 + R_OUT_COUNT, 1),
          (E0 + R_SIDE, side_count << 4 | 9)]
    w += [(E0 + r, v) for r, v in regs]
    if fault:
        pc, skip, kind, arg = fault
        w += [(E0 + R_FAULT_AT, skip << 8 | pc), (E0 + R_FAULT_CTL, arg << 8 | 0x80 | kind)]
    return w


class Run:
    """One lockstep run: load while stopped, then start E0 over SPI."""

    def __init__(self, bench):
        self.b = bench

    async def begin(self, writes):
        await self.b.reset()
        await self.b.load(writes)
        self.b.lockstep(writes)
        self.log = []                    # per clk: dict(ev, exec, fired, halted_before)
        chip, step, done_words = self.b.iss, self.b.iss.step, []
        chip.eng[0].on_exec = lambda g, w, first, done, new_pc: done_words.append(w)

        def logged(ev=None):
            g = chip.eng[0]
            before = (g.f_fired, len(g.rxf), len(g.txf), g.halted)
            done_words.clear()
            out = step(ev)
            self.log.append(dict(ev=ev, words=list(done_words), fired_now=g.f_fired and not before[0],
                                 rx=before[1], tx=before[2], halted_now=g.halted and not before[3],
                                 post=(int(g.run), int(g.halted), int(g.f_fired)), pinval=g.pinval))
            return out
        chip.step = logged
        self.b.write(A_CTRL, 1)
        await self.idle()

    async def ticks(self, n):
        for _ in range(n):
            await self.b.tick()

    async def idle(self):
        while not self.b.host_idle:
            await self.b.tick()

    async def read(self, addr):
        """Read over SPI and check the value against the ISS."""
        got = []
        n = len(self.b.iss_reads)
        self.b.read(addr, got.append)
        await self.idle()
        await self.ticks(2)
        want = next(v for a, v in self.b.iss_reads[n:] if a == addr)
        assert got == [want], f"read {addr:02x}: rtl={got} iss={want:04x}"
        return got[0]

    async def confirm(self):
        """Gate level only: check what the host can read against the ISS, at the current point of the run."""
        if GATES:
            for addr in (A_STATUS, A_ERR, E0 + R_PC, E0 + R_X, E0 + R_FSTAT, E0 + R_FAULT_AT, E0 + R_FAULT_CTL,
                         E0 + R_FAULT_STAT):
                await self.read(addr)

    def state(self, name):
        if GATES:
            return snapshot(self.b.iss)[name]
        return unpack(self.b.dut.tap_state.value.to_unsigned())[name]


async def new_run(dut):
    b = Bench(dut)
    await b.start()
    return Run(b)


async def sweep(dut, writes, access, hit, check, tail=40):
    """For each start offset: run, make the host access, call check(run, coincided). Returns hit count."""
    r, hits = await new_run(dut), 0
    for offset in range(SWEEP):
        await r.begin(writes)
        await r.ticks(offset)
        got = []
        if access[0] == "write":
            r.b.write(access[1], access[2])
        else:
            r.b.read(access[1], got.append)
        await r.idle()
        await r.ticks(tail)
        coincided = [i for i, c in enumerate(r.log) if hit(r.log, i)]
        hits += bool(coincided)
        if got:
            want = next(v for a, v in r.b.iss_reads if a == access[1])
            assert got == [want], f"offset {offset}: read rtl={got} iss={want:04x}"
        await check(r, bool(coincided))
        await r.confirm()
    assert hits >= 1, "the coincidence never happened: move the event or widen the sweep"
    dut._log.info(f"coincidence hit at {hits} of {SWEEP} offsets")
    return hits


def ev_is(c, is_write, addr):
    return c["ev"] is not None and c["ev"][0] == is_write and c["ev"][1] == addr


def did(c, mnemonic):
    return any(w in c["words"] for w in words(mnemonic))


# an event that happens once, about 176 clks after the engine starts
LATER = "nop [15]\n" * 11


# ------------------------------------------------ fault slot: the required tests ----
@cocotb.test()
async def test_fault_disarmed_lockstep(dut):
    """Item 1: random programs with the slot never touched (test_lockstep covers armed)."""
    b = Bench(dut)
    await b.start()
    test_lockstep.EXCLUDE.append("fault")
    try:
        for seed in range(5):
            await run_seed(b, 1000 + seed)
    finally:
        test_lockstep.EXCLUDE.remove("fault")


@cocotb.test()
async def test_flip_leaves_side_set(dut):
    """Item 2: set pins,1 side 1 with FLIP: the set pin reads 0, the side-set pin stays 1."""
    r = await new_run(dut)
    await r.begin(setup(words(".side_set 1\nset pins, 1 side 1\nhalt side 1"), fault=(0, 0, F_FLIP, 0),
                        side_count=1))
    await r.ticks(8)
    assert r.state("e0.pinval") == 1 << 9 and r.state("e0.f_fired") == 1
    await r.confirm()


@cocotb.test()
@cocotb.parametrize(kind=[F_FLIP, F_MUTE])
async def test_fault_survives_autopull_stall(dut, kind):
    """Item 3: OUT stalls on autopull, data arrives much later, the write is still faulted."""
    r = await new_run(dut)
    await r.begin(setup(words("out pins, 1\nhalt"), [(R_SHIFTCTRL, 0b1010)], (0, 0, kind, 0)))
    await r.ticks(100)
    assert r.state("e0.f_active") == 1 and r.state("e0.pinval") == 0
    r.b.write(E0 + R_FIFO, 0 if kind == F_FLIP else 1)
    await r.idle()
    await r.ticks(8)
    assert r.state("e0.pinval") == (1 << 8 if kind == F_FLIP else 0)
    assert r.state("e0.f_active") == 0 and r.state("e0.osr_cnt") == 1
    await r.confirm()


@cocotb.test()
@cocotb.parametrize(skip=[0, 1, 255])
async def test_skip_values(dut, skip):
    """Item 4: jmp x--,0 counts its own runs; STOP lets exactly `skip` of them through."""
    r = await new_run(dut)
    await r.begin(setup(words("jmp x--, 0"), fault=(0, skip, F_STOP, 0)))
    await r.ticks(400)
    assert r.state("e0.run") == 0 and r.state("e0.x") == (-skip) & 0xFFFF and r.state("e0.f_skip") == 0
    await r.confirm()


@cocotb.test()
async def test_late_values(dut):
    """Item 4: LATE with ARG 0, 1, 255 delays the pin write by exactly ARG clks."""
    r, seen = await new_run(dut), {}
    for arg in (0, 1, 255):
        await r.begin(setup(words("set pins, 1\nhalt"), fault=(0, 0, F_LATE, arg)))
        await r.ticks(300)
        run_at = next(i for i, c in enumerate(r.log) if ev_is(c, 1, A_CTRL))
        seen[arg] = next(i for i, c in enumerate(r.log) if c["pinval"]) - run_at
        assert r.state("e0.f_hold") == 0 and r.state("e0.f_arg") == 0
        await r.confirm()
    assert (seen[1] - seen[0], seen[255] - seen[0]) == (1, 255), seen


@cocotb.test()
async def test_stop_then_run(dut):
    """Item 5: the stopped instruction runs once, correctly, when RUN is set again."""
    r = await new_run(dut)
    await r.begin(setup(words("in null, 1\nhalt"), fault=(0, 0, F_STOP, 0)))
    await r.ticks(20)
    assert (r.state("e0.run"), r.state("e0.pc"), r.state("e0.isr_cnt")) == (0, 0, 0)
    r.b.write(A_CTRL, 1)
    await r.idle()
    await r.ticks(20)
    assert (r.state("e0.halted"), r.state("e0.pc"), r.state("e0.isr_cnt")) == (1, 1, 1)
    await r.confirm()


@cocotb.test()
async def test_fault_on_wait_halt_wraptop(dut):
    """Item 6."""
    r = await new_run(dut)
    await r.begin(setup(words("wait 1 gpio 0\nhalt"), fault=(0, 0, F_STOP, 0)))
    await r.ticks(20)
    assert (r.state("e0.run"), r.state("e0.pc"), r.state("e0.halted")) == (0, 0, 0)

    await r.confirm()
    await r.begin(setup(words("halt"), fault=(0, 0, F_LATE, 200)))
    await r.ticks(20)
    assert r.state("e0.halted") == 0 and r.state("e0.f_hold") == 1
    await r.ticks(250)
    assert r.state("e0.halted") == 1

    # wrap top = pc 1 (set pins,0); muted on its first pass only
    await r.confirm()
    await r.begin(setup(words("set pins, 1 [3]\nset pins, 0"), fault=(1, 0, F_MUTE, 0)))
    seen = []
    for _ in range(30):
        await r.ticks(1)
        seen.append(r.state("e0.pinval") >> 8 & 1)
    assert r.state("e0.f_fired") == 1 and 0 in seen[seen.index(1):], "second pass must clear the pin"
    await r.confirm()


# ------------------------------------------------------ same-clock rules (6.3) ----
@cocotb.test()
async def test_halt_vs_ctrl_run(dut):
    async def check(r, hit):
        if hit:                                   # that clk ends RUN 1, HALTED 0 (PC is still on halt, so it halts again)
            c = next(c for c in r.log if ev_is(c, 1, A_CTRL) and did(c, "halt"))
            assert c["post"][:2] == (1, 0)
    await sweep(dut, setup(words(LATER + "halt"), wrap=(0, 11)), ("write", A_CTRL, 1),
                lambda log, i: ev_is(log[i], 1, A_CTRL) and i and did(log[i], "halt"), check, tail=4)


@cocotb.test()
async def test_stop_vs_ctrl_run(dut):
    async def check(r, hit):
        if hit:
            c = next(c for c in r.log if ev_is(c, 1, A_CTRL) and c["fired_now"])
            assert c["post"] == (1, 0, 1)
    await sweep(dut, setup(words(LATER + "nop\nhalt"), fault=(11, 0, F_STOP, 0)), ("write", A_CTRL, 1),
                lambda log, i: ev_is(log[i], 1, A_CTRL) and log[i]["fired_now"], check, tail=4)


@cocotb.test()
async def test_err_w1c_vs_new_illegal(dut):
    async def check(r, hit):
        if hit:
            assert r.state("err") & ERR_ILL0
    await sweep(dut, setup(words(LATER) + [ILLEGAL_WORD] + words("halt")), ("write", A_ERR, 0xFF),
                lambda log, i: ev_is(log[i], 1, A_ERR) and ILLEGAL_WORD in log[i]["words"], check)


@cocotb.test()
async def test_err_w1c_vs_repeated_illegal(dut):
    """The bit is already set and is raised again in the W1C clock."""
    async def check(r, hit):
        if hit:
            clk = next(i for i, c in enumerate(r.log) if ev_is(c, 1, A_ERR))
            assert ILLEGAL_WORD | 15 << 9 in r.log[clk]["words"] and r.b.iss.err & ERR_ILL0
            assert r.state("err") & ERR_ILL0
    await sweep(dut, setup([ILLEGAL_WORD | 15 << 9]), ("write", A_ERR, 0xFF),
                lambda log, i: ev_is(log[i], 1, A_ERR) and ILLEGAL_WORD | 15 << 9 in log[i]["words"], check, tail=2)


@cocotb.test()
async def test_err_w1c_vs_new_rx_ovf(dut):
    async def check(r, hit):
        if hit:
            assert r.state("err") & ERR_OVF0
    prog = words("push noblock\n" * 4 + LATER + "push noblock\nhalt")
    await sweep(dut, setup(prog), ("write", A_ERR, 0xFF),
                lambda log, i: ev_is(log[i], 1, A_ERR) and log[i]["rx"] == 4 and did(log[i], "push noblock"), check)


@cocotb.test()
async def test_tx_push_vs_pop_when_full(dut):
    async def check(r, hit):
        if hit:                                   # push dropped, pop happens
            assert r.state("e0.tx_level") == 3
    prog = words(LATER + "pull block\nhalt")
    writes = setup(prog) + [(E0 + R_FIFO, v) for v in (1, 2, 3, 4)]
    await sweep(dut, writes, ("write", E0 + R_FIFO, 99),
                lambda log, i: ev_is(log[i], 1, E0) and log[i]["tx"] == 4 and did(log[i], "pull block"), check)


@cocotb.test()
async def test_tx_push_vs_pull_when_empty(dut):
    async def check(r, hit):
        if hit:                                   # the engine saw empty (OSR <- X = 0); the word stays queued
            assert r.state("e0.tx_level") == 1 and r.state("e0.osr") == 0
    await sweep(dut, setup(words(LATER + "pull noblock\nhalt")), ("write", E0 + R_FIFO, 99),
                lambda log, i: ev_is(log[i], 1, E0) and log[i]["tx"] == 0 and did(log[i], "pull noblock"), check)


@cocotb.test()
async def test_rx_pop_vs_push_when_full(dut):
    async def check(r, hit):
        if hit:                                   # the fifth word is dropped, the host takes one
            assert r.state("e0.rx_level") == 3 and r.state("err") & ERR_OVF0
    prog = words("push noblock\n" * 4 + LATER + "push noblock\nhalt")
    await sweep(dut, setup(prog), ("read", E0 + R_FIFO),
                lambda log, i: ev_is(log[i], 0, E0) and log[i]["rx"] == 4 and did(log[i], "push noblock"), check)


@cocotb.test()
async def test_rx_pop_vs_push_when_empty(dut):
    async def check(r, hit):
        if hit:                                   # the host saw empty; the pushed word stays
            assert r.state("e0.rx_level") == 1
    await sweep(dut, setup(words(LATER + "push noblock\nhalt")), ("read", E0 + R_FIFO),
                lambda log, i: ev_is(log[i], 0, E0) and log[i]["rx"] == 0 and did(log[i], "push noblock"), check)


@cocotb.test()
async def test_imem_write_right_after_stop(dut):
    """Item 5 of the request: write lands in the clk after HALT, is accepted and reads back."""
    target = IMEM_BASE[0] + 20

    async def check(r, hit):
        if hit:
            assert await r.read(target) == 0xBEEF and not r.state("err") & 1 << 5
    writes = setup(words(LATER + "halt")) + [(target + 1, 0)]       # the read below also prefetches target + 1
    await sweep(dut, writes, ("write", target, 0xBEEF),
                lambda log, i: ev_is(log[i], 1, target) and i > 0 and log[i - 1]["halted_now"], check, tail=4)

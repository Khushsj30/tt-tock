"""Clock-by-clock cocotb bench shared by the lockstep and protocol tests.

One loop owns every input pin. Per clk: inputs change just after the rising edge,
outputs and taps are read at the falling edge, mid-cycle.
"""
import os
import sys
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for d in ("tools", "examples"):
    sys.path.insert(0, os.path.join(ROOT, d))
from host_port import READ_HALF, WRITE_HALF, HostPortModel, frame_bits, frame_pins  # noqa: E402
from tock_iss import Chip  # noqa: E402
from tock_trace import NAMES, PIN_COLUMNS, pack, snapshot, unpack  # noqa: E402

CLK_PS = 16666                       # 60 MHz
GATES = os.environ.get("GATES") == "yes"
PINS_ONLY = [n for n, _, _ in PIN_COLUMNS]


class Mismatch(AssertionError):
    pass


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.iss = None              # set by lockstep(): compared every clk
        self.cycle = 0
        self.ui_hi = self.uio = 0    # engine input pins: ui_in[7:3] (as a ui_in value), uio_in
        self.spi = deque()           # pending frames: (pin iterator, reply list, callback)
        self.active = None
        self.pads = (0, 0, 0)        # uo_out, uio_out, uio_oe seen in the last clk

    async def start(self):
        cocotb.start_soon(Clock(self.dut.clk, CLK_PS, unit="ps").start())
        await self.reset()

    async def reset(self):
        d = self.dut
        self.iss, self.active = None, None
        self.spi.clear()
        self.ui_hi = self.uio = 0
        await RisingEdge(d.clk)
        d.ena.value, d.rst_n.value, d.ui_in.value, d.uio_in.value = 1, 0, 0b100, 0
        await ClockCycles(d.clk, 5)
        d.rst_n.value = 1
        self.cycle = 0

    # -- host accesses -----------------------------------------------------
    def write(self, addr, *words):
        """Queue a register write (burst if several words)."""
        self.spi.append((frame_pins(frame_bits(1, addr, words), WRITE_HALF), None, None))

    def read(self, addr, callback):
        """Queue a register read; callback(value) when it is done."""
        self.spi.append((frame_pins(frame_bits(0, addr, 1), READ_HALF), [], callback))

    async def load(self, writes):
        """Send setup writes with the engines stopped, without stepping per clk.
        Consecutive addresses go out as one burst."""
        frames = []
        for a, v in writes:
            if frames and frames[-1][0] + len(frames[-1][1]) == a:
                frames[-1][1].append(v)
            else:
                frames.append((a, [v]))
        for a, words in frames:
            last, run = None, 0
            for sck, mosi, csn, _ in frame_pins(frame_bits(1, a, words), WRITE_HALF):
                pins = sck | mosi << 1 | csn << 2
                if pins != last:
                    if run:
                        await ClockCycles(self.dut.clk, run)
                    self.dut.ui_in.value, last, run = self.ui_hi | pins, pins, 0
                run += 1
            await ClockCycles(self.dut.clk, run + 8)

    def _next_spi(self):
        if self.active is None and self.spi:
            self.active = self.spi.popleft()
        if self.active is None:
            return 0, 0, 1, False
        try:
            return next(self.active[0])
        except StopIteration:
            _, bits, cb = self.active
            self.active = None
            if cb:
                cb(int("".join(map(str, bits[16:])), 2))
            return 0, 0, 1, False

    @property
    def host_idle(self):
        return self.active is None and not self.spi

    # -- one clk -------------------------------------------------------------
    async def tick(self):
        """Run one clk. Set self.ui_hi / self.uio first."""
        d = self.dut
        await RisingEdge(d.clk)
        sck, mosi, csn, sample = self._next_spi()
        ui = self.ui_hi & 0xF8 | sck | mosi << 1 | csn << 2
        d.ui_in.value, d.uio_in.value = ui, self.uio
        await FallingEdge(d.clk)
        uo = d.uo_out.value.to_unsigned()
        self.pads = (uo & 0x7F, d.uio_out.value.to_unsigned(), d.uio_oe.value.to_unsigned())
        if sample:
            self.active[1] is not None and self.active[1].append(uo >> 7)
        if self.iss:
            self._compare()
            self.iss.ui_in, self.iss.uio_in = ui, self.uio
            ev = self.port.step(sck, mosi, csn)
            self.iss.step(ev)
            if ev and not ev[0]:
                self.iss_reads.append((ev[1], self.iss.host_rdata))
        self.cycle += 1

    # -- lockstep ------------------------------------------------------------
    def lockstep(self, writes):
        """Start comparing with a fresh ISS that has had the same setup writes."""
        self.iss, self.port, self.iss_reads = Chip(), HostPortModel(), []
        for a, v in writes:
            self.iss.write(a, v)
        # the input pins were quiet during load(), so the synchronizers hold the pad levels
        self.iss.ui_in, self.iss.uio_in = self.ui_hi, self.uio
        self.iss.sync1 = self.iss.sync2 = self.iss._i_space()

    def _compare(self):
        want = snapshot(self.iss)
        if GATES:                                    # no internal names in a netlist
            got = dict(zip(PINS_ONLY, self.pads))
            bad = [n for n in PINS_ONLY if got[n] != want[n]]
        else:
            raw = self.dut.tap_state.value
            if raw.is_resolvable and raw.to_unsigned() == pack(want):
                return
            if not raw.is_resolvable:
                raise Mismatch(f"clk {self.cycle}: X or Z in tap_state: {raw}")
            got = unpack(raw.to_unsigned())
            bad = [n for n in NAMES if got[n] != want[n]]
        if bad:
            words = " ".join(f"E{e.idx} pc={e.pc} word={e.imem[e.pc]:04x}" for e in self.iss.eng)
            raise Mismatch(f"clk {self.cycle}: " + ", ".join(
                f"{n} rtl={got[n]:x} iss={want[n]:x}" for n in bad) + f"  [{words}]")

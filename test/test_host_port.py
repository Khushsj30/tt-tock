"""Host SPI port with a host clock that is not related to clk, and frames cut short.

The lockstep bench changes pins in step with clk. A real host does not, so here SCK runs
from its own timer with a period that is no multiple of the clk period, and each frame
starts at a random phase. (Simulation cannot show metastability; it does show wrong
assumptions about how many clocks a level is seen for.)
"""
import random

import cocotb
from cocotb.triggers import ClockCycles, Timer

from bench import CLK_PS, Bench
from host_port import frame_bits

T_LO = 0x2E                     # E0 register with 16 plain read/write bits
ID = 0x04


async def frame(dut, bits, half_ps, sample=False):
    """Send bits with an SCK half period in ps. Returns the sampled MISO bits."""
    def pins(sck, mosi, csn):
        dut.ui_in.value = sck | mosi << 1 | csn << 2
    got = []
    pins(0, bits[0], 0)
    for b in bits:
        pins(0, b, 0)
        await Timer(half_ps, unit="ps")
        if sample:
            got.append(int(dut.uo_out.value) >> 7)
        pins(1, b, 0)
        await Timer(half_ps, unit="ps")
    pins(0, 0, 0)
    await Timer(half_ps, unit="ps")
    pins(0, 0, 1)
    await Timer(4 * CLK_PS, unit="ps")
    return got


async def write(dut, addr, *words, clks=2.03):
    await frame(dut, frame_bits(1, addr, words), int(clks * CLK_PS))


async def read(dut, addr, clks=4.03):
    bits = await frame(dut, frame_bits(0, addr, 1), int(clks * CLK_PS), sample=True)
    return int("".join(map(str, bits[16:])), 2)


@cocotb.test()
async def test_unrelated_host_clock(dut):
    """Writes just under clk/4 and reads just under clk/8, at random phases."""
    await Bench(dut).start()
    rng = random.Random(1)
    for _ in range(60):
        v = rng.getrandbits(16)
        await Timer(rng.randrange(1, CLK_PS), unit="ps")
        await write(dut, T_LO, v, clks=rng.uniform(2.01, 3.5))
        await Timer(rng.randrange(1, CLK_PS), unit="ps")
        assert await read(dut, T_LO, clks=rng.uniform(4.01, 6.5)) == v
    assert await read(dut, ID) == 0x70C0


@cocotb.test()
async def test_cut_frames(dut):
    """CSn high in the middle of a word drops that word only, and the next frame is clean."""
    await Bench(dut).start()
    await write(dut, T_LO, 0x1234, 0x5678)               # T_LO, T_MID
    for n in range(1, 48):                               # cut a 2-word burst after n bits
        await write(dut, T_LO, 0x1234, 0x5678)
        await frame(dut, frame_bits(1, T_LO, (0xAAAA, 0xBBBB))[:n], 2 * CLK_PS)
        assert await read(dut, T_LO) == (0xAAAA if n >= 32 else 0x1234), n
        assert await read(dut, T_LO + 1) == 0x5678, n


@cocotb.test()
async def test_deselected_clock(dut):
    """SCK activity with CSn high (another chip's traffic) does nothing."""
    await Bench(dut).start()
    await write(dut, T_LO, 0x0F0F)
    for b in frame_bits(1, T_LO, (0xFFFF,)):
        for sck in (0, 1):
            dut.ui_in.value = sck | b << 1 | 1 << 2
            await Timer(2 * CLK_PS, unit="ps")
    dut.ui_in.value = 4
    await ClockCycles(dut.clk, 5)
    assert await read(dut, T_LO) == 0x0F0F

"""Does the bench itself work? Run with `make MOCK=yes`. No RTL involved.

The mock and the reference are the same ISS, so a pass says nothing about the design.
It shows that the SPI loader, the access timing, the comparison and the protocol
tests run, and that a single wrong state bit is caught.
"""
import cocotb

import test_chip_protocols as T
from bench import Bench, Mismatch
from mock.iss_dut import MockChip
from test_lockstep import run_seed


async def bench_with(dut, fault=None):
    task = cocotb.start_soon(MockChip(dut, fault).run())
    b = Bench(dut)
    await b.start()
    return b, task


@cocotb.test()
async def test_lockstep_clean(dut):
    b, _ = await bench_with(dut)
    for seed in range(20):
        await run_seed(b, seed)


@cocotb.test()
@cocotb.parametrize(col=["x", "pinval", "osr_cnt"])
async def test_lockstep_catches_one_flipped_bit(dut, col):
    hit = []

    def fault(chip, cycle):
        if chip.eng[1].run and not hit:
            hit.append(cycle)
        if hit and cycle == hit[0] + 100:
            setattr(chip.eng[1], col, getattr(chip.eng[1], col) ^ 1)

    b, _ = await bench_with(dut, fault)
    try:
        await run_seed(b, 3)
    except Mismatch as e:
        assert f"e1.{col}" in str(e), e
        dut._log.info(f"caught as expected: {e}")
    else:
        raise AssertionError("the flipped bit was not caught")


@cocotb.test()
async def test_protocol_tests_run(dut):
    cocotb.start_soon(MockChip(dut).run())
    await T.uart_tx(dut, 115200, [0x55, 0xA3])
    await T.uart_rx(dut, 115200, [0x55, 0xA3])
    for mode in range(4):
        await T.spi(dut, mode, 3)
    await T.i2c(dut, 400e3, 0)
    await T.i2c(dut, 400e3, 700)

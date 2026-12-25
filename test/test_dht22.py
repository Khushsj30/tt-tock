"""Layer 11: the DHT22 program against dht22_model.py, on the RTL or the netlist.

The program is written only after the rtl-freeze tag (decisions D6). Until examples/dht22.tasm exists,
every test here is skipped. Writing the program then means filling in read_sensor() below; the model and
the checks stay as they are.
"""
import os

import cocotb

import bench as B
from dht22_model import Dht22, frame

PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples", "dht22.tasm")
MISSING = not os.path.exists(PROGRAM)
CLK = 1e12 / B.CLK_PS
PIN = 4                      # uio[4]; open drain, external pull-up


async def tick(b, sensor):
    """One clk with the sensor on the line."""
    out, oe = b.pads[1], b.pads[2]
    line = sensor.step(bool(oe >> PIN & 1) and not out >> PIN & 1)
    b.uio = line << PIN
    await b.tick()


async def read_sensor(b, sensor):
    """To be written with the program: load it over SPI, start one read, tick(b, sensor) until it is done,
    and return the five bytes received (or None if the host concludes the sensor did not answer)."""
    raise NotImplementedError("write together with examples/dht22.tasm, after rtl-freeze")


async def one_read(dut, **kw):
    b = B.Bench(dut)
    await b.start()
    sensor = Dht22(CLK, **kw)
    return await read_sensor(b, sensor), sensor


@cocotb.test(skip=MISSING)
async def test_reads_at_every_timing_corner(dut):
    for corner in (0, 1, 2):
        got, sensor = await one_read(dut, corner=corner)
        assert got == frame(65.2, -10.1) and not sensor.errors, (corner, got, sensor.errors)


@cocotb.test(skip=MISSING)
async def test_bad_checksum_is_visible_to_the_host(dut):
    got, sensor = await one_read(dut, fault="checksum")
    assert got is not None and sum(got[:4]) & 0xFF != got[4]


@cocotb.test(skip=MISSING)
async def test_silent_or_dead_sensor_does_not_hang(dut):
    for fault in ("silent", ("dies", 17)):
        got, sensor = await one_read(dut, fault=fault)
        assert got is None, fault

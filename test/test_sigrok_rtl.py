"""Layer 5 on the RTL: record the pads while the example programs run, then let
sigrok's own protocol decoders read the waveform. Skips without sigrok-cli.

    COCOTB_TEST_MODULES=test_sigrok_rtl make WAVES=no
"""
import re
import shutil
import subprocess
import tempfile

import cocotb

import bench as B
import test_chip_protocols as C
import test_targets as T
import test_usb as U
from tock_vcd import write_vcd

SIGROK = shutil.which("sigrok-cli")
CLK = 1e12 / B.CLK_PS


def record():
    """Make every Bench.tick also store (pads, uio). Returns the list and an undo."""
    rows, plain = [], B.Bench.tick

    async def tick(self):
        await plain(self)
        rows.append((self.pads, self.uio))

    B.Bench.tick = tick
    return rows, lambda: setattr(B.Bench, "tick", plain)


def decode(signals, decoder, ann):
    with tempfile.TemporaryDirectory() as tmp:
        vcd = f"{tmp}/t.vcd"
        write_vcd(vcd, CLK, signals)
        r = subprocess.run([SIGROK, "-I", "vcd", "-i", vcd, "-P", decoder, "-A", ann],
                           capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return [re.sub(r"^\w+-\d+: ", "", x) for x in r.stdout.splitlines()]


def last_hex(lines):
    return [int(x.split()[-1], 16) for x in lines]


async def run(coroutine):
    rows, undo = record()
    try:
        await coroutine
    finally:
        undo()
    return rows


@cocotb.test(skip=not SIGROK)
async def test_uart_tx_decodes(dut):
    data = [0x55, 0xA3, 0x00, 0xFF]
    rows = await run(C.uart_tx(dut, 115200, data))
    line = [pads[0] >> 4 & 1 for pads, _ in rows[1000:]]        # idle level is driven by now
    got = decode({"tx": line}, "uart:rx=tx:baudrate=115200:format=hex", "uart=rx-data")
    assert last_hex(got) == data, got


@cocotb.test(skip=not SIGROK)
@cocotb.parametrize(mode=[0, 1, 2, 3])
async def test_spi_decodes(dut, mode):
    tx, miso = [0x9F, 0x00, 0xFF, 0x5A, 0xC3], [0x12, 0xEF, 0x40, 0x18, 0x12]
    rows = await run(C.spi(dut, mode, 15))
    pull = 1 | (mode >> 1) << 3
    pins = [out & oe | pull & ~oe for (_, out, oe), _ in rows]
    signals = {"cs": [p & 1 for p in pins], "mosi": [p >> 1 & 1 for p in pins],
               "miso": [uio >> 2 & 1 for _, uio in rows], "sck": [p >> 3 & 1 for p in pins]}
    dec = f"spi:clk=sck:mosi=mosi:miso=miso:cs=cs:cpol={mode >> 1}:cpha={mode & 1}"
    for ann, want in (("mosi-data", tx), ("miso-data", miso)):
        got = decode(signals, dec, f"spi={ann}")
        assert last_hex(got) == want, got


@cocotb.test(skip=not SIGROK)
@cocotb.parametrize(bus_hz=[100e3, 400e3])
async def test_i2c_decodes(dut, bus_hz):
    rows = await run(C.i2c(dut, bus_hz, 0))
    signals = {"scl": [uio >> 2 & 1 for _, uio in rows], "sda": [uio >> 3 & 1 for _, uio in rows]}
    got = decode(signals, "i2c:scl=scl:sda=sda:address_format=unshifted", "i2c")
    data = [int(x.split()[-1], 16) for x in got if x.startswith(("Data", "Address"))]
    assert data == [0xA0, 0x10, 0xDE, 0xA0, 0x10, 0xA1, 0xDE, 0x81, 0x42], got


@cocotb.test(skip=not SIGROK)
async def test_i2c_target_decodes(dut):
    """TOCK as the I2C device: sigrok reads the bus, ACKs, STOPs and repeated START included."""
    transfers = [[("W", T.ADDR, [0x10, 0xDE]), ("R", T.ADDR, 2)], [("W", 0x11, [])]]
    _, _, rows = await T.i2c(dut, transfers, [0x81, 0x7E], 400e3)
    got = decode({"scl": [r[0] for r in rows], "sda": [r[1] for r in rows]},
                 "i2c:scl=scl:sda=sda:address_format=unshifted", "i2c=addr-data")
    data = [int(x.split()[-1], 16) for x in got if x.startswith(("Data", "Address"))]
    marks = [x for x in got if x in ("Start", "Start repeat", "Stop", "ACK", "NACK")]
    assert data == [T.W, 0x10, 0xDE, T.R, 0x81, 0x7E, 0x22], got
    assert marks == ["Start", "ACK", "ACK", "ACK", "Start repeat", "ACK", "ACK", "NACK", "Stop",
                     "Start", "NACK", "Stop"], got


@cocotb.test(skip=not SIGROK)
async def test_usb_decodes(dut):
    """Low-speed USB transmit: sigrok finds the packets, removes the stuffed bits, checks the CRCs."""
    rows = await run(U.send(dut, U.PACKETS[:4], engines=1))
    lines = [uio >> 4 & 3 for _, uio in rows]
    got = decode({"dp": [x & 1 for x in lines], "dm": [x >> 1 for x in lines]},
                 "usb_signalling:dp=dp:dm=dm:signalling=low-speed,usb_packet", "usb_packet")
    assert [x for x in got if x.startswith(("SETUP ", "DATA", "ACK"))] == [
        "SETUP ADDR 0 EP 0", "DATA0 [ 80 06 00 01 00 00 12 00 ]", "ACK", "DATA1 [ FF FF FF FF ]"], got
    assert not any("rror" in x for x in got), got

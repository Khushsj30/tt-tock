"""Layer 4 on the ISS: each example program against a device model that sees only pins,
and (layer 5) against sigrok's decoders when sigrok-cli is installed.
Run: python3 -m pytest tools/tests/test_protocols.py -q
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
for d in ("tools", "examples", "test"):
    sys.path.insert(0, os.path.join(ROOT, d))
import protocols as P  # noqa: E402
from protocol_models import (UartSender, UartMonitor, SpiTarget, OpenDrainLine, I2cTarget,  # noqa: E402
                             I2cTimingChecker)
from tock_iss import Chip  # noqa: E402
from tock_vcd import write_vcd  # noqa: E402

CLK = 60e6
SIGROK = shutil.which("sigrok-cli")
needs_sigrok = pytest.mark.skipif(not SIGROK, reason="sigrok-cli not installed")


class Host:
    """Keeps the TX FIFO fed and the RX FIFO drained, like a polling MCU."""

    def __init__(self, chip, e=0, words=()):
        self.chip, self.base, self.todo, self.got = chip, P.ENG[e], list(words), []

    def step(self):
        st = self.chip.peek(self.base + P.FSTAT)
        if self.todo and st & 7 < 4:
            self.chip.write(self.base + P.FIFO, self.todo.pop(0))
        if st >> 3:
            self.got.append(self.chip.read(self.base + P.FIFO))


def sigrok(tmp_path, signals, decoder, ann):
    vcd = str(tmp_path / "t.vcd")
    write_vcd(vcd, CLK, signals)
    r = subprocess.run([SIGROK, "-I", "vcd", "-i", vcd, "-P", decoder, "-A", ann],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


# ---------------------------------------------------------------- UART ----
def uart_rx(items, baud=115200, rate_error=0.0, phase=0.0, drain=True):
    """Feed a UART waveform to the RX program; return (bytes, chip)."""
    chip = Chip()
    P.setup_uart_rx(chip.write, 0, CLK, baud)
    chip.ui_in = 1 << 3
    chip.write(P.CTRL, 1)
    bit = CLK / (baud * (1 + rate_error))
    tx, host = UartSender(items, bit, 2 * bit + phase), Host(chip)
    for _ in range(int(tx.end + 3 * bit)):
        chip.ui_in = tx.step() << 3
        chip.step()
        if drain:
            host.step()
    return [w >> 8 for w in host.got], chip


@pytest.mark.parametrize("baud", [9600, 115200, 1_000_000])
def test_uart_rx_bytes(baud):
    data = [0x55, 0xA3, 0x00, 0xFF, 0x80, 0x01]
    got, chip = uart_rx(data, baud)
    assert got == data
    assert chip.peek(P.ERR) == 0 and chip.peek(P.FLAGS) == 0


@pytest.mark.parametrize("err", [-0.035, -0.02, 0.02, 0.035])
def test_uart_rx_baud_tolerance(err):
    """Back-to-back bytes, sender off by err, at 8 phases of the edge within a tick."""
    data = [0x00, 0xFF, 0x55, 0xAA, 0x80, 0x01, 0x7F, 0xFE]
    for k in range(8):
        assert uart_rx(data, rate_error=err, phase=k * 65.1 / 8)[0] == data


def test_uart_rx_framing_error_then_recovers():
    got, chip = uart_rx([0x41, (0x42, {"stop": 0, "gap": 2}), 0x43])
    assert got == [0x41, 0x43]
    assert chip.peek(P.FLAGS) == 1


def test_uart_rx_ignores_glitch():
    """A low pulse of a quarter bit is not a start bit."""
    chip = Chip()
    P.setup_uart_rx(chip.write, 0, CLK, 115200)
    chip.ui_in = 8
    chip.write(P.CTRL, 1)
    chip.run_cycles(500)
    chip.ui_in = 0
    chip.run_cycles(130)
    chip.ui_in = 8
    chip.run_cycles(6000)
    assert chip.peek(P.ENG[0] + P.FSTAT) == 0 and chip.peek(P.FLAGS) == 0


def test_uart_rx_overflow_is_flagged():
    got, chip = uart_rx([1, 2, 3, 4, 5], drain=False)
    assert [chip.read(P.ENG[0]) for _ in range(4)] == [b << 8 for b in (1, 2, 3, 4)]
    assert chip.peek(P.ERR) == 1 << 2


def test_uart_loopback_two_engines():
    """E0 transmits, E1 receives, wire from uo_out[4] to ui_in[3]."""
    chip = Chip()
    P.setup_uart_tx(chip.write, 0, CLK, 115200)
    P.setup_uart_rx(chip.write, 1, CLK, 115200)
    data = list(range(0, 256, 23))
    tx, rx, mon = Host(chip, 0, data), Host(chip, 1), UartMonitor(CLK / 115200)
    chip.ui_in = 8
    chip.write(P.CTRL, 1)
    chip.run_cycles(600)
    chip.write(P.CTRL, 3)
    for _ in range(int((len(data) + 1) * 10.5 * CLK / 115200)):
        lvl = chip.pad[0] >> 4 & 1
        mon.step(lvl)
        chip.ui_in = lvl << 3
        chip.step()
        tx.step(); rx.step()
    assert [w >> 8 for w in rx.got] == data
    assert mon.bytes == [(b, True) for b in data]


@needs_sigrok
def test_uart_tx_sigrok(tmp_path):
    chip = Chip()
    P.setup_uart_tx(chip.write, 0, CLK, 115200)
    data = [0x55, 0xA3, 0x00, 0xFF]
    host, line = Host(chip, 0, data), []
    chip.write(P.CTRL, 1)
    for i in range(int(48 * CLK / 115200)):
        line.append(chip.step()[0] >> 4 & 1)
        if i > 600:
            host.step()
    out = sigrok(tmp_path, {"tx": line[10:]}, "uart:rx=tx:baudrate=115200:format=hex", "uart=rx-data")
    assert [int(x.split()[-1], 16) for x in out] == data


# ----------------------------------------------------------------- SPI ----
def spi_run(mode, div, tx, miso, miso_delay=0, record=None, slow_host=0):
    chip = Chip()
    P.setup_spi(chip.write, 0, mode, div)
    dev = SpiTarget(mode, miso, miso_delay)
    host = Host(chip, 0, [w for frame in tx for w in P.spi_words(frame)])
    idle_pins = 1 | (mode >> 1) << 3                  # board pull-ups/downs before OE
    chip.write(P.CTRL, 1)
    n = sum(8 * len(f) + 8 for f in tx) * 4 * div + 200 + slow_host * 20
    for t in range(n):
        _, out, oe = chip.pad
        pins = out & oe | idle_pins & ~oe
        m = dev.step(pins & 1, pins >> 3 & 1, pins >> 1 & 1)
        chip.uio_in = pins & 0b1011 | m << 2
        if record is not None:
            for k, v in (("cs", pins & 1), ("mosi", pins >> 1 & 1), ("miso", m), ("sck", pins >> 3 & 1)):
                record.setdefault(k, []).append(v)
        chip.step()
        if not slow_host or t % slow_host == 0:
            host.step()
    assert not host.todo
    return host.got, dev


TX = [[0x9F, 0x00, 0xFF, 0x5A], [0xC3], [0x01, 0x80, 0x7E, 0xAA, 0x55, 0x33]]
MISO = [0x12, 0xEF, 0x40, 0x18, 0xA5, 0x3C]


def spi_expected(tx):
    return [MISO[i] for f in tx for i in range(len(f))]


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
@pytest.mark.parametrize("div,miso_delay", [(3, 1), (4, 2), (15, 10), (150, 100)])
def test_spi_modes(mode, div, miso_delay):
    got, dev = spi_run(mode, div, TX, MISO, miso_delay)
    assert dev.errors == []
    assert dev.frames == TX
    assert got == spi_expected(TX)
    assert set(dev.periods) == {4 * div}


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_spi_slow_host_pauses_clock(mode):
    """The FIFOs run dry/full: SCK pauses, no bit is lost or added."""
    got, dev = spi_run(mode, 3, TX, MISO, 1, slow_host=701)
    assert dev.errors == [] and dev.frames == TX and got == spi_expected(TX)
    assert max(dev.periods) > 12


@needs_sigrok
@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_spi_sigrok(mode, tmp_path):
    rec = {}
    spi_run(mode, 15, TX, MISO, 5, record=rec)
    dec = f"spi:clk=sck:mosi=mosi:miso=miso:cs=cs:cpol={mode >> 1}:cpha={mode & 1}"
    for ann, want in (("mosi-data", [b for f in TX for b in f]), ("miso-data", spi_expected(TX))):
        out = sigrok(tmp_path, rec, dec, f"spi={ann}")
        assert [int(x.split()[-1], 16) for x in out] == want


# ----------------------------------------------------------------- I2C ----
def i2c_run(words, bus_hz, target, rise=3, record=None):
    chip = Chip()
    P.setup_i2c(chip.write, 0, CLK, bus_hz)
    scl_l, sda_l, chk = OpenDrainLine(rise), OpenDrainLine(rise), I2cTimingChecker(CLK)
    host, need = Host(chip, 0, words), len(words)
    drv, tail = (False, False), int(3 * CLK / bus_hz)
    chip.write(P.CTRL, 1)
    for _ in range(int((need * 9 + 10) * (CLK / bus_hz + 2 * rise + target.stretch) * 1.2)):
        _, out, oe = chip.pad
        assert not out & 0b1100, "open drain must never drive high"
        scl, sda = scl_l.step(oe >> 2 & 1, drv[0]), sda_l.step(oe >> 3 & 1, drv[1])
        drv = target.step(scl, sda)
        chk.step(scl, sda)
        if record is not None:
            record.setdefault("scl", []).append(scl)
            record.setdefault("sda", []).append(sda)
        chip.uio_in = scl << 2 | sda << 3
        chip.step()
        host.step()
        if len(host.got) == need:
            tail -= 1
            if not tail:
                break
    assert len(host.got) == need, "transfer did not finish"
    return [P.i2c_result(w) for w in host.got], chk


W = P.i2c_word
WRITE = [W(0xA0, start=True), W(0x10), W(0xDE), W(0xAD, stop=True)]
READ = [W(0xA0, start=True), W(0x10), W(0xA1, start=True), W(ack=0), W(ack=0), W(ack=1, stop=True)]


@pytest.mark.parametrize("bus_hz", [100e3, 400e3])
@pytest.mark.parametrize("rise", [0, 3, 15])
def test_i2c_write_then_read(bus_hz, rise):
    dev = I2cTarget(0x50, {0x12: 0x81})
    res, chk = i2c_run(WRITE + READ, bus_hz, dev, rise)
    assert res[:4] == [(0xA0, True), (0x10, True), (0xDE, True), (0xAD, True)]
    assert res[4:7] == [(0xA0, True), (0x10, True), (0xA1, True)]
    assert res[7:] == [(0xDE, True), (0xAD, True), (0x81, False)]
    assert dev.mem == {0x10: 0xDE, 0x11: 0xAD, 0x12: 0x81}
    assert [x for x in dev.log if isinstance(x, str)] == ["S", "P", "S", "S", "P"]
    assert chk.violations(bus_hz) == []
    assert {"tBUF", "tSU_STA", "tSU_STO", "tHD_STA"} <= set(chk.min)


def test_i2c_address_nack():
    dev = I2cTarget(0x50)
    res, chk = i2c_run([W(0x42, start=True, stop=True)], 400e3, dev)
    assert res == [(0x42, False)]
    assert dev.log == ["S", ("A", 0x42, False), "P"] and chk.violations(400e3) == []


def test_i2c_data_nack():
    dev = I2cTarget(0x50, nack_after=2)
    res, _ = i2c_run(WRITE, 400e3, dev)
    assert [a for _, a in res] == [True, True, True, False]
    assert dev.mem == {0x10: 0xDE}


@pytest.mark.parametrize("bus_hz", [100e3, 400e3])
def test_i2c_clock_stretching(bus_hz):
    dev = I2cTarget(0x50, {0x12: 0x81}, stretch=2000)
    res, chk = i2c_run(WRITE + READ, bus_hz, dev)
    assert [b for b, _ in res[7:]] == [0xDE, 0xAD, 0x81]
    assert chk.violations(bus_hz) == []


@needs_sigrok
@pytest.mark.parametrize("bus_hz", [100e3, 400e3])
def test_i2c_sigrok(bus_hz, tmp_path):
    rec = {}
    i2c_run(WRITE + READ, bus_hz, I2cTarget(0x50, {0x12: 0x81}), record=rec)
    out = sigrok(tmp_path, rec, "i2c:scl=scl:sda=sda:address_format=unshifted", "i2c")
    txt = [re.sub(r"^i2c-\d+: ", "", x) for x in out]
    data = [int(x.split()[-1], 16) for x in txt if x.startswith(("Data", "Address"))]
    assert data == [0xA0, 0x10, 0xDE, 0xAD, 0xA0, 0x10, 0xA1, 0xDE, 0xAD, 0x81]
    assert [x for x in txt if x in ("Start", "Start repeat", "Stop", "NACK")] == \
        ["Start", "Stop", "Start", "Start repeat", "NACK", "Stop"]

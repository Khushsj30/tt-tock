"""usb_dev_tx and usb_dev_rx on the simulator: what is answered, and with which host clocks."""
import os
import sys

import pytest

for d in ("tools", "examples", "test"):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", d))
import protocols as P  # noqa: E402
import usb_mouse  # noqa: E402
from protocol_models import USB_J, UsbMonitor, UsbSender  # noqa: E402
from tock_iss import Chip  # noqa: E402

SETUP, IN, OUT = (P.usb_token(pid, 5, 1) for pid in (0xD, 0x9, 0x1))
REPORT = P.usb_data(0xB, [0xFF, 0x7F])                       # 4 words, all the FIFO holds
DATA = [P.usb_data(pid, d) for pid in (0x3, 0xB) for d in ([], [0x80, 6, 0, 1, 0, 0, 18, 0], [0xFF] * 8)]
ACK, NAK = [0xD2], [0x5A]


def device():
    chip = Chip()
    P.setup_usb_dev_tx(chip.write, 0)
    P.setup_usb_dev_rx(chip.write, 1)
    chip.uio_in = USB_J << 4
    chip.write(P.CTRL, 3)
    chip.run_cycles(1000)
    return chip


def exchange(chip, packet, bit=40.0, phase=0.0, words=()):
    """The host sends one packet. Returns the device's packets and what the receive FIFO got."""
    for w in words:
        chip.write(P.ENG[0] + P.FIFO, w)
    tx, mon, got = UsbSender([packet], bit, phase, gap_bits=0), UsbMonitor(40, tol=0), []
    for _ in range(int(tx.end) + 5500):
        line = tx.step()
        _, out, oe = chip.step()
        if oe >> 4 & 3:
            line = out >> 4 & 3
            mon.step(line)
        elif mon.runs:
            mon.step(USB_J)
        chip.uio_in = line << 4
        while chip.read(P.ENG[1] + P.FSTAT) >> 3:
            got.append(chip.read(P.ENG[1] + P.FIFO))
    assert mon.errors == []
    return mon.packets, [b for w in got for b in (w & 0xFF, w >> 8)][:len(packet)]


@pytest.mark.parametrize("error", [-0.02, -0.015, 0, 0.015, 0.02])             # USB allows 1.5 %
def test_answers(error):
    chip = device()
    for i, (packet, words, answer) in enumerate(
            [(SETUP, (), []), (IN, (), [NAK]), (OUT, (), []), (ACK, (), []), (IN, P.usb_words(REPORT), [REPORT]), (IN, (), [NAK])]
            + [(d, (), [ACK]) for d in DATA]):
        assert exchange(chip, packet, 40 * (1 + error), i * 7 % 40 / 4, words) == (answer, packet), (i, packet)


def test_new_data_drops_the_waiting_answer():
    chip = device()
    assert exchange(chip, DATA[1], words=P.usb_words(REPORT))[0] == [ACK]
    assert exchange(chip, IN)[0] == [NAK]


def test_addresses_in_the_mouse():
    chip = device()
    assert chip.read(P.ENG[0] + usb_mouse.PC) == usb_mouse.IDLE
    for w in P.usb_words(REPORT)[:2]:                       # too few: the sender waits at `more`
        chip.write(P.ENG[0] + P.FIFO, w)
    tx = UsbSender([IN], 40, 0, gap_bits=0)
    for _ in range(5000):
        chip.uio_in = tx.step() << 4
        chip.step()
    assert chip.read(P.ENG[0] + usb_mouse.PC) == usb_mouse.MORE

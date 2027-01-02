"""Low-speed USB on the ISS: usb_ls_tx and usb_ls_rx against models that see only the two lines,
and against sigrok's USB decoders. Run: python3 -m pytest tools/tests/test_usb.py -q
"""
import random
from collections import deque

import pytest
from test_protocols import CLK, Host, needs_sigrok, sigrok
import protocols as P
from protocol_models import USB_J, UsbMonitor, UsbSender
from tock_iss import Chip

BIT = 40                                              # clks: 60 MHz / 1.5 Mbit/s
SETUP = P.usb_token(0xD, 0, 0)
GET_DEVICE = P.usb_data(0x3, [0x80, 6, 0, 1, 0, 0, 0x12, 0])     # GET_DESCRIPTOR(device), 18 bytes
ACK = [0xD2]
# 1s everywhere: stuffed bits inside the data, across bytes, and right before the end of packet
STUFFING = [P.usb_data(0xB, [0xFF] * 8), [0xFF] * 3, [0x3F], [0xFC], [0xFC, 0x7E, 0x00], [0xE0, 0x07, 0xF8, 0x01]]


def random_packets(n, seed=1):
    r = random.Random(seed)
    return [[r.choice([0, 255, r.randrange(256)]) for _ in range(r.randint(1, 11))] for _ in range(n)]


def transmit(packets):
    chip, mon, lines = Chip(), UsbMonitor(BIT, tol=0), []
    driven, ending = set(), 0                         # clks from SE0 to the release
    P.setup_usb_ls_tx(chip.write, 0)
    chip.uio_in = USB_J << 4                          # the pull-up on D- holds the idle bus at J
    host = Host(chip, 0, sum(map(P.usb_words, packets), []))
    chip.write(P.CTRL, 1)
    for _ in range(sum(8 * len(p) * 7 // 6 + 20 for p in packets) * BIT + 1000):
        host.step()
        chip.step()
        _, out, oe = chip.pad
        assert oe >> 4 & 3 in (0, 3)
        line = out >> 4 & 3 if oe else USB_J
        chip.uio_in = line << 4
        mon.step(line)
        lines.append(line)
        if ending and not oe:
            driven.add(ending)
        ending = ending + 1 if oe and (ending or line == 0) else 0
    assert mon.errors == []
    assert driven == {3 * BIT}, "the packet ends with SE0 for two bits and J driven for one"
    return mon.packets, lines


def receive(packets, rate=0.0, phase=0.0, jitter=0, seed=0, every=1, gap=8, skew=(0, 0)):
    """skew: clks by which D+ and D- arrive late."""
    chip = Chip()
    P.setup_usb_ls_rx(chip.write, 0)
    bus, host = UsbSender(packets, BIT / (1 + rate), 200 + phase, gap, jitter, seed), Host(chip)
    chip.uio_in = USB_J << 4
    chip.write(P.CTRL, 1)
    line = deque([USB_J] * 9, maxlen=9)
    for t in range(int(bus.end) + 5000):
        line.append(bus.step())
        chip.uio_in = (line[-1 - skew[0]] & 1 | line[-1 - skew[1]] & 2) << 4
        chip.step()
        if t % every == 0:
            host.step()
    return P.usb_packets(host.got)


def clean(packets):
    return [(p, True) for p in packets]


def test_usb_crc():
    """Packets with known CRCs (the first control transfer of any enumeration)."""
    assert SETUP == [0x2D, 0x00, 0x10] and GET_DEVICE[-2:] == [0xE0, 0xF4]
    assert all(map(P.usb_valid, [SETUP, GET_DEVICE, ACK, STUFFING[0]]))
    for n in range(8 * len(GET_DEVICE)):              # any single wrong bit is seen
        bad = [b ^ (n // 8 == i) << n % 8 for i, b in enumerate(GET_DEVICE)]
        assert not P.usb_valid(bad)


def test_usb_tx():
    packets = [SETUP, GET_DEVICE, ACK] + STUFFING + random_packets(40)
    assert transmit(packets)[0] == packets


def test_usb_rx():
    packets = [SETUP, GET_DEVICE, ACK] + STUFFING + random_packets(60)
    assert receive(packets) == clean(packets)


@pytest.mark.parametrize("rate", [-0.04, -0.015, 0.015, 0.04])
def test_usb_rx_rate_error(rate):
    """The limit in USB 2.0 is +-1.5 %."""
    packets = STUFFING + random_packets(8)
    for phase in (0, 0.25, 0.5, 0.75):
        assert receive(packets, rate, phase) == clean(packets)


@pytest.mark.parametrize("rate", [-0.015, 0.015])
def test_usb_rx_jitter(rate):
    """Every edge moved by up to 5 clks (83 ns), on top of the rate error."""
    packets = STUFFING + random_packets(8)
    for seed in range(4):
        assert receive(packets, rate, jitter=5, seed=seed) == clean(packets)


@pytest.mark.parametrize("skew", [(1, 0), (0, 1), (3, 0), (0, 3)])
def test_usb_rx_skew(skew):
    """D+ and D- go through separate synchronizers, so either can be seen 1 clk late (isa.md 1.2). 3 = with skew outside."""
    packets = [SETUP, GET_DEVICE, ACK] + STUFFING + random_packets(8)
    for rate in (-0.015, 0.015):
        assert receive(packets, rate, skew=skew) == clean(packets)


def test_usb_rx_bad_lines():
    """What leaves the receiver ready for the next packet: a keep-alive (SE0 without SYNC), seven
    1s, a bus reset, noise on the idle bus."""
    seven_ones = "KJKJKJKK" + "KKKKKK" + "J"
    assert receive(["00J", ACK, seven_ones, "0" * 30, ACK, "J" * 20, "KJ" + "J" * 20, ACK]) == [
        (ACK, True), ([], False), (ACK, True), ([], False), (ACK, True)]


def test_usb_rx_slow_host():
    """The longest packet, read at one word per 448 clks (7.5 us): the FIFO covers the difference.
    A host that is too slow loses data, which only the CRC shows."""
    longest = P.usb_data(0xB, [0x55, 0xAA] * 4)
    assert receive([longest, ACK], every=448, gap=60) == clean([longest, ACK])
    got = receive([longest, ACK], every=768, gap=200)
    assert got[-1] == (ACK, True) and not any(P.usb_valid(p) for p, _ in got[:-1])


@needs_sigrok
def test_usb_tx_sigrok(tmp_path):
    """sigrok finds the packets, removes the stuffed bits and checks both CRCs."""
    _, lines = transmit([SETUP, GET_DEVICE, ACK] + STUFFING[:1])
    out = sigrok(tmp_path, {"dp": [x & 1 for x in lines], "dm": [x >> 1 for x in lines]},
                 "usb_signalling:dp=dp:dm=dm:signalling=low-speed,usb_packet", "usb_packet")
    text = [x.split(": ", 1)[1] for x in out]
    assert [x for x in text if x.startswith(("SETUP ", "DATA", "ACK"))] == [
        "SETUP ADDR 0 EP 0", "DATA0 [ 80 06 00 01 00 00 12 00 ]", "ACK", "DATA1 [ FF FF FF FF FF FF FF FF ]"]
    assert "CRC5: 0x02" in text and "CRC16: 0xF4E0" in text and not any("rror" in x for x in text), text

"""Low-speed USB on the RTL: usb_ls_tx and usb_ls_rx against models that see only the two lines.

Every run is also compared with the simulator, every clk. Rate and jitter limits are swept on
the simulator (tools/tests/test_usb.py).
"""
import cocotb

import bench as B
import protocols as P
from host_port import frame_bits, frame_pins
from protocol_models import USB_J, UsbMonitor, UsbSender
from test_chip_protocols import FifoHost
from test_targets import arm, start

BIT = 40                                              # clks: 60 MHz / 1.5 Mbit/s
PACKETS = [P.usb_token(0xD, 0, 0), P.usb_data(0x3, [0x80, 6, 0, 1, 0, 0, 0x12, 0]), [0xD2],
           P.usb_data(0xB, [0xFF] * 4), [0xFC]]       # stuffed bits, one right before the end


class UsbHost:
    """Reads engine 1 at SCK = clk / 12, the most isa.md 6.4 allows on a board. It asks for the
    FIFO level until a packet starts, then reads one word per SPI frame until the mark: a frame
    takes 410 clks, always longer than a byte on the wire (at most 379), so the word is there."""

    def __init__(self, b):
        self.b, self.got, self.inside = b, [], False

    def poll(self):
        if self.b.host_idle:
            addr = P.ENG[1] + (P.FIFO if self.inside else P.FSTAT)
            self.b.spi.append((frame_pins(frame_bits(0, addr, 1), 6), [], self._reply))

    def _reply(self, v):
        if self.inside:
            self.got.append(v)
            self.inside = v not in (1, 3)
        else:
            self.inside = v >> 3 > 0


def line_of(b):
    """What the two lines show: TOCK's level, or J from the pull-up on D-."""
    _, out, oe = b.pads
    return out >> 4 & 3 if oe & 0x30 == 0x30 else USB_J


async def send(dut, packets, *more, engines=3):
    """Engine 0 sends; engine 1, if it runs, listens on the same two pins."""
    b = await start(dut, lambda w: P.setup_usb_ls_tx(w, 0), lambda w: P.setup_usb_ls_rx(w, 1), *more, run=2)
    b.uio = USB_J << 4
    tx, rx, mon = FifoHost(b, 0, sum(map(P.usb_words, packets), [])), FifoHost(b, 1), UsbMonitor(BIT, tol=0)
    b.write(P.CTRL, engines)
    turn = rx
    for _ in range(sum(8 * len(p) * 7 // 6 + 30 for p in packets) * BIT + 3000):
        await b.tick()
        line = line_of(b)
        b.uio = line << 4
        mon.step(line)
        if b.host_idle:                               # one SPI link: take turns
            turn = tx if engines == 1 or turn is rx and tx.todo else rx
            turn.poll()
    return mon, P.usb_packets(rx.got)


@cocotb.test()
async def test_usb_tx(dut):
    mon, _ = await send(dut, PACKETS, engines=1)
    assert mon.errors == [] and mon.packets == PACKETS


@cocotb.test()
async def test_usb_both_ends(dut):
    """Engine 1 receives what engine 0 sends. Short packets only: one SPI host cannot feed and
    drain long ones at the same time (on a real bus nobody does both at once)."""
    packets = [PACKETS[0], P.usb_token(0x9, 0x7F, 0xF), [0xD2]]
    mon, got = await send(dut, packets)
    assert mon.errors == [] and mon.packets == packets
    assert got == [(p, True) for p in packets]


async def listen(dut, packets, rate, gap, host):
    b = await start(dut, lambda w: P.setup_usb_ls_rx(w, 1), run=0)
    bus, rx = UsbSender(packets, BIT / (1 + rate), 500, gap, jitter=3), host(b)
    b.uio = USB_J << 4
    b.write(P.CTRL, 2)
    for _ in range(int(bus.end) + 3000):
        b.uio = bus.step() << 4
        await b.tick()
        rx.poll()
    return P.usb_packets(rx.got)


@cocotb.test()
@cocotb.parametrize(rate=[-0.015, 0.015])
async def test_usb_rx(dut, rate):
    """A sender at both ends of the +-1.5 % that USB allows, edges moved by up to 3 clks. The host
    reads at SCK = clk / 8."""
    got = await listen(dut, PACKETS + ["00J", [0x5A]], rate, 8, lambda b: FifoHost(b, 1))
    assert got == [(p, True) for p in PACKETS + [[0x5A]]]


@cocotb.test()
async def test_usb_rx_board_speed(dut):
    """The slower SPI clock meant for a board, with packets of up to 7 bytes."""
    packets = [p for p in PACKETS if len(p) <= 7]
    assert await listen(dut, packets, 0.015, 40, UsbHost) == [(p, True) for p in packets]


@cocotb.test()
async def test_usb_fault_missing_stuff_bit(dut):
    """The fault slot leaves out one stuffed bit: FLIP on the toggle turns it into a hold.
    The receiver reports a bad packet and gets the next one."""
    img = P.setup_usb_ls_tx(lambda a, v: None, 0)
    # C3 FF, first bit first: 1100 0011 1111 | extra 0 | 1111. The start-up pass and the four
    # 0s of C3 run the toggle first.
    mon, got = await send(dut, [[0xC3, 0xFF], [0xD2]], arm(0, img["labels"]["toggle"], 1 + 4))
    assert any("ones in a row" in e for e in mon.errors)
    assert not got[0][1] and got[-1] == ([0xD2], True)
    assert not any(P.usb_valid(p) for p, _ in got[:-1])

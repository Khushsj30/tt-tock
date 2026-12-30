"""TOCK as a complete low-speed USB device: usb_dev_tx + usb_dev_rx, with examples/usb_mouse.py as its host processor.

The USB host here is a model that sees only the two lines and is strict where the bus is: an answer must start 2 to 18
bit times after the packet. The processor's register accesses go through the SPI port at the speeds docs/isa.md 6.4
gives for a board: SCK = clk / 12 for reads, clk / 4 for writes. Every run is in lockstep with the simulator."""
import cocotb

import bench as B  # noqa: F401  (sets the import path)
import protocols as P
import usb_mouse as M
from host_port import frame_bits, frame_pins
from protocol_models import USB_J, USB_SE0, UsbMonitor, UsbSender
from test_targets import start

BIT = 40
MOVES = [[0, 5, 0xFD, 0], [1, 0, 0, 0], [6, 0xFF, 0x7F, 1]]
ACK, NAK, STALL = [0xD2], [0x5A], [0x1E]


class Bus:
    def __init__(self, dut):
        self.dut, self.gaps, self.pause = dut, [], 0

    async def open(self, firmware):
        self.b = await start(self.dut, lambda w: P.setup_usb_dev_tx(w, 0), lambda w: P.setup_usb_dev_rx(w, 1), run=0)
        self.b.uio = USB_J << 4
        self.fw = firmware.run()
        self._issue(next(self.fw))
        await self.idle(1500)

    def _issue(self, op):
        if self.pause:
            self.b.spi.append((iter([(0, 0, 1, False)] * self.pause), None, None))
        write = op[0] == "w"
        bits = frame_bits(write, op[1], [op[2]] if write else 1)
        self.b.spi.append((frame_pins(bits, 2 if write else 6), [], self._done))

    def _done(self, v):
        self._issue(self.fw.send(v))

    async def clk(self, line, sender=False):
        """One clk: the host's level, or None if it lets go. Returns the level of the lines."""
        await self.b.tick()
        _, out, oe = self.b.pads
        tock = oe >> 4 & 3
        assert tock in (0, 3) and not (tock and line is not None), "both ends drive the lines"
        line = out >> 4 & 3 if tock else USB_J if line is None else line
        self.b.uio = line << 4
        return line

    async def idle(self, n):
        for _ in range(n):
            assert await self.clk(None) == USB_J, "the device spoke without being asked"

    async def send(self, packet):
        tx = UsbSender([packet], BIT, 0, gap_bits=0)
        while tx.t < tx.end:
            await self.clk(tx.step())

    async def answer(self):
        """The device's packet, or None if none has started after 18 bit times."""
        mon = UsbMonitor(BIT, tol=0)
        for t in range(18 * BIT):
            line = await self.clk(None)
            mon.step(line)
            if line != USB_J:
                break
        else:
            return None
        self.gaps.append(t + BIT)                    # from the end of SE0: the sender's J bit counts too
        while not mon.packets:
            mon.step(await self.clk(None))
        assert mon.errors == []
        await self.idle(3 * BIT)
        return mon.packets[0]

    # -- transactions ------------------------------------------------------------------------
    async def setup(self, *request):
        await self.send(P.usb_token(0xD, 0, 0))
        await self.idle(3 * BIT)
        await self.send(P.usb_data(0x3, list(request)))
        assert await self.answer() == ACK
        self.toggle = 0xB

    async def read(self, endpoint=0, ack=True, tries=60):
        """IN until there is something other than NAK. Returns the packet."""
        for _ in range(tries):
            await self.send(P.usb_token(0x9, 0, endpoint))
            p = await self.answer()
            assert p is not None, "no answer"
            if p != NAK:
                if p != STALL:
                    assert P.usb_valid(p)
                    if ack:
                        await self.send(ACK)
                await self.idle(3 * BIT)
                return p
            await self.idle(5 * BIT)
        raise AssertionError("only NAK")

    async def control_read(self, *request):
        await self.setup(*request)
        data, size = [], request[6] | request[7] << 8
        while len(data) < size:
            p = await self.read()
            if p == STALL:
                return None
            assert p[0] & 15 == self.toggle, "DATA0 and DATA1 must take turns"
            self.toggle ^= 8
            data += p[1:-2]
            if len(p) < 11:
                break
        await self.send(P.usb_token(0x1, 0, 0))
        await self.idle(3 * BIT)
        await self.send(P.usb_data(0xB, []))
        assert await self.answer() == ACK
        await self.idle(5 * BIT)
        return bytes(data)

    async def control(self, *request):
        await self.setup(*request)
        assert await self.read() == P.usb_data(0xB, [])


async def enumerate_mouse(bus):
    assert await bus.control_read(0x80, 6, 0, 1, 0, 0, 18, 0) == M.DEVICE
    assert await bus.control_read(0x80, 6, 0, 2, 0, 0, 0xFF, 0) == M.CONFIG
    assert await bus.control_read(0x80, 6, 0, 3, 0, 0, 0xFF, 0) is None       # no strings: STALL
    await bus.control(0, 9, 1, 0, 0, 0, 0, 0)
    assert await bus.control_read(0x81, 6, 0, 0x22, 0, 0, len(M.REPORT), 0) == M.REPORT


@cocotb.test()
async def test_usb_mouse(dut):
    """Descriptors, a request that is refused, configuration, the report descriptor, then three movements and NAK."""
    bus = Bus(dut)
    await bus.open(M.Mouse(MOVES))
    await enumerate_mouse(bus)
    for i, move in enumerate(MOVES):
        assert await bus.read(1) == P.usb_data(0xB if i % 2 else 0x3, move)
    await bus.send(P.usb_token(0x9, 0, 1))
    assert await bus.answer() == NAK
    assert 2 * BIT <= min(bus.gaps) and max(bus.gaps) <= 6.5 * BIT, (min(bus.gaps), max(bus.gaps))
    dut._log.info(f"{len(bus.gaps)} answers, {min(bus.gaps) / BIT:.2f} to {max(bus.gaps) / BIT:.2f} bit times after the packet")


@cocotb.test()
async def test_usb_mouse_repeats_and_drops(dut):
    """A lost ACK brings the same packet again. A new request drops the answer to the old one. SE0 does no harm."""
    bus = Bus(dut)
    await bus.open(M.Mouse(MOVES))
    first = P.usb_data(0xB, list(M.DEVICE[:8]))
    await bus.setup(0x80, 6, 0, 1, 0, 0, 18, 0)
    assert await bus.read(ack=False) == first
    assert await bus.read() == first
    await bus.idle(200 * BIT)                         # the second part waits in the chip, more than the FIFO holds
    for _ in range(4000):
        await bus.clk(USB_SE0)                        # bus reset
    await bus.idle(100)
    await bus.setup(0x80, 6, 0, 2, 0, 0, 9, 0)
    assert await bus.read() == P.usb_data(0xB, list(M.CONFIG[:8]))
    assert await bus.read() == P.usb_data(0x3, list(M.CONFIG[8:9]))


@cocotb.test()
async def test_usb_mouse_late_processor(dut):
    """The processor pauses in the middle of a long packet: the packet is lost and the wires stay driven. When the
    processor is back, it frees them, and the next request works."""
    bus = Bus(dut)
    await bus.open(M.Mouse([]))
    await bus.setup(0x80, 6, 0, 1, 0, 0, 18, 0)
    await bus.idle(3000)                              # four words of the answer are loaded
    bus.pause = 6000
    await bus.send(P.usb_token(0x9, 0, 0))
    driven = 0
    for t in range(16000):
        await bus.clk(None)
        driven += (bus.b.pads[2] >> 4 & 3) != 0
        if t == 6000:
            bus.pause = 0
    assert driven > 4000, "the packet should have stopped in the middle"
    assert bus.b.pads[2] >> 4 & 3 == 0, "the wires are still driven"
    assert await bus.control_read(0x80, 6, 0, 1, 0, 0, 18, 0) == M.DEVICE

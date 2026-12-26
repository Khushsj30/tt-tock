"""Host SPI port, isa.md section 6: the driver side and a cycle-exact model of when
each access takes effect. Pure Python, no simulator."""

# isa.md 6.4. An access happens in clock p + HOST_LATENCY, where p is the first clock in
# which the pad shows the SCK rising edge that completes it.
HOST_LATENCY = 3
WRITE_HALF = 2      # clks per SCK half period: clk/4 for writes
READ_HALF = 4       # clk/8 for reads (MISO needs the round trip through the synchronizer)


def frame_bits(is_write, addr, data=()):
    """MOSI bits of one frame. data: words to write, or the number of words to read."""
    bits = [is_write] + [0] * 7 + [addr >> i & 1 for i in range(7, -1, -1)]
    for w in data if is_write else [0] * data:
        bits += [w >> i & 1 for i in range(15, -1, -1)]
    return bits


def frame_pins(bits, half):
    """Yield (sck, mosi, csn, sample_miso) for each clk of a frame, CSn gap included."""
    for _ in range(half):
        yield 0, bits[0], 0, False
    for b in bits:
        for _ in range(half):
            yield 0, b, 0, False
        for i in range(half):
            yield 1, b, 0, i == 0            # the host samples on the rising edge
    for _ in range(half):
        yield 0, 0, 0, False
    for _ in range(2 * half + 2):
        yield 0, 0, 1, False


class HostPortModel:
    """Turns SCK/MOSI/CSn pad levels into register accesses, on the clock they happen."""

    def __init__(self):
        self.prev = (0, 0, 1)
        self.pipe = [None] * HOST_LATENCY
        self._idle()

    def _idle(self):
        self.n = self.sh = 0
        self.write = self.addr = None

    def step(self, sck, mosi, csn):
        """Pad levels of this clock -> (is_write, addr, data) happening in this clock, or None."""
        ev = None
        if csn:
            self._idle()
        elif sck and not self.prev[0]:
            self.sh = (self.sh << 1 | mosi) & 0xFFFF
            self.n += 1
            if self.n == 16:
                self.write, self.addr = self.sh >> 15, self.sh & 0xFF
                if not self.write:
                    ev = (0, self.addr, 0)
            elif self.n % 16 == 0:
                if self.write:
                    ev = (1, self.addr, self.sh)
                if not (self.write and self.addr in (0x20, 0x40)):   # a TX FIFO keeps the address
                    self.addr = (self.addr + 1) & 0xFF
                if not self.write:
                    ev = (0, self.addr, 0)          # fetch the next burst word
        self.prev = (sck, mosi, csn)
        self.pipe.append(ev)
        return self.pipe.pop(0)

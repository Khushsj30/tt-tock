"""A low-speed USB mouse: the software for the host processor behind TOCK.

usb_dev_tx and usb_dev_rx do everything that has a deadline of a few bit times. Two deadlines are left:
a packet longer than the FIFO needs its next words in time (one per 640 clks), and the receive FIFO must
be read before a third token fills it. After a missed one the USB host repeats its request.

`Mouse.run` is a generator, so that it runs on any link: it yields ("r", addr) and gets the value back,
or yields ("w", addr, value)."""
from collections import deque

import protocols as P

SETUP, IN, OUT, DATA0, DATA1, ACK, STALL = 0x2D, 0x69, 0xE1, 0xC3, 0x4B, 0xD2, 0x1E
DEVICE = bytes.fromhex("12 01 10 01 00 00 00 08 09 12 01 00 00 01 00 00 00 01")
REPORT = bytes.fromhex(
    "05 01 09 02 a1 01 09 01 a1 00 05 09 19 01 29 03 15 00 25 01 95 03 75 01 81 02 95 01 75 05 81 03"
    " 05 01 09 30 09 31 09 38 15 81 25 7f 75 08 95 03 81 06 c0 c0")
CONFIG = bytes.fromhex("09 02 22 00 01 01 00 80 32  09 04 00 00 01 03 01 02 00"
                       "  09 21 11 01 00 01 22 34 00  07 05 81 03 04 00 0a")
TX, RX = P.ENG
PC, CTRL_RUN, CTRL_RESTART_TX = 0x12, 3, 4
IDLE, MORE = 14, 49                                   # addresses in usb_dev_tx.tasm: `wait 1 pat`, `more`


class Mouse:
    def __init__(self, reports):
        self.reports = deque(bytes(r) for r in reports)       # 4 bytes each: buttons, dx, dy, wheel
        self.control = deque()                                # what endpoint 0 still has to send
        self.toggle, self.ep1 = 1, 0                          # DATA0 or DATA1 for the next packet of each
        self.configured = False
        self.loaded = None                                    # the queue whose first packet is in the chip
        self.words = deque()                                  # ... and its words that do not fit yet
        self.data_bytes = 8                                   # length of the next data packet from the host
        self.unanswered, self.started = 0, False
        self.reading = False                                  # inside a control read, until its OUT
        self.token = None                                     # the last IN, OUT or SETUP
        self.log, self.restarts = [], 0

    # -- answers -----------------------------------------------------------------------------------
    def load(self):
        """Choose the next answer; feed() puts it into the chip. Until then the chip answers NAK by itself."""
        self.unanswered, self.started = 0, False
        if self.control:
            self.loaded, data, toggle = self.control, self.control[0], self.toggle
        elif self.configured and self.reports and not self.reading:
            self.loaded, data, toggle = self.reports, self.reports[0], self.ep1
        else:
            self.loaded = None
            return
        self.words.extend(P.usb_words([STALL] if data is None else P.usb_data(0xB if toggle else 0x3, list(data))))

    def feed(self):
        level = (yield "r", TX + P.FSTAT) & 7
        if level == 0 and self.started:
            # The chip has sent these words and waits for more, or it dropped them for a new request.
            # Late words after an IN still go in: the host rejects that packet, but the chip gets to its end.
            if self.token != IN or (yield "r", RX + P.FSTAT) >> 3:
                return
        if level and not self.started:
            yield from self.clear_leftovers()
            level = 0
        for _ in range(min(len(self.words), 4 - level)):
            yield "w", TX + P.FIFO, self.words.popleft()
        self.started = True

    def forget(self):
        self.loaded = None
        self.words.clear()

    def restart(self):
        """Restart the sending engine: empties its FIFO and frees the wires."""
        self.restarts += 1
        yield "w", P.CTRL, CTRL_RUN | CTRL_RESTART_TX

    def clear_leftovers(self):
        """Words that were written just after the chip emptied its FIFO for a new request are still in it."""
        for _ in range(4):                                    # let it finish its ACK
            if (yield "r", TX + PC) == IDLE:
                break
        yield from self.restart()

    def delivered(self):
        """The host has acknowledged the packet."""
        done, self.loaded = self.loaded, None
        done.popleft()
        if done is self.control:
            self.toggle ^= 1
        else:
            self.ep1 ^= 1

    # -- packets from the host ---------------------------------------------------------------------
    def packet(self):
        """Collect one packet. The PID tells how many words it has."""
        p, need, data, empty, stuck = [], 1, (self.data_bytes + 4) // 2, 0, 0
        while len(p) < need:
            if self.words:
                yield from self.feed()                        # the answer may be on its way out just now
            level = (yield "r", RX + P.FSTAT) >> 3
            empty = 0 if level else empty + 1
            if empty % 8 == 7:                                # rarely, because reads are slow:
                # does the sender wait for a word that never comes? No packet lasts for two of these checks
                stuck = stuck + 1 if (yield "r", TX + PC) == MORE else 0
                if stuck == 3:
                    self.forget()
                    yield from self.restart()
            for _ in range(level):
                p.append((yield "r", RX + P.FIFO))
                pid = p[0] & 0xFF
                need = {SETUP: 2, IN: 2, OUT: 2, DATA0: data, DATA1: data}.get(pid, 1)
                if len(p) == need:
                    break
        return [b for w in p for b in (w & 0xFF, w >> 8)]

    def run(self):
        yield "w", P.CTRL, CTRL_RUN
        while True:
            if self.loaded is None:
                self.load()
            p = yield from self.packet()
            if p[0] in (SETUP, IN, OUT):
                self.token = p[0]
            if p[0] == SETUP:
                self.forget()                                 # the chip will do the same
                self.data_bytes = 8
                p = yield from self.packet()
                if p[0] == DATA0 and P.usb_valid(p[:11]):
                    self.setup(bytes(p[1:9]))
            elif p[0] == OUT:                                 # only the empty packet that ends a read
                self.forget()
                self.data_bytes = 0
                yield from self.packet()
                self.reading = False
                if (yield "r", TX + P.FSTAT) & 7:
                    yield from self.clear_leftovers()
            elif p[0] == ACK and self.loaded is not None:
                self.delivered()
            elif p[0] == IN and self.loaded is not None and not self.words and not (yield "r", TX + P.FSTAT) & 7:
                # Sent, and no ACK yet. This IN may be older than the answer, and the ACK may be next. After
                # three the host cannot have liked the packet: send it again.
                self.unanswered += 1
                if self.unanswered == 3:
                    self.load()

    def setup(self, r):
        self.log.append(r.hex(" "))
        self.control.clear()
        self.toggle, data, length = 1, b"", r[6] | r[7] << 8
        self.reading = bool(r[0] & 0x80 and length)
        if r[1] == 6 and r[0] in (0x80, 0x81):                # GET_DESCRIPTOR
            data = {1: DEVICE, 2: CONFIG, 0x22: REPORT}.get(r[3])
        elif r[1] == 0 and r[0] in (0x80, 0x81, 0x82):        # GET_STATUS: bus powered, not halted
            data = bytes(2)
        elif r[:2] == b"\x80\x08":                            # GET_CONFIGURATION
            data = bytes([self.configured])
        elif r[0] & 0x80:                                     # any other read: STALL
            data = None
        elif r[:2] == b"\x00\x05":                            # SET_ADDRESS: the host starts from the beginning
            self.configured = False
        elif r[:2] == b"\x00\x09":                            # SET_CONFIGURATION
            self.configured, self.ep1 = r[2] != 0, 0
        # everything else without data gets an empty packet as "done"
        if data is None:
            self.reading = False
            self.control.append(None)
        else:
            data = data[:length]
            self.control.extend([data[i:i + 8] for i in range(0, len(data), 8)] or [b""])

#!/usr/bin/env python3
"""Host-side setup for the example programs: which registers each one needs.

`w` is any function w(addr, data) that writes a TOCK register: Chip.write on the
ISS, or the cocotb SPI host driver. Nothing here depends on the simulator.
"""
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from tock_asm import assemble  # noqa: E402

# register offsets, isa.md 6.1
CTRL, ERR, FLAGS = 0x00, 0x02, 0x03
FIFO, FSTAT, DIV_INT, DIV_FRAC = 0x00, 0x01, 0x02, 0x03
OUT_BASE, OUT_COUNT, SET_BASE, SET_COUNT = 0x04, 0x05, 0x06, 0x07
SIDE, IN_BASE, JMP_PIN, SHIFTCTRL, WRAP, OWN = 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D
T_LO, T_MID, T_HI, PAT = 0x0E, 0x0F, 0x10, 0x11
ENG = (0x20, 0x40)
IMEM = (0x80, 0xC0)
HALT_WORD = 0xE0C0

IN_RIGHT, OUT_RIGHT, AUTOPUSH, AUTOPULL = 1, 2, 4, 8


def shiftctrl(flags=0, push=16, pull=16):
    return flags | (push & 15) << 4 | (pull & 15) << 8


def divider(clk, tick_hz):
    """(DIV_INT, DIV_FRAC) nearest to clk / tick_hz."""
    d = round(clk / tick_hz * 256)
    if not 256 <= d < 1 << 24:
        raise ValueError(f"tick rate {tick_hz} not reachable from {clk} Hz")
    return d >> 8, d & 0xFF


def load(w, e, name, regs, div, defines=None):
    """Load examples/<name>.tasm, or any path that ends in .tasm, into engine e and write its registers."""
    with open(name if name.endswith(".tasm") else os.path.join(HERE, name + ".tasm")) as f:
        img = assemble(f.read(), defines)
    # unloaded IMEM is random on silicon, so every unused word becomes HALT (isa.md 6.5).
    # After loading a new program into a stopped engine, restart it (CTRL bit 2 + e) before running.
    image = [HALT_WORD] * 64
    image[img["origin"]:img["origin"] + len(img["words"])] = img["words"]
    for i, word in enumerate(image):
        w(IMEM[e] + i, word)
    regs = dict(regs)
    side_base = regs.pop("SIDE_BASE", 0)
    regs[WRAP] = img["wrap_top"] << 6 | img["wrap_bottom"]
    regs[SIDE] = img["side_count"] << 4 | side_base
    regs[DIV_INT], regs[DIV_FRAC] = div
    for r, v in regs.items():
        w(ENG[e] + r, v)
    return img


def setup_uart_tx(w, e, clk, baud, pin=12):
    return load(w, e, "uart_tx", {OUT_BASE: pin, OUT_COUNT: 1, SET_BASE: pin, SET_COUNT: 1,
                                  OWN: 1 << pin, SHIFTCTRL: shiftctrl(OUT_RIGHT)},
                divider(clk, 8 * baud))


def setup_uart_rx(w, e, clk, baud, pin=8):
    return load(w, e, "uart_rx", {IN_BASE: pin, JMP_PIN: pin, SHIFTCTRL: shiftctrl(IN_RIGHT)},
                divider(clk, 8 * baud))


def setup_spi(w, e, mode, div, cs=0):
    """CS, MOSI, MISO, SCK = four pins from `cs`. SCK = clk / (4 * div)."""
    cpol, cpha = mode >> 1, mode & 1
    return load(w, e, f"spi_cpha{cpha}",
                {SET_BASE: cs, SET_COUNT: 4, OUT_BASE: cs + 1, OUT_COUNT: 1, IN_BASE: cs + 2,
                 "SIDE_BASE": cs + 3, OWN: 0b1011 << cs,
                 SHIFTCTRL: shiftctrl(AUTOPUSH | AUTOPULL, push=8, pull=8)},
                (div, 0), {"IDLE": cpol, "ACTIVE": 1 - cpol})


def spi_words(data):
    """TX FIFO words for one transfer."""
    return [8 * len(data) - 1] + [b << 8 for b in data]


def setup_spi_target(w, e, mosi=4):
    """MOSI, MISO, SCK, CS = four pins from `mosi`. Mode 0."""
    return load(w, e, "spi_target",
                {IN_BASE: mosi, JMP_PIN: mosi + 3, OUT_BASE: mosi + 1, OUT_COUNT: 1,
                 SET_BASE: mosi + 1, SET_COUNT: 1, OWN: 0b10 << mosi, PAT: 0b1100,
                 SHIFTCTRL: shiftctrl(push=8, pull=8)}, (1, 0))


def setup_i2c_target(w, e, addr, sda=4):
    """SDA = sda, SCL = sda + 1. addr: 7 bits."""
    return load(w, e, "i2c_target",
                {IN_BASE: sda, JMP_PIN: sda, OUT_BASE: sda, OUT_COUNT: 1, SET_BASE: sda + 1, SET_COUNT: 1,
                 OWN: 0b11 << sda, PAT: 0b11 << 8 | 0b11, SHIFTCTRL: shiftctrl(OUT_RIGHT)},
                (1, 0), {"ADDR_LO": addr & 15, "ADDR_HI": addr >> 4})


def i2c_answer(byte):
    """TX FIFO word for one byte that the I2C target sends: inverted, first bit in bit 0."""
    return int(f"{byte ^ 0xFF:08b}"[::-1], 2)


def setup_i2c(w, e, clk, bus_hz, scl=2):
    """SCL = scl, SDA = scl + 1."""
    return load(w, e, "i2c_controller",
                {SET_BASE: scl, SET_COUNT: 1, OUT_BASE: scl + 1, OUT_COUNT: 1, IN_BASE: scl + 1,
                 OWN: 0b11 << scl, SHIFTCTRL: shiftctrl()},
                divider(clk, 20 * bus_hz))


def setup_eth10_tx(w, e, tx=0):
    """10BASE-T transmit at 60 MHz: TX+ = tx, TX- = tx + 1 (uio pins)."""
    return load(w, e, "eth10_tx", {"SIDE_BASE": tx, SET_BASE: tx, SET_COUNT: 2, OWN: 0b11 << tx,
                                   SHIFTCTRL: shiftctrl(OUT_RIGHT | AUTOPULL)}, (1, 0))


def eth_words(frame):
    """TX FIFO words for one Ethernet frame (addresses, type, data): adds padding, FCS and preamble."""
    frame = bytes(frame).ljust(60, b"\0")
    wire = b"\x55" * 7 + b"\xd5" + frame + zlib.crc32(frame).to_bytes(4, "little")
    bits = 8 * len(wire)
    wire += b"\0" * (len(wire) % 2)
    return [bits - 1] + [wire[i] | wire[i + 1] << 8 for i in range(0, len(wire), 2)]


def i2c_word(byte=0xFF, start=False, stop=False, ack=1):
    """One TX FIFO word. Write: ack=1 (release, the target answers).
    Read: byte=0xFF, ack=0 to ask for more, ack=1 on the last byte."""
    return start << 15 | stop << 14 | byte << 6 | ack << 5


def i2c_result(word):
    """(byte, acked) from one RX FIFO word."""
    return word >> 1 & 0xFF, not word & 1


def setup_usb_ls_tx(w, e, dp=4):
    """D+ = dp, D- = dp + 1. 1.5 Mbit/s from a 60 MHz clock."""
    return load(w, e, "usb_ls_tx",
                {OUT_BASE: dp, OUT_COUNT: 2, SET_BASE: dp, SET_COUNT: 2, IN_BASE: dp, OWN: 0b11 << dp,
                 SHIFTCTRL: shiftctrl(OUT_RIGHT | AUTOPULL)}, (5, 0))


def setup_usb_ls_rx(w, e, dp=4):
    """D+ = dp, D- = dp + 1. Listens only, so it can share the pins with usb_ls_tx."""
    return load(w, e, "usb_ls_rx",
                {IN_BASE: dp, T_LO: 0, T_MID: 31, T_HI: 31, PAT: 0b01 << 8 | 0b11,
                 SHIFTCTRL: shiftctrl(IN_RIGHT | OUT_RIGHT | AUTOPUSH, push=8)}, (1, 0))


def setup_usb_dev_tx(w, e, dp=4):
    """The answering engine of a USB device. Needs usb_dev_rx on the other engine."""
    return load(w, e, "usb_dev_tx",
                {OUT_BASE: dp, OUT_COUNT: 2, SET_BASE: dp, SET_COUNT: 2, IN_BASE: dp, JMP_PIN: dp + 1,
                 OWN: 0b11 << dp, PAT: 0b01 << 8 | 0b11, SHIFTCTRL: shiftctrl(OUT_RIGHT | AUTOPULL)}, (5, 0))


def setup_usb_dev_rx(w, e, dp=4):
    return load(w, e, "usb_dev_rx",
                {IN_BASE: dp, T_LO: 0, T_MID: 31, T_HI: 31, PAT: 0b01 << 8 | 0b11,
                 SHIFTCTRL: shiftctrl(IN_RIGHT | OUT_RIGHT | AUTOPUSH, push=16)}, (1, 0))


def setup_ws2812(w, e, clk, pin=12):
    return load(w, e, "ws2812", {"SIDE_BASE": pin, OWN: 1 << pin, SHIFTCTRL: shiftctrl(AUTOPULL)}, divider(clk, 12e6))


def ws2812_words(pixels):
    """FIFO words for (r, g, b) pixels. An odd number of bytes is filled up with a 0."""
    data = [v for r, g, b in pixels for v in (g, r, b)]
    data += [0] * (len(data) % 2)
    return [hi << 8 | lo for hi, lo in zip(data[::2], data[1::2])]


def usb_crc(bits, width, poly):
    """USB CRC5 (poly 0x05) or CRC16 (0x8005) of a list of bits, as an integer to send LSB first."""
    top, crc = 1 << width - 1, (1 << width) - 1
    for b in bits:
        crc = ((crc << 1) & (2 * top - 1)) ^ (poly if b ^ (crc >= top) else 0)
    return int(f"{crc ^ 2 * top - 1:0{width}b}"[::-1], 2)


def usb_token(pid, addr, endp):
    """The 3 bytes of a token packet. pid: 4 bits, e.g. 0xD SETUP, 0x9 IN, 0x1 OUT."""
    v = endp << 7 | addr
    v |= usb_crc([v >> i & 1 for i in range(11)], 5, 0x05) << 11
    return [pid | (pid ^ 15) << 4, v & 0xFF, v >> 8]


def usb_data(pid, data):
    """PID, data, CRC16. pid: 0x3 DATA0, 0xB DATA1."""
    c = usb_crc([d >> i & 1 for d in data for i in range(8)], 16, 0x8005)
    return [pid | (pid ^ 15) << 4, *data, c & 0xFF, c >> 8]


def usb_words(packet):
    """TX FIFO words for one packet (list of bytes, PID first, CRC included)."""
    b = packet + [0] * (len(packet) & 1)
    return [8 * len(packet) - 1] + [b[i] | b[i + 1] << 8 for i in range(0, len(b), 2)]


def usb_packets(words):
    """RX FIFO words -> [(bytes, no bit stuffing error)], one entry per mark.
    Check each packet with usb_valid."""
    out, cur = [], []
    for w in words:
        if w in (1, 3):
            out.append((cur, w == 1))
            cur = []
        else:
            cur.append(w >> 8)
    return out


def usb_valid(packet):
    """PID and CRC right? (list of bytes, as from usb_packets)"""
    if not packet or packet[0] >> 4 != packet[0] & 15 ^ 15:
        return False
    kind = packet[0] & 3                              # 1 token, 2 handshake, 3 data
    if kind == 2:
        return len(packet) == 1
    if kind == 1:
        return len(packet) == 3 and packet == usb_token(packet[0] & 15, packet[1] & 127, (packet[2] & 7) << 1 | packet[1] >> 7)
    return kind == 3 and len(packet) >= 3 and packet == usb_data(packet[0] & 15, packet[1:-2])

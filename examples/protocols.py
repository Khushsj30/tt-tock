#!/usr/bin/env python3
"""Host-side setup for the example programs: which registers each one needs.

`w` is any function w(addr, data) that writes a TOCK register: Chip.write on the
ISS, or the cocotb SPI host driver. Nothing here depends on the simulator.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from tock_asm import assemble  # noqa: E402

# register offsets, isa.md 6.1
CTRL, ERR, FLAGS = 0x00, 0x02, 0x03
FIFO, FSTAT, DIV_INT, DIV_FRAC = 0x00, 0x01, 0x02, 0x03
OUT_BASE, OUT_COUNT, SET_BASE, SET_COUNT = 0x04, 0x05, 0x06, 0x07
SIDE, IN_BASE, JMP_PIN, SHIFTCTRL, WRAP, OWN = 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D
PAT = 0x11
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
    """Load examples/<name>.tasm into engine e and write its registers."""
    with open(os.path.join(HERE, name + ".tasm")) as f:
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


def i2c_word(byte=0xFF, start=False, stop=False, ack=1):
    """One TX FIFO word. Write: ack=1 (release, the target answers).
    Read: byte=0xFF, ack=0 to ask for more, ack=1 on the last byte."""
    return start << 15 | stop << 14 | byte << 6 | ack << 5


def i2c_result(word):
    """(byte, acked) from one RX FIFO word."""
    return word >> 1 & 0xFF, not word & 1

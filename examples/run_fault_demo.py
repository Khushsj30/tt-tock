#!/usr/bin/env python3
"""The fault slot in one command: the same UART program, sent with one fault at a time.

    python3 examples/run_fault_demo.py

uart_tx.tasm is not edited. Each row arms the slot on one instruction (isa.md 4b), sends two bytes on the
simulator, and decodes the pin with the independent decoder in run_uart_tx.py.
"""
from run_uart_tx import UO_BIT, decode, setup
from tock_iss import Chip, ENG_BASE, F_FLIP, F_LATE, R_FAULT_AT, R_FAULT_CTL, R_FIFO

B = ENG_BASE[0]
DATA = [0xA5, 0x3C]
OUT_PC, STOP_PC = 4, 6      # 'out pins, 1' (data bits) and the stop-bit 'set pins, 1'

# name, (pc, skip, kind, arg): skip = runs of that instruction to let through first
CASES = [("no fault", None),
         ("data bit 3 inverted", (OUT_PC, 3, F_FLIP, 0)),
         ("data bit 3 late by 5/8 bit", (OUT_PC, 3, F_LATE, 5)),
         ("stop bit inverted", (STOP_PC, 0, F_FLIP, 0))]


def edges(fault):
    """[(clk, level)] of the TX pin while DATA is sent."""
    chip = Chip()
    setup(chip, 1, 0)                       # 1 tick = 1 clk, so one bit is 8 clocks
    if fault:
        pc, skip, kind, arg = fault
        chip.write(B + R_FAULT_AT, skip << 8 | pc)
        chip.write(B + R_FAULT_CTL, arg << 8 | 0x80 | kind)
    chip.write(0x00, 0b01)                  # run engine 0
    chip.run_cycles(20)
    for byte in DATA:
        chip.write(B + R_FIFO, byte)
    chip.run_cycles(len(DATA) * 12 * 8)
    return chip.edges("uo", UO_BIT)


def send(fault):
    return decode(edges(fault), 8)


if __name__ == "__main__":
    print("sent: " + " ".join(f"{b:02x}" for b in DATA))
    for name, fault in CASES:
        got = " ".join(f"{b:02x}" + ("" if stop else " (bad stop bit)") for _, b, stop in send(fault))
        print(f"{name:28} -> {got}")

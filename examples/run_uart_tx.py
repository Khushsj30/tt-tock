#!/usr/bin/env python3
"""Run uart_tx.tasm on the ISS, decode the line independently, and print the
tick-exact edge list that docs/expected waveform is checked against.

    python3 examples/run_uart_tx.py            # DIV_INT=1: 1 tick = 1 clk, easy to read
    python3 examples/run_uart_tx.py --baud 115200 --clk 60e6
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from tock_asm import assemble          # noqa: E402
from tock_iss import Chip, ENG_BASE, R_OUT_BASE, R_OUT_COUNT, R_SET_BASE, R_SET_COUNT, \
    R_OWN, R_SHIFTCTRL, R_DIV_INT, R_DIV_FRAC, R_FIFO  # noqa: E402

TX = 12            # O12 = uo_out[4]
UO_BIT = TX - 8    # bit 4 of uo_out


def divider(clk, baud):
    d = clk / (8 * baud)
    i = int(d)
    f = round((d - i) * 256)
    if f == 256:
        i, f = i + 1, 0
    return i, f


def setup(chip, div_int, div_frac):
    E = ENG_BASE[0]
    src = open(os.path.join(os.path.dirname(__file__), "uart_tx.tasm")).read()
    chip.load(0, assemble(src))
    for r, v in [(R_OUT_BASE, TX), (R_OUT_COUNT, 1), (R_SET_BASE, TX), (R_SET_COUNT, 1),
                 (R_OWN, 1 << TX), (R_SHIFTCTRL, 0b10), (R_DIV_INT, div_int), (R_DIV_FRAC, div_frac)]:
        chip.write(E + r, v)


def decode(edges, ticks_per_bit_clk, start_cycle=0):
    """Independent UART decoder over [(cycle, level)]: samples mid-bit."""
    def level_at(c):
        lvl = edges[0][1]
        for ec, el in edges:
            if ec > c:
                break
            lvl = el
        return lvl
    out, c, end = [], start_cycle, edges[-1][0] + 20 * ticks_per_bit_clk
    while c < end:
        if level_at(c) == 1 and level_at(c + 1) == 0:      # falling edge = start bit
            s = c + 1
            if level_at(s + ticks_per_bit_clk / 2) != 0:
                c += 1; continue
            b = 0
            for i in range(8):
                b |= level_at(int(s + (1.5 + i) * ticks_per_bit_clk)) << i
            stop = level_at(int(s + 9.5 * ticks_per_bit_clk))
            out.append((s, b, stop))
            c = int(s + 9.5 * ticks_per_bit_clk)
        else:
            c += 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baud", type=float)
    ap.add_argument("--clk", type=float, default=60e6)
    ap.add_argument("--bytes", default="55,a3")
    a = ap.parse_args()
    data = [int(x, 16) for x in a.bytes.split(",")]
    if a.baud:
        di, df = divider(a.clk, a.baud)
        actual = a.clk / (8 * (di + df / 256))
        print(f"DIV_INT={di} DIV_FRAC={df}  actual baud {actual:.1f} ({(actual / a.baud - 1) * 100:+.4f} %)")
    else:
        di, df = 1, 0
    chip = Chip()
    setup(chip, di, df)
    chip.write(0x00, 0b01)                      # run E0
    chip.run_cycles(20 * di)                    # let 'init' drive idle high
    for b in data:
        chip.write(ENG_BASE[0] + R_FIFO, b)
    bit_clk = 8 * (di + df / 256)
    chip.run_cycles(int(len(data) * 12 * bit_clk))
    edges = chip.edges("uo", UO_BIT)
    if not a.baud:
        print("TX edges (cycle, level), run started at cycle 0:")
        for e in edges:
            print(f"  {e[0]:5d}  {e[1]}")
    got = decode(edges, bit_clk)
    print("decoded:", [f"0x{b:02x} stop={s}" for _, b, s in got])
    ok = [b for _, b, s in got] == data and all(s == 1 for _, _, s in got)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

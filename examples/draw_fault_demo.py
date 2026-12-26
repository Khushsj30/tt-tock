#!/usr/bin/env python3
"""Draw docs/fault_demo.svg: the pin waveforms of run_fault_demo.py, straight from the simulator.

    python3 examples/draw_fault_demo.py
"""
import os

import run_fault_demo as demo
from run_uart_tx import UO_BIT, decode

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "fault_demo.svg")
LEFT, STEP, HIGH, ROW = 215, 3.0, 26, 62         # pixels: label column, per clk, signal height, per row
T0, T1 = 20, 208                                 # clks shown
LABELS = ["no fault", "FLIP data bit 3", "LATE at data bit 3, 5/8 bit", "FLIP the stop bit"]


def main():
    width, height = LEFT + int((T1 - T0) * STEP) + 130, ROW * len(LABELS) + 34
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
           'font-family="sans-serif" font-size="13" role="img" '
           'aria-label="UART pin with no fault and with three different faults">',
           f'<rect width="{width}" height="{height}" fill="#fff"/>',
           f'<text x="10" y="20" fill="#555">UART pin, same 7-word program, sending a5 3c</text>',
           f'<text x="{width - 120}" y="20" fill="#555">receiver reads</text>']
    levels = []
    for label, (_, fault) in zip(LABELS, demo.CASES):
        edges = demo.edges(fault)
        level, wave = 0, []
        changes = dict(edges)
        for t in range(T1):
            level = changes.get(t, level)
            wave.append(level)
        levels.append(wave)
        base = 34 + ROW * (len(levels) - 1) + 40
        for t in range(T0, T1):                   # shade where the pin differs from the first row
            if wave[t] != levels[0][t]:
                svg.append(f'<rect x="{LEFT + (t - T0) * STEP}" y="{base - HIGH - 5}" width="{STEP}" '
                           f'height="{HIGH + 10}" fill="#ffd9cc" shape-rendering="crispEdges"/>')
        path = f"M{LEFT} {base - HIGH * wave[T0]}"
        for t in range(T0 + 1, T1):
            if wave[t] != wave[t - 1]:
                x = LEFT + (t - T0) * STEP
                path += f"H{x}V{base - HIGH * wave[t]}"
        path += f"H{LEFT + (T1 - T0) * STEP}"
        reads = " ".join(f"{b:02x}" + ("" if stop else "!") for _, b, stop in decode(edges, 8))
        svg += [f'<text x="10" y="{base - 8}" fill="#111">{label}</text>',
                f'<path d="{path}" fill="none" stroke="#0b5fa5" stroke-width="2"/>',
                f'<text x="{width - 120}" y="{base - 8}" fill="#111" font-family="monospace">{reads}</text>']
    svg.append("</svg>")
    with open(OUT, "w") as f:
        f.write("\n".join(svg) + "\n")


if __name__ == "__main__":
    main()

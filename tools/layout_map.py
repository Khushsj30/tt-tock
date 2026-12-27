#!/usr/bin/env python3
"""Draw where each block of TOCK ended up on the chip, from the routed layout (DEF).

    python3 tools/layout_map.py runs/wokwi/final/def/tt_um_khushsj30_tock.def layout.svg

The build flattens the design, so gates lose their names. A flip-flop's output net keeps the name from
the Verilog, for example u_e0.u_imem.mem[3][5], and that says which block it belongs to. So flip-flops
are coloured by block and all other gates are grey. Prints a coarse text map and the counts too.
"""
import collections
import re
import sys

BLOCKS = [                                  # first match wins: letter, name, colour, net name pattern
    ("A", "Engine 0 program memory", "#1f77b4", r"u_e0\.u_imem\."),
    ("B", "Engine 1 program memory", "#ff7f0e", r"u_e1\.u_imem\."),
    ("F", "FIFOs", "#2ca02c", r"u_e[01]\.u_[tr]x_fifo\."),
    ("C", "Capture unit", "#9467bd", r"u_capture\."),
    ("E", "Engine 0: registers, settings, fault slot", "#17becf", r"u_e0\."),
    ("G", "Engine 1: registers, settings, fault slot", "#d62728", r"u_e1\."),
    ("?", "Name lost in the build", "#e377c2", r"(_\d+_$|net\d+$)"),
    ("H", "Host port, pins, shared", "#444444", r""),
]
FLOP = re.compile(r"_s?df[a-z]*\w*$")       # sg13cmos5l_dfrbpq_1, ..._sdfrbpq_1
FILL = re.compile(r"_(decap|fill|tie|antenna)\w*$")


def read_def(text):
    """-> (width, height, {instance: (cell, x, y)}, {instance: net on its Q pin}), sizes in um."""
    unit = int(re.search(r"UNITS DISTANCE MICRONS (\d+)", text)[1])
    die = re.search(r"DIEAREA \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)", text)
    x0, y0, x1, y1 = (int(v) / unit for v in die.groups())
    comps, nets = {}, {}
    for m in re.finditer(r"^\s*- (\S+) (\S+)[^;]*?(?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)", part(text, "COMPONENTS"), re.M):
        comps[m[1]] = (m[2], int(m[3]) / unit - x0, int(m[4]) / unit - y0)
    for m in re.finditer(r"^\s*- (\S+)((?:\s+\( \S+ \S+ \))+)", part(text, "NETS"), re.M):
        for inst in re.findall(r"\( (\S+) Q \)", m[2]):
            nets[inst] = m[1].replace("\\", "")
    return x1 - x0, y1 - y0, comps, nets


def part(text, name):
    return re.search(rf"^{name} \d+ ;(.*?)^END {name}", text, re.M | re.S)[1]


def block(net):
    return next(b[0] for b in BLOCKS if re.match(b[3], net))


def draw(width, height, comps, nets):
    """-> (svg text, coarse text map, flip-flops per block)."""
    color = {b[0]: b[2] for b in BLOCKS}
    svg, count = [], collections.Counter()
    bins = collections.defaultdict(collections.Counter)
    for inst, (cell, x, y) in sorted(comps.items()):
        if FILL.search(cell):
            continue
        flop = bool(FLOP.search(cell)) and inst in nets
        who = block(nets[inst]) if flop else "."
        count[who] += 1
        bins[int(x // 12), int(y // 24)][who] += 1
        svg.append((flop, f'<rect x="{x:.0f}" y="{height - y - 4:.0f}" width="{11 if flop else 3}" height="4" '
                          f'fill="{color.get(who, "#cccccc")}"/>'))
    svg = [s for _, s in sorted(svg, key=lambda s: s[0])]      # flip-flops on top
    for i, (letter, name, col, _) in enumerate(BLOCKS):
        x, y = 20 + (i % 4) * 430, height + 30 + (i // 4) * 32
        svg.append(f'<rect x="{x}" y="{y}" width="20" height="20" fill="{col}"/><text x="{x + 28}" y="{y + 16}">'
                   f'{name}</text>')
    out = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height + 100:.0f}" '
           f'font-family="sans-serif" font-size="18"><rect width="100%" height="100%" fill="white"/>\n'
           f'<rect width="{width:.0f}" height="{height:.0f}" fill="#f4f4f4" stroke="black"/>\n' + "\n".join(svg) + "\n</svg>\n")
    rows = []
    for j in reversed(range(int(height // 24) + 1)):
        line = ""
        for i in range(int(width // 12) + 1):
            c = bins.get((i, j), {})
            flops = {k: v for k, v in c.items() if k != "."}
            line += max(sorted(flops), key=flops.get) if flops else "." if c else " "
        rows.append(line)
    return out, "\n".join(rows), count


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        picture, text_map, n = draw(*read_def(f.read()))
    with open(sys.argv[2], "w") as f:
        f.write(picture)
    print(text_map)
    for letter, name, _, _ in BLOCKS:
        print(f"{letter}  {name}: {n[letter]} flip-flops")
    print(f".  other gates: {n['.']}")

#!/usr/bin/env python3
"""Turn an example program into an image for tock_board.py (runs on a PC, not on the board).

    python3 board/make_image.py uart_tx            # writes uart_tx.json
    python3 board/make_image.py uart_rx --engine 1
    python3 board/make_image.py mine.tasm --div 5 --reg SIDE_BASE=12 OWN=0x1000     # your own program

Register names are the ones in examples/protocols.py; what you leave out is 0. Wrap and SIDE_COUNT come from the program.

An image is JSON: the engine, and a list of [address, [words]] register writes.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples"))
import protocols as P  # noqa: E402

CLK = 60e6
SETUPS = {                                  # name: settings used. Other values: change them here
    "uart_tx": lambda w, e: P.setup_uart_tx(w, e, CLK, 115200),
    "uart_rx": lambda w, e: P.setup_uart_rx(w, e, CLK, 115200),
    "spi": lambda w, e: P.setup_spi(w, e, 0, 15),                 # mode 0, SCK 1 MHz
    "i2c": lambda w, e: P.setup_i2c(w, e, CLK, 100e3),
    "spi_target": P.setup_spi_target,
    "i2c_target": lambda w, e: P.setup_i2c_target(w, e, 0x50),
    "usb_ls_tx": P.setup_usb_ls_tx,
    "usb_ls_rx": P.setup_usb_ls_rx,
    "ws2812": lambda w, e: P.setup_ws2812(w, e, CLK),
}
REGS = ("OUT_BASE OUT_COUNT SET_BASE SET_COUNT SIDE_BASE IN_BASE JMP_PIN SHIFTCTRL OWN T_LO T_MID T_HI PAT").split()


def own_setup(path, div, settings):
    """A setup for any .tasm file. div: clks per tick, may have a fraction. settings: ["OUT_BASE=3", ...]."""
    regs = {}
    for s in settings:
        name, _, value = s.partition("=")
        if name not in REGS:
            raise SystemExit(f"unknown register '{name}'. Known: {' '.join(REGS)}")
        regs[name if name == "SIDE_BASE" else getattr(P, name)] = int(value, 0)
    return lambda w, e: P.load(w, e, path, regs, P.divider(div, 1))


def image(name, engine=0, setup=None):
    # every config register, so that nothing of an earlier program stays behind: 0, except the divider (1)
    regs = {P.ENG[engine] + r: int(r == P.DIV_INT) for r in range(P.DIV_INT, P.PAT + 1)}
    (setup or SETUPS[name])(regs.__setitem__, engine)
    writes = []
    for addr in sorted(regs):               # neighbours become one burst
        if writes and writes[-1][0] + len(writes[-1][1]) == addr:
            writes[-1][1].append(regs[addr])
        else:
            writes.append([addr, [regs[addr]]])
    return {"engine": engine, "writes": writes}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", help="a .tasm file, or one of: " + " ".join(SETUPS))
    ap.add_argument("--engine", type=int, choices=(0, 1), default=0)
    ap.add_argument("-o", "--out")
    ap.add_argument("--div", type=float, help="own program: clks per tick")
    ap.add_argument("--reg", nargs="+", default=[], metavar="NAME=VALUE", help="own program: registers")
    a = ap.parse_args()
    if a.name.endswith(".tasm"):
        setup = own_setup(a.name, a.div or 1, a.reg)
    elif a.name not in SETUPS or a.reg or a.div:
        ap.error("give one of: " + " ".join(SETUPS) + "; or a .tasm file with --div and --reg")
    else:
        setup = None
    out = a.out or os.path.basename(a.name).replace(".tasm", "") + ".json"
    im = image(a.name, a.engine, setup)
    with open(out, "w") as f:
        json.dump(im, f)

#!/usr/bin/env python3
"""Turn an example program into an image for tock_board.py (runs on a PC, not on the board).

    python3 board/make_image.py uart_tx            # writes uart_tx.json
    python3 board/make_image.py uart_rx --engine 1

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
}


def image(name, engine=0):
    # every config register, so that nothing of an earlier program stays behind: 0, except the divider (1)
    regs = {P.ENG[engine] + r: int(r == P.DIV_INT) for r in range(P.DIV_INT, P.PAT + 1)}
    SETUPS[name](regs.__setitem__, engine)
    writes = []
    for addr in sorted(regs):               # neighbours become one burst
        if writes and writes[-1][0] + len(writes[-1][1]) == addr:
            writes[-1][1].append(regs[addr])
        else:
            writes.append([addr, [regs[addr]]])
    return {"engine": engine, "writes": writes}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", choices=SETUPS)
    ap.add_argument("--engine", type=int, choices=(0, 1), default=0)
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    with open(a.out or a.name + ".json", "w") as f:
        json.dump(image(a.name, a.engine), f)

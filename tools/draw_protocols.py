#!/usr/bin/env python3
"""Draw the protocols of docs/held-out.md with a public random number.

    python3 tools/draw_protocols.py                   # fetches the drand round of the date in the rules
    python3 tools/draw_protocols.py --random HEX      # the round's "randomness", fetched by hand
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import urllib.request

DRAW = datetime.datetime(2027, 1, 7, 6, 0, tzinfo=datetime.timezone.utc)
CHAIN = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"      # drand quicknet
GENESIS, PERIOD = 1692803367, 3                                                  # seconds
RULES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "held-out.md")


def candidates():
    text = open(RULES).read().split("The other 30 are in the draw.")[1].split("\n## ")[0]
    return re.findall(r"`(\w+)`", text)


def drand_round(when):
    """Number of the first round at or after a time. Round 1 is at GENESIS."""
    return -((GENESIS - int(when.timestamp())) // PERIOD) + 1


def draw(randomness, names, n=8):
    seed = bytes.fromhex(randomness)
    if len(seed) != 32:
        raise SystemExit("the random number must have 32 bytes")
    return sorted(names, key=lambda name: hashlib.sha256(seed + name.encode()).digest())[:n]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--random", help="64 hex digits")
    a = ap.parse_args()
    number = drand_round(DRAW)
    print(f"drand quicknet round {number}, {DRAW:%d %b %Y %H:%M} UTC")
    if not a.random:
        if datetime.datetime.now(datetime.timezone.utc) < DRAW:
            raise SystemExit("that round is still in the future")
        with urllib.request.urlopen(f"https://api.drand.sh/{CHAIN}/public/{number}", timeout=30) as r:
            a.random = json.load(r)["randomness"]
    print(f"randomness {a.random}")
    for i, name in enumerate(draw(a.random, candidates()), 1):
        print(f"{i}. {name}")


if __name__ == "__main__":
    main()

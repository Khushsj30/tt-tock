#!/usr/bin/env python3
"""TOCK v0 assembler. Single file, standard library only.

Written from docs/isa.md (sections 2, 3, 7). If this file and isa.md disagree,
isa.md wins and this file has a bug.

Usage:
    python3 tools/tock_asm.py examples/uart_tx.tasm -o build/uart_tx.json
    python3 tools/tock_asm.py examples/uart_tx.tasm --hex      # one word per line

Library use:
    from tock_asm import assemble
    img = assemble(source_text)   # dict: name, words, wrap_bottom, wrap_top, side_count, origin, labels
"""
import argparse
import json
import re
import sys

IMEM_DEPTH = 64

OP = {"jmp": 0, "wait": 1, "in": 2, "out": 3, "pushpull": 4, "mov": 5, "set": 6, "sys": 7}
JMP_COND = {"": 0, "always": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "merr": 7}
WAIT_SRC = {"gpio": 0, "pin": 1, "flag": 2, "pat": 3}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "pc": 4, "isr": 5, "osr": 6}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 4, "isr": 5, "osr": 6, "mcount": 7}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}
SYS_SUB = {"measure": 0, "flag": 1, "resync": 2, "halt": 3, "nop": 4}
MEASURE_EMIT = {"": (0, 0), "none": (0, 0), "bit": (1, 0), "bitinv": (1, 1), "class": (2, 0)}

DIRECTIVES = {".program": 1, ".side_set": 1, ".define": 2, ".origin": 1, ".wrap_target": 0, ".wrap": 0}  # values each


class AsmError(Exception):
    def __init__(self, lineno, msg):
        super().__init__(f"line {lineno}: {msg}")
        self.lineno = lineno


def _num(tok, defines, lineno):
    t = tok.strip().lower()
    if t in defines:
        return defines[t]
    try:
        return int(t, 0)
    except ValueError:
        raise AsmError(lineno, f"expected a number or a .define name, got '{tok}'")


def _strip_comment(line):
    for c in (";", "//"):
        i = line.find(c)
        if i >= 0:
            line = line[:i]
    return line.strip()


_SUFFIX = re.compile(r"^(?P<body>.*?)(?:\s+side\s+(?P<side>[^\s\[]+))?(?:\s*\[(?P<delay>[^\]]+)\])?\s*$", re.I)


def _encode(op, sd, operand):
    return ((op & 7) << 13) | ((sd & 0xF) << 9) | (operand & 0x1FF)


def _operands(body, lineno):
    parts = body.split(None, 1)
    if not parts:
        raise AsmError(lineno, "side or delay without an instruction")
    mnem = parts[0].lower()
    args = [a.strip().lower() for a in parts[1].split(",")] if len(parts) > 1 else []
    if "" in args:
        raise AsmError(lineno, "empty operand: a comma too many")
    return mnem, args


def _cnt(tok, defines, lineno):
    n = _num(tok, defines, lineno)
    if not 1 <= n <= 16:
        raise AsmError(lineno, f"bit count must be 1-16, got {n}")
    return n & 0xF  # 16 encodes as 0


def _operand_bits(mnem, args, labels, defines, lineno):
    """Return (op, operand9) for one instruction."""
    def need(n):
        if len(args) != n:
            raise AsmError(lineno, f"'{mnem}' takes {n} operand(s), got {len(args)}"
                                   " (operands need commas; a delay is written in brackets: nop [3])")

    if mnem == "jmp":
        if len(args) == 1:
            cond, target = "", args[0]
        elif len(args) == 2:
            cond, target = args
        else:
            raise AsmError(lineno, "jmp takes [cond,] target")
        if cond not in JMP_COND:
            raise AsmError(lineno, f"unknown jmp condition '{cond}'")
        if target.split()[0] in JMP_COND and " " in target:
            raise AsmError(lineno, f"missing comma after the jmp condition in '{target}'")
        if target not in labels and target not in defines and re.match(r"[a-z_]\w*$", target):
            raise AsmError(lineno, f"unknown label '{target}'")
        addr = labels[target] if target in labels else _num(target, defines, lineno)
        if not 0 <= addr < IMEM_DEPTH:
            raise AsmError(lineno, f"jump target {addr} outside 0-{IMEM_DEPTH - 1}")
        return OP["jmp"], (JMP_COND[cond] << 6) | addr

    if mnem == "wait":
        # wait 0|1 gpio n  |  wait 0|1 pin n  |  wait 0|1 flag k  |  wait 0|1 pat
        toks = " ".join(args).split()
        if len(toks) < 2:
            raise AsmError(lineno, "wait needs: pol src [idx]")
        pol = _num(toks[0], defines, lineno)
        if pol not in (0, 1):
            raise AsmError(lineno, "wait polarity must be 0 or 1")
        src = toks[1]
        if src not in WAIT_SRC:
            raise AsmError(lineno, f"unknown wait source '{src}'")
        if src == "pat":
            if len(toks) != 2:
                raise AsmError(lineno, "wait pat takes no index")
            idx = 0
        else:
            if len(toks) != 3:
                raise AsmError(lineno, f"wait {src} needs an index")
            idx = _num(toks[2], defines, lineno)
            lim = 8 if src == "flag" else 16
            if not 0 <= idx < lim:
                raise AsmError(lineno, f"wait {src} index must be 0-{lim - 1}")
        return OP["wait"], (pol << 8) | (WAIT_SRC[src] << 6) | idx

    if mnem == "in":
        need(2)
        if args[0] not in IN_SRC:
            raise AsmError(lineno, f"unknown in source '{args[0]}'")
        return OP["in"], (IN_SRC[args[0]] << 6) | _cnt(args[1], defines, lineno)

    if mnem == "out":
        need(2)
        if args[0] not in OUT_DST:
            raise AsmError(lineno, f"unknown out destination '{args[0]}'")
        return OP["out"], (OUT_DST[args[0]] << 6) | _cnt(args[1], defines, lineno)

    if mnem in ("push", "pull"):
        toks = " ".join(args).split()
        cond = blk = None
        for t in toks:
            if (cond if t in ("iffull", "ifempty") else blk) is not None:
                raise AsmError(lineno, f"'{t}' repeats or contradicts an earlier {mnem} option")
            if t in ("iffull", "ifempty"):
                if (t == "iffull") != (mnem == "push"):
                    raise AsmError(lineno, f"'{t}' not valid for {mnem}")
                cond = 1
            elif t in ("block", "noblock"):
                blk = 1 if t == "block" else 0
            else:
                raise AsmError(lineno, f"unknown {mnem} option '{t}'")
        d = 1 if mnem == "pull" else 0
        return OP["pushpull"], (d << 8) | ((cond or 0) << 7) | ((1 if blk is None else blk) << 6)

    if mnem == "mov":
        need(2)
        dst, src = args
        op = 0
        if src.startswith("!") or src.startswith("~"):
            op, src = 1, src[1:].strip()
        elif src.startswith("::"):
            op, src = 2, src[2:].strip()
        if dst not in MOV_DST:
            raise AsmError(lineno, f"unknown mov destination '{dst}'")
        if src not in MOV_SRC:
            raise AsmError(lineno, f"unknown mov source '{src}'")
        return OP["mov"], (MOV_DST[dst] << 6) | (op << 4) | MOV_SRC[src]

    if mnem == "set":
        need(2)
        if args[0] not in SET_DST:
            raise AsmError(lineno, f"unknown set destination '{args[0]}'")
        v = _num(args[1], defines, lineno)
        if not 0 <= v <= 31:
            raise AsmError(lineno, "set value must be 0-31")
        return OP["set"], (SET_DST[args[0]] << 6) | v

    if mnem == "measure":
        if len(args) not in (1, 2):
            raise AsmError(lineno, "measure takes pin[, bit|bitinv|class]")
        pin = _num(args[0], defines, lineno)
        if not 0 <= pin <= 7:
            raise AsmError(lineno, "measure pin is relative to IN_BASE and must be 0-7")
        mode = args[1] if len(args) == 2 else ""
        if mode not in MEASURE_EMIT:
            raise AsmError(lineno, f"unknown measure emit mode '{mode}'")
        emit, inv = MEASURE_EMIT[mode]
        return OP["sys"], (SYS_SUB["measure"] << 6) | (inv << 5) | (emit << 3) | pin

    if mnem == "flag":
        need(2)
        if args[0] not in ("set", "clr"):
            raise AsmError(lineno, "flag takes set|clr, k")
        k = _num(args[1], defines, lineno)
        if not 0 <= k <= 7:
            raise AsmError(lineno, "flag index must be 0-7")
        return OP["sys"], (SYS_SUB["flag"] << 6) | ((1 if args[0] == "clr" else 0) << 5) | k

    if mnem == "resync":
        need(1)
        if args[0] not in ("full", "half"):
            raise AsmError(lineno, "resync takes full|half")
        return OP["sys"], (SYS_SUB["resync"] << 6) | ((1 if args[0] == "half" else 0) << 5)

    if mnem in ("halt", "nop"):
        need(0)
        return OP["sys"], SYS_SUB[mnem] << 6

    raise AsmError(lineno, f"unknown mnemonic '{mnem}'")


def assemble(text, overrides=None):
    """Two-pass assembly. Returns the program image as a dict.
    `overrides` ({name: value}) wins over any `.define` of the same name (CLI: -D NAME=VALUE)."""
    overrides = {k.lower(): v for k, v in (overrides or {}).items()}
    defines, labels = dict(overrides), {}
    name, side_count, origin = "prog", 0, 0
    wrap_bottom = wrap_top = None
    insns = []  # (lineno, body, side, delay)
    seen = set()  # directives and .define names used so far; each may appear once

    # pass 1: directives, labels, instruction list
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        while True:
            m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", line)
            if not m:
                break
            lab = m.group(1).lower()
            if lab in labels:
                raise AsmError(lineno, f"label '{lab}' defined twice")
            labels[lab] = origin + len(insns)
            line = m.group(2).strip()
        if not line:
            continue
        if line.startswith("."):
            parts = line.split()
            d = parts[0].lower()
            if d not in DIRECTIVES:
                raise AsmError(lineno, f"unknown directive '{d}'")
            if len(parts) - 1 != DIRECTIVES[d]:
                raise AsmError(lineno, f"{d} takes {DIRECTIVES[d]} value(s), got {len(parts) - 1}")
            if d == ".define" and not re.match(r"[A-Za-z_]\w*$", parts[1]):
                raise AsmError(lineno, f"'{parts[1]}' is not a name")
            once = f"{d} {parts[1].lower()}" if d == ".define" else d
            if once in seen:
                raise AsmError(lineno, f"'{once}' given twice")
            seen.add(once)
            if d == ".program":
                name = parts[1]
            elif d == ".side_set":
                side_count = _num(parts[1], defines, lineno)
                if side_count not in (0, 1, 2):
                    raise AsmError(lineno, ".side_set must be 0, 1 or 2")
            elif d == ".define":
                if parts[1].lower() not in overrides:
                    defines[parts[1].lower()] = _num(parts[2], defines, lineno)
            elif d == ".origin":
                if insns or labels or wrap_bottom is not None:
                    raise AsmError(lineno, ".origin must come before labels, .wrap_target and instructions")
                origin = _num(parts[1], defines, lineno)
                if not 0 <= origin < IMEM_DEPTH:
                    raise AsmError(lineno, f".origin must be 0-{IMEM_DEPTH - 1}")
            elif d == ".wrap_target":
                wrap_bottom = origin + len(insns)
            elif d == ".wrap":
                if not insns:
                    raise AsmError(lineno, ".wrap before any instruction")
                wrap_top = origin + len(insns) - 1
            continue
        if origin + len(insns) == IMEM_DEPTH:
            raise AsmError(lineno, f"program too long: IMEM holds {IMEM_DEPTH - origin} words from origin {origin}")
        m = _SUFFIX.match(line)
        insns.append((lineno, m.group("body").strip(), m.group("side"), m.group("delay")))

    last = len(text.splitlines())
    if not insns:
        raise AsmError(last, "no instructions")
    if wrap_bottom is None:
        wrap_bottom = origin
    if wrap_top is None:
        wrap_top = origin + len(insns) - 1
    if wrap_bottom > wrap_top:
        raise AsmError(last, f".wrap_target ({wrap_bottom}) must come before .wrap ({wrap_top})")
    for n in labels:
        if n in defines:
            raise AsmError(last, f"'{n}' is both a label and a .define")
    for n in overrides:
        if f".define {n}" not in seen:
            raise AsmError(last, f"-D {n}: the program has no .define of that name")

    # pass 2: encode
    max_delay = (1 << (4 - side_count)) - 1
    words = []
    for lineno, body, side, delay in insns:
        mnem, args = _operands(body, lineno)
        op, operand = _operand_bits(mnem, args, labels, defines, lineno)
        d = _num(delay, defines, lineno) if delay is not None else 0
        if not 0 <= d <= max_delay:
            raise AsmError(lineno, f"delay {d} exceeds {max_delay} (side_set {side_count})")
        if side_count and side is None:
            raise AsmError(lineno, f"'.side_set {side_count}' requires 'side v' on every instruction")
        if side is not None and not side_count:
            raise AsmError(lineno, "'side' used without .side_set")
        s = _num(side, defines, lineno) if side is not None else 0
        if side_count and not 0 <= s < (1 << side_count):
            raise AsmError(lineno, f"side value {s} does not fit {side_count} bit(s)")
        sd = (s << (4 - side_count)) | d
        words.append(_encode(op, sd, operand))

    return {
        "name": name,
        "origin": origin,
        "words": words,
        "wrap_bottom": wrap_bottom,
        "wrap_top": wrap_top,
        "side_count": side_count,
        "labels": labels,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="TOCK v0 assembler")
    ap.add_argument("src")
    ap.add_argument("-o", "--out", help="write JSON image here (default stdout)")
    ap.add_argument("--hex", action="store_true", help="print one hex word per line instead of JSON")
    ap.add_argument("-D", "--define", action="append", default=[], metavar="NAME=VALUE",
                    help="override a .define (repeatable)")
    a = ap.parse_args(argv)
    overrides = {}
    for d in a.define:
        k, _, v = d.partition("=")
        try:
            overrides[k] = int(v, 0)
        except ValueError:
            ap.error(f"-D needs NAME=NUMBER, got '{d}'")
    with open(a.src) as f:
        try:
            img = assemble(f.read(), overrides)
        except AsmError as e:
            print(f"{a.src}:{e}", file=sys.stderr)
            return 1
    text = "\n".join(f"{w:04x}" for w in img["words"]) + "\n" if a.hex else json.dumps(img, indent=2) + "\n"
    if a.out:
        with open(a.out, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

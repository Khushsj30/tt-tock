"""Summary of a Verilator coverage file: totals, then every line, branch and register bit not reached.

Both engines are one module, so a point counts as reached if either instance reaches it.
"""
import collections
import os
import re
import sys

points = collections.defaultdict(int)
for row in open(sys.argv[1], encoding="latin1"):
    m = re.match(r"C '(.*)' (\d+)$", row)
    if m:
        k = dict(part.split("\x02", 1) for part in m[1].split("\x01") if part)
        kind = k["page"].split("/")[0][2:]
        points[kind, os.path.basename(k["f"]), int(k["l"]), int(k["n"]), k["o"]] += int(m[2])

for kind in ("line", "branch", "toggle"):
    hits = [n > 0 for p, n in points.items() if p[0] == kind]
    print(f"{kind}: {sum(hits)} of {len(hits)} reached ({100 * sum(hits) / len(hits):.1f} %)")
print("\nnot reached:")
groups = collections.defaultdict(list)
for (kind, name, line, _, what), n in sorted(points.items()):
    if not n:
        groups[kind, name, line].append(what)
for (kind, name, line), what in groups.items():
    print(f"  {kind:7}{name}:{line}  {', '.join(what)[:110]}")

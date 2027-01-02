#!/usr/bin/env python3
"""What exactly was built, with which tools, and the timing in every corner. One Markdown page from a finished build:

    python3 tools/freeze_report.py runs/wokwi > docs/freeze/<commit>.md

The `gds` workflow prints it after every build. The page of the `rtl-freeze` tag goes into docs/freeze/, because
GitHub deletes the files of a build after some weeks.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys

CORNER = re.compile(r"^timing__(setup|hold)__(ws|wns|tns)__corner:(.+)$")
CHECKS = ("timing__setup_vio__count", "timing__hold_vio__count", "design__max_slew_violation__count",
          "design__max_cap_violation__count", "route__drc_errors", "magic__drc_error__count", "design__lvs_error__count",
          "antenna__violating__nets", "design__instance__count", "design__instance__utilization", "route__wirelength")
# tool: (pattern, files that print it)
TOOLS = {"Yosys": (r"Yosys \d[^\n(]*\(git sha1 \w+[^)\n]*\)?", "*-yosys-synthesis/*.log"),
         "OpenROAD": (r"^OpenROAD \S+.*", "*-openroad-*/*.log"),
         "Magic": (r"Magic \d+\.\d+ revision \d+", "*-magic-*/*.log"),
         "Netgen": (r"Netgen \d+\.\d+\.\d+", "*-netgen-lvs/*.log")}


def read(path):
    with open(path, errors="replace") as f:
        return f.read()


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
                     + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def timing(metrics):
    """{corner: {"setup": worst slack, "hold": ..., "setup tns": ..., "hold tns": ...}} in ns"""
    out = {}
    for key, v in metrics.items():
        m = CORNER.match(key)
        if m and m[2] != "wns":
            out.setdefault(m[3], {})[m[1] + (" tns" if m[2] == "tns" else "")] = v
    return out


def tool_versions(run):
    found = {}
    for tool, (pattern, files) in TOOLS.items():
        hits = [re.search(pattern, read(p), re.M) for p in sorted(glob.glob(os.path.join(run, files)))]
        found[tool] = next((h[0].strip() for h in hits if h), "not printed in the logs: the one in the flow's image, ghcr.io/librelane/librelane")
    return found


def git(*args, cwd="."):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def constraints(text):
    """The .sdc file without comments. Lines that differ only in the port become one."""
    text = re.sub(r"\\\n\s*", "", text)
    count = {}
    for line in text.split("\n"):
        if line.strip() and not line.startswith("#"):
            line = re.sub(r"\[get_ports (?!\{?clk\b)(\{[^}]*\}|[^\]]*)\]", "[each port]", line)
            count[line] = count.get(line, 0) + 1
    return [x + (f"    ;# x {n}" if n > 1 else "") for x, n in count.items()]


def report(run, root="."):
    metrics = json.loads(read(os.path.join(run, "final", "metrics.json")))
    config = json.loads(read(os.path.join(run, "resolved.json")))
    pdk = re.search(r"versions/([0-9a-f]{40})", json.dumps(config))
    period = float(config["CLOCK_PERIOD"])
    corners = timing(metrics)
    if not corners:
        raise SystemExit("no timing per corner in final/metrics.json")
    out = [f"# Build of {git('rev-parse', 'HEAD', cwd=root)}", "", "## Tools", "",
           table(("What", "Version"), [
               ("Flow (LibreLane)", config.get("meta", {}).get("librelane_version")
                or config.get("meta", {}).get("openlane_version") or "not in resolved.json"),
               *tool_versions(run).items(),
               ("PDK", f"{config.get('PDK')}, {pdk[1] if pdk else 'version not found'}"),
               ("Standard cells", config.get("STD_CELL_LIBRARY")),
               ("Tiny Tapeout tools (`tt/`)", git("rev-parse", "HEAD", cwd=os.path.join(root, "tt"))
                if os.path.isdir(os.path.join(root, "tt", ".git")) else "unknown")]),
           "", "## Timing after routing, with extracted wires", "",
           f"Clock period {period} ns ({1000 / period:.1f} MHz). Slack in ns; positive = met.", "",
           table(("Corner", "Worst setup slack", "Worst hold slack", "Setup TNS", "Hold TNS"),
                 [(c, *(round(float(t[k]), 3) if k in t else "missing" for k in ("setup", "hold", "setup tns", "hold tns")))
                  for c, t in sorted(corners.items())]),
           "", "## Checks", "", table(("Metric", "Value"), [(k, metrics.get(k, "not reported")) for k in CHECKS]),
           "", "## Constraints", ""]
    sdc = sorted(glob.glob(os.path.join(run, "final", "sdc", "*.sdc"))
                 or glob.glob(os.path.join(run, "*-openroad-stapostpnr", "nom_slow*", "resolved.sdc")))
    lines = constraints(read(sdc[0])) if sdc else []
    out += ["```tcl", *(lines or ["no .sdc file found"]), "```", "",
            "## Files", "", table(("File", "SHA-256"), [
                (os.path.relpath(p, root), f"`{sha256(p)}`") for p in [
                    *sorted(glob.glob(os.path.join(root, "src", "*"))), os.path.join(root, "info.yaml"),
                    *sorted(glob.glob(os.path.join(run, "final", "gds", "*.gds"))),
                    *sorted(glob.glob(os.path.join(run, "final", "nl", "*.v"))), *sdc[:1]] if os.path.isfile(p)])]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(report(sys.argv[1]), end="")

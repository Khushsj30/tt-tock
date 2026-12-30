#!/usr/bin/env bash
# setup_tools.sh: one-shot, idempotent toolchain setup for the TOCK repo (Ubuntu 24.04: Claude cloud session or WSL2).
# Safe to run again: it skips anything already installed.
#
#   bash scripts/setup_tools.sh --cloud    # everything Claude needs: simulators, cocotb, SymbiYosys, sigrok; no GUI tools
#   bash scripts/setup_tools.sh            # optional local use: git, make, Icarus, Verilator, GTKWave, cocotb/pytest
#   bash scripts/setup_tools.sh --formal   # + OSS CAD Suite (Yosys, SymbiYosys), 719 MB download
#   bash scripts/setup_tools.sh --sigrok   # + sigrok-cli for independent protocol decode
#
# Versions follow the template (ttihp-verilog-template main, 3 Dec 2026):
#   test/requirements.txt: cocotb==2.1.0, pytest==8.4.2; CI uses Python 3.11. The gl_test action uses Icarus 13.0; Ubuntu 24.04 has 12.0.
# Hardening (LibreLane) runs in GitHub Actions, not here.
set -euo pipefail

VENV="${TOCK_VENV:-$HOME/.venvs/tock}"
OSS_DATE="2026-11-23"   # pinned OSS CAD Suite release (>= 2 weeks old when chosen)
OSS_DIR="$HOME/tools/oss-cad-suite"
WANT_FORMAL=0; WANT_SIGROK=0; WANT_GUI=1
for a in "$@"; do
  case "$a" in
    --cloud)  WANT_FORMAL=1; WANT_SIGROK=1; WANT_GUI=0 ;;
    --formal) WANT_FORMAL=1 ;;
    --sigrok) WANT_SIGROK=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $a"; exit 2 ;;
  esac
done

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '    \033[32mok\033[0m  %s\n' "$*"; }
warn() { printf '    \033[33m!!\033[0m  %s\n' "$*"; }

# ---- 0. where are we --------------------------------------------------------
say "Checking environment"
if grep -qi microsoft /proc/version 2>/dev/null; then ok "running under WSL"; else warn "not WSL (fine on plain Linux)"; fi
. /etc/os-release; ok "$PRETTY_NAME"
[ "${VERSION_ID:-}" = "24.04" ] || warn "tested on Ubuntu 24.04; you have ${VERSION_ID:-unknown}"
case "$(pwd)" in /mnt/c/*|/mnt/d/*) warn "you are on the Windows filesystem ($(pwd)). Clone the repo under ~ instead: it is ~10x faster for builds." ;; esac

# ---- 1. apt packages --------------------------------------------------------
say "System packages (apt)"
PKGS=(git make build-essential curl ca-certificates iverilog verilator python3 python3-venv python3-pip)
[ $WANT_GUI -eq 1 ] && PKGS+=(gtkwave)
[ $WANT_SIGROK -eq 1 ] && PKGS+=(sigrok-cli)
MISSING=()
for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || MISSING+=("$p"); done
if [ ${#MISSING[@]} -gt 0 ]; then
  echo "    installing: ${MISSING[*]}"
  sudo apt-get update -y
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${MISSING[@]}"
else
  ok "all present"
fi

# ---- 2. Python venv + cocotb ------------------------------------------------
say "Python venv at $VENV"
[ -d "$VENV" ] || python3 -m venv "$VENV"
# shellcheck disable=SC1091
. "$VENV/bin/activate"
python -m pip install --quiet --upgrade pip
REQ="test/requirements.txt"
if [ -f "$REQ" ]; then
  python -m pip install --quiet -r "$REQ"; ok "installed from $REQ"
else
  python -m pip install --quiet "cocotb==2.1.0" "pytest==8.4.2"; ok "installed pinned cocotb/pytest (no $REQ here)"
fi
PYV=$(python -c 'import sys;print("%d.%d"%sys.version_info[:2])')
[ "$PYV" = "3.11" ] || warn "local Python is $PYV, CI uses 3.11. Fine for cocotb 2.1; if a test differs only in CI, suspect this first."

# auto-activate the venv in new shells (once)
if ! grep -q "TOCK venv" "$HOME/.bashrc"; then
  printf '\n# TOCK venv\n[ -f "%s/bin/activate" ] && . "%s/bin/activate"\n' "$VENV" "$VENV" >> "$HOME/.bashrc"
  ok "added venv activation to ~/.bashrc"
fi

# ---- 3. optional: OSS CAD Suite for formal ---------------------------------
if [ $WANT_FORMAL -eq 1 ]; then
  say "OSS CAD Suite $OSS_DATE (Yosys + SymbiYosys)"
  if [ -x "$OSS_DIR/bin/sby" ]; then
    ok "already installed in $OSS_DIR"
  else
    mkdir -p "$HOME/tools"
    TGZ="oss-cad-suite-linux-x64-${OSS_DATE//-/}.tgz"
    curl -fL --retry 5 -C - -o "$HOME/tools/$TGZ" \
      "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/$OSS_DATE/$TGZ"
    tar -xzf "$HOME/tools/$TGZ" -C "$HOME/tools"
    rm -f "$HOME/tools/$TGZ"
    ok "installed to $OSS_DIR"
  fi
  # Do NOT put OSS CAD Suite first on PATH: its vvp wrapper sets PYTHONHOME and breaks cocotb.
  # Expose only the formal tools, through a function.
  # Expose only the formal tools, through a small wrapper: formal sby ..., formal yosys ...
  mkdir -p "$HOME/.local/bin"
  printf '#!/bin/sh\nPATH="%s/bin:$PATH" exec "$@"\n' "$OSS_DIR" > "$HOME/.local/bin/formal"
  chmod +x "$HOME/.local/bin/formal"; ok "formal wrapper in ~/.local/bin"
fi

# ---- 4. versions ------------------------------------------------------------
say "Versions"
v() { printf '    %-12s %s\n' "$1" "$2"; }
v git        "$(git --version | awk '{print $3}')"
v make       "$(make --version | head -1 | awk '{print $3}')"
v iverilog   "$(iverilog -V 2>/dev/null | head -1 | sed 's/Icarus Verilog version //')"
v verilator  "$(verilator --version | awk '{print $2}')"
v python     "$(python --version | awk '{print $2}') ($VENV)"
v cocotb     "$(python -c 'import cocotb;print(cocotb.__version__)')"
v pytest     "$(python -m pytest --version 2>&1 | awk '{print $2}')"
if [ -x "$OSS_DIR/bin/sby" ]; then
  v yosys "$("$OSS_DIR/bin/yosys" -V | awk '{print $2}')"
  v sby   "installed ($OSS_DATE)"
else
  v sby   "not installed (run with --formal)"
fi
command -v sigrok-cli >/dev/null && v sigrok-cli "$(sigrok-cli --version | head -1 | awk '{print $2}')" || v sigrok-cli "not installed (run with --sigrok)"

# ---- 5. smoke tests ---------------------------------------------------------
FAIL=0
if [ -d tools/tests ]; then
  say "Smoke test: tools/tests"
  python -m pytest tools/tests -q | tail -1 || FAIL=1
fi
if [ -f test/Makefile ]; then
  say "Smoke test: template cocotb test (RTL)"
  ( cd test && make -s clean >/dev/null 2>&1; make -s >/tmp/tock_make.log 2>&1 && python -m cocotb_tools.check_results results.xml && ok "cocotb RTL test passed" ) \
    || { warn "cocotb test failed: see /tmp/tock_make.log"; FAIL=1; }
fi

SMK=$(mktemp -d)
cat > "$SMK/cnt.v" <<'EOF'
`default_nettype none
module cnt(input wire clk, input wire rst_n, output reg [3:0] q);
  always @(posedge clk) if (!rst_n) q <= 0; else if (q == 4'd9) q <= 0; else q <= q + 4'd1;
`ifdef FORMAL
  reg seen = 0;
  always @(posedge clk) seen <= 1;
  always @* if (!seen) assume(!rst_n);
  always @(posedge clk) if (seen) assert(q <= 9);
`endif
endmodule
EOF
say "Smoke test: Verilator lint"
verilator --lint-only -Wall "$SMK/cnt.v" && ok "lint clean" || { warn "Verilator failed"; FAIL=1; }
if [ -x "$OSS_DIR/bin/sby" ]; then
  say "Smoke test: SymbiYosys proof"
  printf '[options]\nmode prove\ndepth 5\n[engines]\nsmtbmc\n[script]\nread -formal cnt.v\nprep -top cnt\n[files]\n%s/cnt.v\n' "$SMK" > "$SMK/cnt.sby"
  if PATH="$OSS_DIR/bin:$PATH" sby -f -d "$SMK/out" "$SMK/cnt.sby" >"$SMK/sby.log" 2>&1; then ok "proved by k-induction"; else warn "SymbiYosys failed: $SMK/sby.log"; FAIL=1; fi
fi
if command -v sigrok-cli >/dev/null; then
  say "Smoke test: sigrok UART decode"
  # raw samples, not VCD: sigrok-cli 0.7.2 silently reads nothing from small Icarus VCDs
  python - "$SMK/u.bin" <<'EOF'
import sys
bits = [1] * 3 + [0] + [0x55 >> i & 1 for i in range(8)] + [1] * 3
open(sys.argv[1], "wb").write(b"".join(bytes([b]) * 87 for b in bits))
EOF
  GOT=$(sigrok-cli -i "$SMK/u.bin" -I binary:numchannels=1:samplerate=10000000 -P uart:rx=0:baudrate=115200 -A uart=rx-data 2>/dev/null || true)
  case "$GOT" in *55*) ok "decoded 0x55" ;; *) warn "sigrok decoded '$GOT', expected 55"; FAIL=1 ;; esac
fi

[ $FAIL -eq 0 ] || { say "Finished with failures (see !! above)"; exit 1; }
say "Done. Open a new terminal (or run: source ~/.bashrc) so the venv is active."

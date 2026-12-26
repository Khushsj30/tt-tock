#!/bin/bash
# RTL line coverage (verification-plan.md layer 10).
#   bash test/coverage/run_coverage.sh OUTDIR RECORDING...
# Recordings come from the normal tests: make WAVES=no PLUSARGS=+record=FILE
set -e
here=$(cd "$(dirname "$0")" && pwd); out=$(mkdir -p "$1" && cd "$1" && pwd); shift
verilator --cc --exe --build --coverage-line --coverage-toggle -O3 -Mdir "$out/obj" \
  --top-module tt_um_khushsj30_tock "$here"/../../src/*.v "$here/replay_main.cpp" -o replay > "$out/build.log" 2>&1 \
  || { tail -20 "$out/build.log"; exit 1; }
"$out/obj/replay" "$out/coverage.dat" "$@"
rm -rf "$out/annotated"
verilator_coverage --annotate "$out/annotated" --annotate-min 1 --annotate-all "$out/coverage.dat" | tail -2
python3 -I "$here/summary.py" "$out/coverage.dat"

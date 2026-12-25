#!/usr/bin/env bash
# Random lockstep in parallel: ./run_lockstep.sh [seeds] [jobs] [extra make args]
# Example: ./run_lockstep.sh 1000 4
set -euo pipefail
cd "$(dirname "$0")"
seeds=${1:-1000}; jobs=${2:-4}; shift $(( $# < 2 ? $# : 2 ))
per=$(( (seeds + jobs - 1) / jobs ))
pids=()
for i in $(seq 0 $((jobs - 1))); do
  SHARD="_s$i" FIRST_SEED=$((i * per)) SEEDS=$per COCOTB_TEST_MODULES=test_lockstep \
    make WAVES=no "$@" > "lockstep_s$i.log" 2>&1 &
  pids+=($!)
done
bad=0
for i in "${!pids[@]}"; do
  # cocotb's make can exit 0 on a failed test, so read the results file too
  if ! wait "${pids[$i]}" || grep -q "<failure" "results_s$i.xml"; then
    bad=1; echo "shard $i FAILED:"; grep -E "seed [0-9]+:|replay:|rror" "lockstep_s$i.log" | head -5
  fi
done
[ $bad = 0 ] && echo "lockstep: $((per * jobs)) seeds, 0 mismatches"
exit $bad

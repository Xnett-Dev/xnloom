#!/bin/sh
# The whole benchmark: every case of evals/run.py, every harness, three runs each, one run at a time. It takes hours and keeps
# the model server busy all that time: start it when nobody else needs the server.
#
#   export BENCH_URL=http://127.0.0.1:8080/v1 BENCH_MODEL=my-model     # BENCH_KEY too, when the server needs one
#   export BENCH_MODEL_LABEL="Qwen 4 35B-A3B, IQ4_XS, llama.cpp" BENCH_HARDWARE="Apple Silicon Mac"
#   bench/setup.sh                    # first, and again after a new commit of xnloom
#   BENCH_OUT=~/bench bench/full-run.sh                 # results in $BENCH_OUT/<date>/
#
# Extra arguments go to bench/run.py (for example --harness xnloom,aider). BENCH_REPEAT and BENCH_TIMEOUT change the
# number of runs (3) and the seconds one turn may take (900).
set -eu
: "${BENCH_URL:?set BENCH_URL to the model server, ending in /v1}"
: "${BENCH_MODEL:?set BENCH_MODEL to the model under test}"
here=$(cd "$(dirname "$0")/.." && pwd)
tools=${BENCH_TOOLS:-$HOME/.local/share/xnloom-bench/tools}
out=${BENCH_OUT:-$here/bench/results}/$(date +%Y-%m-%d)
mkdir -p "$out"
cd "$here"
"$tools/xnloom/bin/python" -m bench.run --out "$out" --repeat "${BENCH_REPEAT:-3}" --timeout "${BENCH_TIMEOUT:-900}" "$@" 2>&1 | tee -a "$out/run.log"
"$tools/xnloom/bin/python" -m bench.table "$out/results.json" > "$out/table.md"
echo "table: $out/table.md   (into the README: python -m bench.table $out/results.json --readme README.md)"

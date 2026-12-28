#!/usr/bin/env bash
# The gate of milestone M2: K-Means and logistic regression with 4 drivers on the compose stack, and
# valid run records. Also runs a WordCount and `allocate`. It deletes the results of the stack at the end, so it
# refuses to start while a stack exists.
# PYTHON names an interpreter with the packages in requirements.txt.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
python="${PYTHON:-python3}"
stack=docker/compose/stack.sh
if [ -n "$(docker ps -aq --filter label=com.docker.compose.project=mdspark)$(docker volume ls -q \
  --filter label=com.docker.compose.project=mdspark)" ]; then
  echo "a stack with possible results exists; run '$stack down --volumes' first" >&2
  exit 1
fi
work="$(mktemp -d)"
finish() {
  local status=$?
  if [ "$status" != 0 ]; then
    echo "the gate failed; state of the stack:" >&2
    $stack compose ps -a >&2 || true
    $stack compose logs --tail 40 nfs predictor driver >&2 || true
    ss -ltn >&2 || true
  fi
  $stack down --volumes || true
  rm -rf "$work"
}
trap finish EXIT

INPUT_DIR="$work/input"
export INPUT_DIR DRIVERS=4
"$python" datasets/generate.py small "$INPUT_DIR"
$stack up
$stack compose exec -T predictor python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz')"

job() { # workload, file, options
  local name="$1" file="$2"; shift 2
  echo "== $name"
  $stack run --workload "$name" --input "/data/input/$file" --output "/data/results/gate-$name" \
    --experiment M2-gate "$@"
}
job kmeans blobs.csv --k 4 --max-iter 20
job logreg classes.csv --max-iter 20
job wordcount words.txt

echo "== allocate"
$stack allocate --workload kmeans --k 4 --input /data/input/blobs.csv > "$work/allocation.json"
cat "$work/allocation.json"
# The predictor has no model yet, so the limits must be the static ones.
"$python" - "$work/allocation.json" <<'PY'
import json
import sys

allocation = json.load(open(sys.argv[1]))
assert allocation["source"] == "fallback" and "503" in allocation["reason"], allocation
assert (allocation["cpu"], allocation["memory_mib"]) == (2, 1024), allocation
PY

$stack results > "$work/runs.jsonl"
"$python" bin/check-records.py "$work/runs.jsonl" --drivers 4 --succeeded 3 --datasets "$INPUT_DIR"
echo "the M2 gate passed"

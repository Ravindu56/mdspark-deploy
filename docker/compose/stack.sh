#!/usr/bin/env bash
# The development stack on this host:
#   stack.sh up               starts the NFS server, the predictor and the drivers
#   stack.sh allocate ARGS... prints the predicted limits for the drivers of a job, as JSON
#   stack.sh run ARGS...      runs a job, for example: run --workload wordcount --input ...
#   stack.sh results          prints the run records of all jobs
#   stack.sh down             stops everything; keeps the results
#   stack.sh down --volumes   stops everything and deletes the results
#   stack.sh compose ARGS...  any other docker compose command
#
# Settings: DRIVERS (4), DRIVER_CPUS (2), DRIVER_MEMORY_MIB (1024), DRIVER_HEAP_MIB (half of that),
# DRIVER_CORES (Spark cores; DRIVER_CPUS rounded down), NFS_PORT (12049), INPUT_DIR (datasets/data),
# PREDICTOR_URL. Use the same values for `up` and `run`.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../.." && pwd)"
. "$root/versions.env"

export FRAMEWORK_TAG="${FRAMEWORK_COMMIT::12}" PREDICTOR_TAG="${PREDICTOR_COMMIT::12}"
DEPLOY_VERSION="$(git -C "$root" describe --always --dirty --abbrev=12)"
NODE="$(hostname)"
export DEPLOY_VERSION NODE
export DRIVERS="${DRIVERS:-4}" DRIVER_CPUS="${DRIVER_CPUS:-2}"
export DRIVER_MEMORY_MIB="${DRIVER_MEMORY_MIB:-1024}"
export DRIVER_HEAP_MIB="${DRIVER_HEAP_MIB:-$((DRIVER_MEMORY_MIB / 2))}"
# Spark cores of a driver: a whole number, while the limit may be a fraction.
DRIVER_CORES="${DRIVER_CORES:-$(awk -v cpus="$DRIVER_CPUS" 'BEGIN { print (cpus < 1 ? 1 : int(cpus)) }')}"
export DRIVER_CORES
export INPUT_DIR="${INPUT_DIR:-$root/datasets/data}" KEY_DIR="$here/.key/job"
DRIVER_HOSTS="$(for i in $(seq "$DRIVERS"); do echo "mdspark-driver-$i"; done | paste -sd,)"
export DRIVER_HOSTS

compose() { docker compose --progress quiet -f "$here/compose.yml" "$@"; }

# Starts all but the drivers.
prepare() {
  if [ ! -f "$KEY_DIR/id" ]; then
    # Containers read the key as UID 1000, which may differ from this user. So the key itself is
    # readable by everyone, inside a folder that only this user can enter.
    install -d -m 700 "$here/.key"
    install -d -m 755 "$KEY_DIR"
    ssh-keygen -q -t ed25519 -N '' -C mdspark-stack -f "$KEY_DIR/id.new"
    chmod 644 "$KEY_DIR/id.new"
    mv "$KEY_DIR/id.new" "$KEY_DIR/id"
  fi
  compose up -d --build --wait nfs predictor
}

command="${1:-}"
[ $# -eq 0 ] || shift
case "$command" in
  up)
    [ -d "$INPUT_DIR" ] || { echo "no datasets in $INPUT_DIR; see datasets/README.md" >&2; exit 1; }
    prepare
    # Creating a driver mounts the NFS volumes, so the server must run by now. Some versions of
    # Compose would create it again here without --no-deps.
    compose up -d --no-deps driver
    ;;
  run) compose run --rm -T coordinator coordinator run "$@" < /dev/null ;;
  allocate)
    prepare >&2
    compose run --rm -T coordinator allocate "$@" --drivers "$DRIVERS" --cores "$DRIVER_CORES" \
      --predictor "${PREDICTOR_URL:-http://predictor:8000}" \
      --fallback-cpu "$DRIVER_CPUS" --fallback-memory-mib "$DRIVER_MEMORY_MIB" < /dev/null
    ;;
  results) compose run --rm -T coordinator \
    find /data/results -name runs.jsonl -exec cat {} + < /dev/null ;;
  down) compose --profile job down --timeout 2 "$@" ;;
  compose) compose "$@" ;;
  *) sed -n '2,14s/^# \{0,1\}//p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac

#!/usr/bin/env bash
# The stack on several hosts. Run it on the Swarm manager:
#   stack.sh up               starts the NFS server, the predictor and the drivers; also applies
#                             changed settings to a running stack
#   stack.sh check            compares the drivers' hosts: swap, clocks and network
#   stack.sh run ARGS...      runs a job, for example: --workload wordcount --input ...
#   stack.sh cat FILE         prints a file from the results, for example demo/runs.jsonl
#   stack.sh results          prints the run records of all jobs
#   stack.sh down             stops everything; keeps the results
#   stack.sh config           checks the stack files
#
# Settings: DRIVERS (4), DRIVER_CPUS (2), DRIVER_MEMORY_MIB (1024), DRIVER_HEAP_MIB (half of that),
# DRIVERS_PER_NODE (an even share), COORDINATOR_HEAP_MIB (512), INPUT_DIR (datasets/data),
# NFS_PORT (2049), SWARM_SUBNET (10.77.0.0/24). Use the same values for `up` and `run`.
# ALLOW_SWAP=1 lets `check` pass while swap is on, for development runs only.
# docker/swarm/swarm.env describes the hosts; see swarm.env.example and docs/swarm.md.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../.." && pwd)"
. "$root/versions.env"
. "$here/settings.sh"

export FRAMEWORK_TAG="${FRAMEWORK_COMMIT::12}" PREDICTOR_TAG="${PREDICTOR_COMMIT::12}"
DEPLOY_VERSION="$(git -C "$root" describe --always --dirty --abbrev=12)"
NODE="$(hostname)"
export DEPLOY_VERSION NODE
export DRIVERS="${DRIVERS:-4}" DRIVER_CPUS="${DRIVER_CPUS:-2}"
export DRIVER_MEMORY_MIB="${DRIVER_MEMORY_MIB:-1024}"
export DRIVER_HEAP_MIB="${DRIVER_HEAP_MIB:-$((DRIVER_MEMORY_MIB / 2))}"
export COORDINATOR_HEAP_MIB="${COORDINATOR_HEAP_MIB:-512}"
export COORDINATOR_MEMORY_MIB="${COORDINATOR_MEMORY_MIB:-$((COORDINATOR_HEAP_MIB + 768))}"
export INPUT_DIR="${INPUT_DIR:-$root/datasets/data}" KEY_DIR="$here/.key/job"
export NFS_PORT="${NFS_PORT:-2049}" SWARM_SUBNET="${SWARM_SUBNET:-10.77.0.0/24}"
stack=mdspark

fail() { echo "stack.sh: $*" >&2; exit 1; }
manager() { docker compose --progress quiet -f "$here/manager.yml" "$@"; }
running() { docker service ps -q --filter desired-state=running "${stack}_driver"; }

create_key() {
  if [ ! -f "$KEY_DIR/id" ]; then
    # As in docker/compose/stack.sh: readable for UID 1000, in a folder only this user can enter.
    install -d -m 700 "$here/.key"
    install -d -m 755 "$KEY_DIR"
    ssh-keygen -q -t ed25519 -N '' -C mdspark-swarm -f "$KEY_DIR/id.new"
    chmod 644 "$KEY_DIR/id.new"
    mv "$KEY_DIR/id.new" "$KEY_DIR/id"
  fi
}

# A secret cannot be changed, so its name depends on the key.
set_secret() {
  create_key
  SSH_SECRET="mdspark-ssh-$(sha256sum "$KEY_DIR/id" | cut -c1-12)"
  export SSH_SECRET
}

# One address per driver in the drivers' network, in the order of the replicas.
set_hosts() {
  local tasks
  mapfile -t tasks < <(running)
  [ "${#tasks[@]}" = "$DRIVERS" ] ||
    fail "${#tasks[@]} drivers exist, but DRIVERS is $DRIVERS; run '$0 up' with the same settings"
  DRIVER_HOSTS="$(docker inspect --format '{{.Slot}} {{range .NetworksAttachments}}{{if eq .Network.Spec.Name "mdspark"}}{{index .Addresses 0}}{{end}}{{end}}' \
    "${tasks[@]}" | sort -n | sed 's/.* //; s|/.*||' | paste -sd,)"
  export DRIVER_HOSTS
}

wait_for_drivers() {
  local count=0 deadline=$((SECONDS + ${START_TIMEOUT:-180}))
  while [ "$SECONDS" -lt "$deadline" ]; do
    # Only tasks with the current settings: an update replaces the drivers one after the other.
    count="$(docker service ps --filter desired-state=running --format '{{.CurrentState}}' \
      "${stack}_driver" | grep -c '^Running' || true)"
    case "$(docker service inspect --format '{{if .UpdateStatus}}{{.UpdateStatus.State}}{{end}}' \
      "${stack}_driver")" in
      updating) count=0 ;;
      paused) break ;;
    esac
    [ "$count" != "$DRIVERS" ] || return 0
    sleep 2
  done
  docker service ps --no-trunc "${stack}_driver" >&2
  fail "only $count of $DRIVERS drivers are running"
}

create_volumes() {
  local name
  for name in shared results; do
    docker volume create --driver local --opt type=nfs --opt "device=:/$name" \
      --opt "o=addr=$NFS_ADDR,port=$NFS_PORT,vers=4.0,soft,timeo=100" \
      "mdspark-$name-$NFS_ADDR" > /dev/null
  done
}

up() {
  local nodes
  [ -d "$INPUT_DIR" ] || fail "no datasets in $INPUT_DIR; see datasets/README.md"
  [ "$(docker info --format '{{.Swarm.ControlAvailable}}')" = true ] ||
    fail "this host is not a Swarm manager; see docs/swarm.md"
  nodes="$(docker node ls -q | xargs docker node inspect --format \
    '{{if and (eq (index .Spec.Labels "mdspark.driver") "true") (eq .Spec.Availability "active") (eq .Status.State "ready")}}{{.ID}}{{end}}' |
    grep -c . || true)"
  [ "$nodes" -gt 0 ] || fail "no ready node has the label mdspark.driver=true; see docs/swarm.md"
  export DRIVERS_PER_NODE="${DRIVERS_PER_NODE:-$(((DRIVERS + nodes - 1) / nodes))}"

  set_secret
  docker secret inspect "$SSH_SECRET" > /dev/null 2>&1 ||
    docker secret create "$SSH_SECRET" "$KEY_DIR/id" > /dev/null
  docker network inspect mdspark > /dev/null 2>&1 ||
    docker network create --driver overlay --attachable --subnet "$SWARM_SUBNET" mdspark > /dev/null
  [ "$(docker network inspect --format '{{(index .IPAM.Config 0).Subnet}}' mdspark)" = "$SWARM_SUBNET" ] ||
    fail "the network mdspark has another subnet than $SWARM_SUBNET"

  create_volumes
  manager up -d --build --wait nfs
  # Images are not in a registry: distribute.sh puts them on the nodes.
  docker stack deploy --detach=true --resolve-image never -c "$here/stack.yml" "$stack"
  wait_for_drivers
  echo "$DRIVERS drivers run on $nodes nodes, at most $DRIVERS_PER_NODE on each"
}

# Asks every driver over SSH, so it also tests the way that mpirun takes.
check() {
  set_hosts
  manager run --rm -T --entrypoint bash -e "HOSTS=$DRIVER_HOSTS" -e "MANAGER=$NODE" -e ALLOW_SWAP \
    coordinator -s < "$here/check-nodes.sh"
}

command="${1:-}"
[ $# -eq 0 ] || shift
case "$command" in
  up) up ;;
  check) check ;;
  run)
    set_hosts
    manager run --rm -T coordinator coordinator run "$@" < /dev/null
    ;;
  cat) manager run --rm -T coordinator cat "/data/results/${1:?which file?}" < /dev/null ;;
  results) manager run --rm -T coordinator \
    find /data/results -name runs.jsonl -exec cat {} + < /dev/null ;;
  down)
    docker stack rm "$stack"
    # The nodes unmount the NFS volumes when their drivers are gone. Only then may the server stop.
    for _ in $(seq 60); do
      [ -n "$(docker ps -aq --filter "label=com.docker.stack.namespace=$stack")$(docker stack ps -q \
        "$stack" 2> /dev/null)" ] || break
      sleep 1
    done
    manager --profile job down --remove-orphans --timeout 10
    ;;
  config)
    export SSH_SECRET=example DRIVERS_PER_NODE="${DRIVERS_PER_NODE:-2}"
    docker stack config -c "$here/stack.yml" > /dev/null
    manager --profile job config --quiet
    ;;
  *) sed -n '2,18s/^# \{0,1\}//p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac

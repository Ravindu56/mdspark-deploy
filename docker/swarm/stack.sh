#!/usr/bin/env bash
# The stack on several hosts. Run it on the Swarm manager:
#   stack.sh up               starts the NFS server, the predictor and new drivers
#   stack.sh check            checks every driver: swap limit, clock and network
#   stack.sh allocate ARGS... asks the predictor for the limits of the drivers of a job, and prints
#                             them as JSON. ARGS are those of the run
#   stack.sh run ARGS...      runs a job, for example: --workload wordcount --input ...
#   stack.sh put FILE         writes its input to a file in the results
#   stack.sh cat FILE         prints a file from the results, for example demo/runs.jsonl
#   stack.sh results          prints the run records of all jobs
#   stack.sh down             stops everything; keeps the results
#   stack.sh config           checks manager.yml
#
# Settings: DRIVERS (4), DRIVER_CPUS (2), DRIVER_MEMORY_MIB (1024), DRIVER_HEAP_MIB (half of that),
# DRIVER_CORES (Spark cores; DRIVER_CPUS rounded down), DRIVERS_PER_NODE (an even share),
# COORDINATOR_HEAP_MIB (512), INPUT_DIR (datasets/data), NFS_PORT (2049),
# SWARM_SUBNET (10.77.0.0/24), PREDICTOR_URL. Use the same values for `up` and `run`.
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
# Spark cores of a driver: a whole number, while the limit may be a fraction.
DRIVER_CORES="${DRIVER_CORES:-$(awk -v cpus="$DRIVER_CPUS" 'BEGIN { print (cpus < 1 ? 1 : int(cpus)) }')}"
export DRIVER_CORES
export COORDINATOR_HEAP_MIB="${COORDINATOR_HEAP_MIB:-512}"
export COORDINATOR_MEMORY_MIB="${COORDINATOR_MEMORY_MIB:-$((COORDINATOR_HEAP_MIB + 768))}"
export INPUT_DIR="${INPUT_DIR:-$root/datasets/data}" KEY_DIR="$here/.key/job"
export NFS_PORT="${NFS_PORT:-2049}" SWARM_SUBNET="${SWARM_SUBNET:-10.77.0.0/24}"
service=mdspark_driver

fail() { echo "stack.sh: $*" >&2; exit 1; }
manager() { docker compose --progress quiet -f "$here/manager.yml" "$@"; }
running() { docker service ps -q --filter desired-state=running "$service"; }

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

# Not a stack file, because those cannot limit swap, and `docker service update` of Docker 29.10
# ignores the option. Without a limit, Swarm permits as much swap as memory, and a driver over its
# limit becomes slow instead of failing.
create_drivers() {
  local nfs
  nfs="volume-driver=local,volume-opt=type=nfs"
  nfs+=",\"volume-opt=o=addr=$NFS_ADDR,port=$NFS_PORT,vers=4.0,soft,timeo=100\""
  # Reservations: Swarm places a driver only where this much is still free. A driver that failed
  # stays down, or the next job would hide the failure.
  docker service create --quiet --detach --name "$service" --no-resolve-image --init \
    --cap-drop ALL --network mdspark --restart-condition none \
    --replicas "$DRIVERS" --replicas-max-per-node "$DRIVERS_PER_NODE" \
    --constraint 'node.labels.mdspark.driver == true' \
    --limit-cpu "$DRIVER_CPUS" --reserve-cpu "$DRIVER_CPUS" \
    --limit-memory "${DRIVER_MEMORY_MIB}m" --reserve-memory "${DRIVER_MEMORY_MIB}m" \
    --memory-swap 0 \
    --env 'MDSPARK_NODE={{.Node.Hostname}}' \
    --env "MDSPARK_REQUESTED_CPU=$DRIVER_CPUS" \
    --env "MDSPARK_REQUESTED_MEMORY_MIB=$DRIVER_MEMORY_MIB" \
    --secret "source=$SSH_SECRET,target=/run/secrets/mdspark-ssh/id,mode=0444" \
    --mount "type=volume,src=mdspark-shared-$NFS_ADDR,dst=/data/shared,volume-opt=device=:/shared,$nfs" \
    --mount "type=volume,src=mdspark-results-$NFS_ADDR,dst=/data/results,volume-opt=device=:/results,$nfs" \
    "ghcr.io/ravindu56/mdspark-driver:$FRAMEWORK_TAG" driver > /dev/null
}

remove_drivers() {
  docker service inspect "$service" > /dev/null 2>&1 || return 0
  docker service rm "$service" > /dev/null
  # The nodes unmount the NFS volumes when their drivers are gone. Only then may the server stop.
  for _ in $(seq 60); do
    # The tasks of a removed service are found by its ID only, so look at the network instead.
    [ -n "$(docker network inspect --verbose --format \
      '{{range $name, $_ := .Services}}{{println $name}}{{end}}' mdspark | grep -Fx "$service")$(
      docker ps -aq --filter "label=com.docker.swarm.service.name=$service")" ] || return 0
    sleep 1
  done
  fail "the drivers did not stop"
}

wait_for_drivers() {
  local count=0 deadline=$((SECONDS + ${START_TIMEOUT:-180}))
  while [ "$SECONDS" -lt "$deadline" ]; do
    count="$(docker service ps --filter desired-state=running --format '{{.CurrentState}}' \
      "$service" | grep -c '^Running' || true)"
    [ "$count" != "$DRIVERS" ] || return 0
    sleep 1
  done
  docker service ps --no-trunc "$service" >&2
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

# Starts all but the drivers. Sets `nodes`, the IDs of the nodes for drivers.
prepare() {
  [ -d "$INPUT_DIR" ] || fail "no datasets in $INPUT_DIR; see datasets/README.md"
  [ "$(docker info --format '{{.Swarm.ControlAvailable}}')" = true ] ||
    fail "this host is not a Swarm manager; see docs/swarm.md"
  mapfile -t nodes < <(docker node ls -q | xargs docker node inspect --format \
    '{{if and (eq (index .Spec.Labels "mdspark.driver") "true") (eq .Spec.Availability "active") (eq .Status.State "ready")}}{{.ID}}{{end}}' |
    grep . || true)
  [ "${#nodes[@]}" -gt 0 ] ||
    fail "no ready node has the label mdspark.driver=true; see docs/swarm.md"
  export DRIVERS_PER_NODE="${DRIVERS_PER_NODE:-$(((DRIVERS + ${#nodes[@]} - 1) / ${#nodes[@]}))}"

  set_secret
  docker secret inspect "$SSH_SECRET" > /dev/null 2>&1 ||
    docker secret create "$SSH_SECRET" "$KEY_DIR/id" > /dev/null
  docker network inspect mdspark > /dev/null 2>&1 ||
    docker network create --driver overlay --attachable --subnet "$SWARM_SUBNET" mdspark > /dev/null
  [ "$(docker network inspect --format '{{(index .IPAM.Config 0).Subnet}}' mdspark)" = "$SWARM_SUBNET" ] ||
    fail "the network mdspark has another subnet than $SWARM_SUBNET"

  create_volumes
  manager up -d --build --wait nfs predictor
}

up() {
  remove_drivers
  prepare
  # Images are not in a registry: distribute.sh puts them on the nodes.
  create_drivers
  wait_for_drivers
  echo "$DRIVERS drivers run on ${#nodes[@]} nodes, at most $DRIVERS_PER_NODE on each"
}

# Swarm counts all CPUs and memory of a node as room for services, so this does the same.
allocate() {
  local cpus memory
  prepare >&2
  cpus="$(docker node inspect --format '{{.Description.Resources.NanoCPUs}}' "${nodes[@]}" |
    sort -n | awk 'NR == 1 { print $1 / 1e9 }')"
  memory="$(docker node inspect --format '{{.Description.Resources.MemoryBytes}}' "${nodes[@]}" |
    sort -n | awk 'NR == 1 { print int($1 / 1048576) }')"
  manager run --rm -T coordinator allocate "$@" --drivers "$DRIVERS" --cores "$DRIVER_CORES" \
    --predictor "${PREDICTOR_URL:-http://predictor:8000}" \
    --fallback-cpu "$DRIVER_CPUS" --fallback-memory-mib "$DRIVER_MEMORY_MIB" \
    --node-cpus "$cpus" --node-memory-mib "$memory" --drivers-per-node "$DRIVERS_PER_NODE" \
    < /dev/null
}

# Asks every driver over SSH, so it also tests the way that mpirun takes.
check() {
  set_hosts
  manager run --rm -T --entrypoint bash -e "HOSTS=$DRIVER_HOSTS" -e "MANAGER=$NODE" \
    coordinator -s < "$here/check-nodes.sh"
}

command="${1:-}"
[ $# -eq 0 ] || shift
case "$command" in
  up) up ;;
  check) check ;;
  allocate) allocate "$@" ;;
  run)
    set_hosts
    manager run --rm -T coordinator coordinator run "$@" < /dev/null
    ;;
  put)
    # shellcheck disable=SC2016 # expanded in the container
    manager run --rm -T coordinator sh -c 'mkdir -p "$(dirname "$1")" && cat > "$1"' \
      put "/data/results/${1:?which file?}"
    ;;
  cat) manager run --rm -T coordinator cat "/data/results/${1:?which file?}" < /dev/null ;;
  results) manager run --rm -T coordinator \
    find /data/results -name runs.jsonl -exec cat {} + < /dev/null ;;
  down)
    remove_drivers
    manager --profile job down --remove-orphans --timeout 10
    ;;
  config) manager --profile job config --quiet ;;
  *) sed -n '2,21s/^# \{0,1\}//p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac

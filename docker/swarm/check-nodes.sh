#!/usr/bin/env bash
# Runs inside a coordinator container (stack.sh check). Logs in to every driver and checks what a
# measured run needs of its host (spec §6.2). HOSTS holds the drivers' addresses.
set -euo pipefail
max_offset_ms=100

install -d -m 700 ~/.ssh
install -m 600 /run/secrets/mdspark-ssh/id ~/.ssh/id
echo "* $(ssh-keygen -y -f ~/.ssh/id)" > ~/.ssh/known_hosts
install -m 600 /opt/mdspark/ssh/ssh_config ~/.ssh/config

now_ms() { echo $(($(date +%s%N) / 1000000)); }
problems=0
declare -A nodes=()
IFS=, read -ra hosts <<< "${HOSTS:?}"
for host in "${hosts[@]}"; do
  # One login, then several questions: the login itself takes too long to compare clocks.
  coproc remote { ssh "$host" bash 2>&1; }
  login=$!
  ask() { echo "$1" >&"${remote[1]}"; IFS= read -r -t 30 answer <&"${remote[0]}"; }
  # shellcheck disable=SC2016 # expanded on the other side
  if ! ask '. ~/.mdspark-rank-env; echo "$MDSPARK_NODE"'; then
    echo "$host: no answer over SSH"
    problems=$((problems + 1))
    continue
  fi
  node="$answer"
  nodes["$node"]=1
  # The swap that this container may use on top of its memory, in bytes: cgroup v2, then v1. If
  # neither file exists, the kernel sets no limit and the host's swap counts.
  # shellcheck disable=SC2016
  ask 'cd /sys/fs/cgroup; if [ -r memory.swap.max ]; then cat memory.swap.max; elif [ -r memory/memory.memsw.limit_in_bytes ]; then echo $(($(cat memory/memory.memsw.limit_in_bytes) - $(cat memory/memory.limit_in_bytes))); else awk "/^SwapTotal/ { print \$2 * 1024 }" /proc/meminfo; fi'
  swap="$answer"
  best_trip=1000000 offset=0
  for _ in 1 2 3 4 5; do
    before="$(now_ms)"
    # shellcheck disable=SC2016
    ask 'echo $(($(date +%s%N) / 1000000))'
    after="$(now_ms)"
    trip=$((after - before))
    if [ "$trip" -lt "$best_trip" ]; then
      best_trip=$trip offset=$((answer - (before + after) / 2))
    fi
  done
  echo exit >&"${remote[1]}"
  wait "$login" 2> /dev/null || true
  echo "$host on $node: swap ${swap}, clock ${offset} ms from $MANAGER, answers in ${best_trip} ms"
  if [ "$swap" != 0 ]; then
    echo "  the driver may swap: this node needs Docker 29 or later, or no swap at all"
    problems=$((problems + 1))
  fi
  if [ "${offset#-}" -gt "$max_offset_ms" ]; then
    echo "  the clocks differ by more than $max_offset_ms ms: is chrony running?"
    problems=$((problems + 1))
  fi
done
echo "${#hosts[@]} drivers on ${#nodes[@]} hosts"
if [ "${#nodes[@]}" -lt 2 ]; then
  echo "note: scaling results need at least two physical hosts"
fi
[ "$problems" = 0 ] || { echo "$problems problems"; exit 1; }

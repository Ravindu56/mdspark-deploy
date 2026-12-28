# shellcheck shell=bash
# Reads docker/swarm/swarm.env. Sourced by the scripts in this folder, after `here` is set.
# Variables of the caller win over the file.
settings="${SWARM_ENV:-$here/swarm.env}"
[ -f "$settings" ] || {
  echo "$settings is missing; copy docker/swarm/swarm.env.example and adapt it" >&2; exit 1; }
for name in NFS_ADDR NFS_CLIENTS NODES; do
  if [ -n "${!name:-}" ]; then declare "caller_$name=${!name}"; fi
done
# shellcheck source=docker/swarm/swarm.env.example
. "$settings"
for name in NFS_ADDR NFS_CLIENTS NODES; do
  caller="caller_$name"
  if [ -n "${!caller:-}" ]; then declare "$name=${!caller}"; fi
done
unset name caller
export NFS_ADDR NFS_CLIENTS

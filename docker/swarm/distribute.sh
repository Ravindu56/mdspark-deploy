#!/usr/bin/env bash
# Copies the images of versions.env from this host to the other nodes, over SSH and without a
# registry. Build them first with bin/build-images.sh. Nodes that have an image already are skipped.
#   distribute.sh [USER@HOST...]     default: NODES in docker/swarm/swarm.env
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../../versions.env"
if [ $# -gt 0 ]; then
  nodes=("$@")
else
  . "$here/settings.sh"
  read -ra nodes <<< "${NODES:-}"
fi
[ "${#nodes[@]}" -gt 0 ] || { echo "no nodes given" >&2; exit 1; }

# The predictor and the coordinator run on this host only.
image="ghcr.io/ravindu56/mdspark-driver:${FRAMEWORK_COMMIT::12}"
# The layers identify the content. Image IDs can differ between Docker's storage drivers.
layers() { docker image inspect --format '{{json .RootFS.Layers}}' "$image"; }
expected="$(layers)"

send() {
  local node="$1" query
  query="docker image inspect --format '{{json .RootFS.Layers}}' $image 2>/dev/null || true"
  # shellcheck disable=SC2029 # expanded here on purpose
  if [ "$(ssh "$node" "$query")" = "$expected" ]; then echo "$node: has the image"; return; fi
  docker save "$image" | gzip -1 | ssh "$node" "gunzip | docker load" > /dev/null
  # shellcheck disable=SC2029
  [ "$(ssh "$node" "$query")" = "$expected" ] || { echo "$node: the image differs" >&2; return 1; }
  echo "$node: received the image"
}
pids=() status=0
for node in "${nodes[@]}"; do send "$node" & pids+=($!); done
for pid in "${pids[@]}"; do wait "$pid" || status=1; done
exit "$status"

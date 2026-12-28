#!/usr/bin/env bash
# Builds the images of versions.env from source, until they are published. Needs JDK 25 and sbt.
# Skips images that exist already.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
. ./versions.env
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

checkout() { # repository, commit
  git init -q "$work/$1"
  git -C "$work/$1" fetch -q --depth 1 "https://github.com/Ravindu56/$1" "$2"
  git -C "$work/$1" checkout -q FETCH_HEAD
}
exists() { docker image inspect "ghcr.io/ravindu56/$1:$2" > /dev/null 2>&1; }

checkout mdspark-framework "$FRAMEWORK_COMMIT"
cmp contract/run-record.schema.json \
  "$work/mdspark-framework/mdspark-api/contracts/metrics/v1/run-record.schema.json"
if ! exists mdspark-driver "${FRAMEWORK_COMMIT::12}"; then
  (cd "$work/mdspark-framework" && docker/build.sh)
fi
if ! exists mdspark-predictor "${PREDICTOR_COMMIT::12}"; then
  checkout mdspark-predictor "$PREDICTOR_COMMIT"
  "$work/mdspark-predictor/docker/build.sh"
fi

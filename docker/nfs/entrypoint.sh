#!/usr/bin/env bash
# Prepares the exported folders and starts the NFS server in the foreground.
set -euo pipefail
install -d -o 1000 -g 1000 /export/shared /export/results # UID of the ranks (contract C5)
exec ganesha.nfsd -F -L /dev/stdout -N EVENT -f /etc/ganesha/ganesha.conf

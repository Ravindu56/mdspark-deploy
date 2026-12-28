#!/usr/bin/env bash
# Prepares the exported folders and starts the NFS server in the foreground.
#   NFS_BIND     address to listen on (default: all)
#   NFS_PORT     port (default 2049)
#   NFS_CLIENTS  addresses or networks that may mount the export, comma-separated (default: all)
set -euo pipefail
install -d -o 1000 -g 1000 /export/shared /export/results # UID of the ranks (contract C5)

everyone=RW clients=""
if [ -n "${NFS_CLIENTS:-}" ]; then
  everyone=None
  clients="CLIENT { Clients = $NFS_CLIENTS; Access_Type = RW; }"
fi
sed -e "s|@BIND@|${NFS_BIND:-0.0.0.0}|" -e "s|@PORT@|${NFS_PORT:-2049}|" \
  -e "s|@EVERYONE@|$everyone|" -e "s|@CLIENTS@|$clients|" \
  /etc/ganesha/ganesha.conf.in > /run/ganesha/ganesha.conf
exec ganesha.nfsd -F -L /dev/stdout -N EVENT -f /run/ganesha/ganesha.conf

#!/bin/sh
# Root-only post-start ACL, no host/worker socket access. Safe on every recreation.
set -eu
[ "$#" -eq 3 ] || exit 64
case "$1" in /run/assisthub-school-broker) ;; *) exit 64 ;; esac
[ "$2" = school-broker.sock ] || exit 64
[ "$3" = assisthub-school ] || exit 64
[ ! -L "$1" ] && [ -d "$1" ] || exit 65
count=0
while [ ! -S "$1/$2" ]; do
  count=$((count + 1)); [ "$count" -le 50 ] || exit 66
  sleep 0.1
done
[ ! -L "$1/$2" ] || exit 65
setfacl -m "u:$3:--x" "$1"
setfacl -m "u:$3:rw-" "$1/$2"
# Core host/worker sockets and DB directories keep their existing ACLs.

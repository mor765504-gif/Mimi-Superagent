#!/bin/sh
# Compose and install the 「转链接」 Hermes profile persona (link-intake). Run as root.
#   sh deploy.sh <path to deploy/hermes/SOUL.md>
# SOUL = 秘秘's persona file unchanged + ROLE.md (link-intake role layer), like sre/persona/deploy_maint.sh.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
P=/home/hermes/.hermes/profiles/link-intake
[ -d "$P" ] || { echo "profile link-intake missing"; exit 1; }
cat "$1" "$HERE/ROLE.md" > "$P/SOUL.md.new"
install -o hermes -g hermes -m 0640 "$P/SOUL.md.new" "$P/SOUL.md" && rm -f "$P/SOUL.md.new"
echo "SOUL: $(wc -c < "$P/SOUL.md") bytes"

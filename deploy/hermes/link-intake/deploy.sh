#!/bin/sh
# Install the 「转链接」 Hermes profile persona (link-intake). Run as root.
#   python3 deploy/hermes/persona/build.py build --output <dir>
#   sh deploy.sh <dir>
# SOUL = generated shared SOUL + ROLE.md (this window's workflow), installed together with the
# mimi_tavern bundle by the single persona entry point. Tools, MCP and cron are not touched.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
[ $# -ge 1 ] && [ -d "$1/link-intake" ] || { echo "usage: sh deploy.sh <build.py output dir>" >&2; exit 2; }
exec sh "$HERE/../persona/deploy_persona.sh" --artifact "$1" --profiles link-intake \
  --backup-dir "${PERSONA_BACKUP_DIR:-/root/persona-backups/link-intake-$(date +%Y%m%d-%H%M%S)}" --activate

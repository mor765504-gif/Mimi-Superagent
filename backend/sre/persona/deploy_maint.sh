#!/bin/sh
# Install the 「维修利亚的秘秘」 Hermes profile (maint). Run as root.
#   python3 deploy/hermes/persona/build.py build --output <dir>
#   sh deploy_maint.sh --persona-only <dir>   # persona only: generated SOUL + mimi_tavern bundle
#   sh deploy_maint.sh <dir>                  # new install: persona + SRE skills + config below
# Persona goes through the single entry point deploy/hermes/persona/deploy_persona.sh, so a
# persona update never re-runs the config edit below (which rewrites MCP/toolsets/cron).
# Config: feishu toolsets limited to memory/clarify/session_search/web + sre-agent,
# Core (read) and GitHub (read-only) MCP. No terminal, file or code tools.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
PERSONA_ONLY=0
if [ "${1:-}" = --persona-only ]; then PERSONA_ONLY=1; shift; fi
[ $# -ge 1 ] && [ -d "$1/maint" ] || { echo "usage: sh deploy_maint.sh [--persona-only] <build.py output dir>" >&2; exit 2; }
ART=$1
P=/home/hermes/.hermes/profiles/maint
[ -d "$P" ] || { echo "profile maint missing"; exit 1; }
# Read as root before any install/activation. Hermes need not be able to traverse
# this checkout; only the fragment content is passed across the UID boundary.
if [ "$PERSONA_ONLY" = 0 ]; then
  FRAGMENT=$(cat "$HERE/../../deploy/hermes/maint-api_server.snippet.yaml")
fi
sh "$HERE/../../deploy/hermes/persona/deploy_persona.sh" --artifact "$ART" --profiles maint \
  --backup-dir "${PERSONA_BACKUP_DIR:-/root/persona-backups/maint-$(date +%Y%m%d-%H%M%S)}" --activate
[ "$PERSONA_ONLY" = 1 ] && exit 0
install -d -o hermes -g hermes -m 0750 "$P/skills/sre"
for d in "$HERE"/skills/sre/*/; do
  n=$(basename "$d"); install -d -o hermes -g hermes -m 0750 "$P/skills/sre/$n"
  install -o hermes -g hermes -m 0640 "$d/SKILL.md" "$P/skills/sre/$n/SKILL.md"
done
cp -p "$P/config.yaml" "$P/config.yaml.bak-sre-$(date +%Y%m%d-%H%M%S)"
CONFIG_PROGRAM=$(cat <<'PY'
import sys, yaml
path = sys.argv[1]
cfg = yaml.safe_load(open(path))
# Only the two API subtrees belong to this overlay. Never apply platform disables
# or replace a whole platform mapping (including its existing extra credentials).
fragment = yaml.safe_load(sys.stdin)
def merge(target, overlay):
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            merge(target[key], value)
        else:
            target[key] = value
for section in ('platforms', 'platform_toolsets'):
    merge(cfg.setdefault(section, {}), {'api_server': fragment[section]['api_server']})
mcp = cfg.setdefault('mcp_servers', {})
mcp.pop('share-intake', None)
mcp['sre-agent'] = {'command': '/usr/bin/python3', 'args': ['/usr/local/lib/sre/agent/mcp_server.py'],
                    'timeout': 300, 'env': {'PYTHONDONTWRITEBYTECODE': '1'}, 'enabled': True}
pt = cfg.setdefault('platform_toolsets', {})
pt['feishu'] = ['memory', 'clarify', 'session_search', 'web', 'mcp-sre-agent', 'mcp-assisthub-core', 'mcp-github']
if 'cron' in pt:
    pt['cron'] = [t for t in pt['cron'] if t not in ('mcp-share-intake', 'mcp-sre-agent')] + ['mcp-sre-agent']  # idempotent
yaml.safe_dump(cfg, open(path, 'w'), allow_unicode=True, sort_keys=False)
print('config updated: feishu toolsets =', pt['feishu'])
PY
)
printf '%s\n' "$FRAGMENT" | sudo -u hermes /home/hermes/.hermes/hermes-agent/venv/bin/python -c "$CONFIG_PROGRAM" "$P/config.yaml"
echo "SOUL: $(wc -c < "$P/SOUL.md") bytes; skills: $(ls "$P/skills/sre" | tr '\n' ' ')"

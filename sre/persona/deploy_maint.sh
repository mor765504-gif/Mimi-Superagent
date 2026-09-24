#!/bin/sh
# Compose and install the 「维修利亚的秘秘」 Hermes profile (maint). Run as root.
#   sh deploy_maint.sh <path to deploy/hermes/SOUL.md>
# SOUL = 秘秘's persona file unchanged + ROLE.md (engineering role layer).
# Config: feishu toolsets limited to memory/clarify/session_search/web + sre-agent,
# Core (read) and GitHub (read-only) MCP. No terminal, file or code tools.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SOUL_SRC=$1
P=/home/hermes/.hermes/profiles/maint
[ -d "$P" ] || { echo "profile maint missing"; exit 1; }
cat "$SOUL_SRC" "$HERE/ROLE.md" > "$P/SOUL.md.new"
install -o hermes -g hermes -m 0640 "$P/SOUL.md.new" "$P/SOUL.md" && rm -f "$P/SOUL.md.new"
install -d -o hermes -g hermes -m 0750 "$P/skills/sre"
for d in "$HERE"/skills/sre/*/; do
  n=$(basename "$d"); install -d -o hermes -g hermes -m 0750 "$P/skills/sre/$n"
  install -o hermes -g hermes -m 0640 "$d/SKILL.md" "$P/skills/sre/$n/SKILL.md"
done
cp -p "$P/config.yaml" "$P/config.yaml.bak-sre-$(date +%Y%m%d-%H%M%S)"
sudo -u hermes /home/hermes/.hermes/hermes-agent/venv/bin/python - "$P/config.yaml" <<'PY'
import sys, yaml
path = sys.argv[1]
cfg = yaml.safe_load(open(path))
mcp = cfg.setdefault('mcp_servers', {})
mcp.pop('share-intake', None)
mcp['sre-agent'] = {'command': '/usr/bin/python3', 'args': ['/usr/local/lib/sre/agent/mcp_server.py'],
                    'timeout': 300, 'env': {'PYTHONDONTWRITEBYTECODE': '1'}, 'enabled': True}
pt = cfg.setdefault('platform_toolsets', {})
pt['feishu'] = ['memory', 'clarify', 'session_search', 'web', 'mcp-sre-agent', 'mcp-assisthub-core', 'mcp-github']
if 'cron' in pt:
    pt['cron'] = [t for t in pt['cron'] if t != 'mcp-share-intake'] + ['mcp-sre-agent']
yaml.safe_dump(cfg, open(path, 'w'), allow_unicode=True, sort_keys=False)
print('config updated: feishu toolsets =', pt['feishu'])
PY
echo "SOUL: $(wc -c < "$P/SOUL.md") bytes; skills: $(ls "$P/skills/sre" | tr '\n' ' ')"

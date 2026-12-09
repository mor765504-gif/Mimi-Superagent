#!/bin/sh
# Install / activate / roll back the 秘秘 persona runtime (mimi_tavern) for the Hermes
# profiles default, maint, link-intake, frugal, school. ai-daily is never touched.
#
#   sh deploy_persona.sh --artifact <build dir> --profiles "default maint link-intake" \
#        --backup-dir <new dir> [--activate] [--source-ref <git sha>]
#   sh deploy_persona.sh --rollback <backup dir>
#
# Without --activate it only stages the shared plugin release, each profile's bundle and
# manifest, and the plugin link — SOUL.md and config.yaml stay as they are. --activate also
# writes the generated SOUL.md and appends `context: {engine: mimi_tavern}` to config.yaml;
# every other config byte is kept. It never edits tools, MCP servers, cron, Core data or the
# network, and it does not restart the gateway (the one reload is a separate step).
#
# Env: HERMES_ROOT (default /home/hermes/.hermes), PERSONA_RELEASE_ROOT (default
# /opt/assisthub-persona), PERSONA_OWNER (default hermes:hermes; empty = don't chown).
set -eu

ROOT=${HERMES_ROOT:-/home/hermes/.hermes}
REL_ROOT=${PERSONA_RELEASE_ROOT:-/opt/assisthub-persona}
OWNER=${PERSONA_OWNER-hermes:hermes}
ART= PROFILES="default maint link-intake" BACKUP= ACTIVATE=0 ROLLBACK= SRC_REF=

while [ $# -gt 0 ]; do
  case "$1" in
    --artifact) ART=$2; shift 2 ;;
    --profiles) PROFILES=$2; shift 2 ;;
    --backup-dir) BACKUP=$2; shift 2 ;;
    --activate) ACTIVATE=1; shift ;;
    --rollback) ROLLBACK=$2; shift 2 ;;
    --source-ref) SRC_REF=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

home_of() { if [ "$1" = default ]; then echo "$ROOT"; else echo "$ROOT/profiles/$1"; fi; }
own() { [ -n "$OWNER" ] && chown -h "$OWNER" "$@" || true; }

# ---- rollback ---------------------------------------------------------------------------
if [ -n "$ROLLBACK" ]; then
  [ -f "$ROLLBACK/PROFILES" ] && [ -f "$ROLLBACK/ROOT" ] || { echo "not a persona backup: $ROLLBACK" >&2; exit 1; }
  # Roll back exactly the Hermes root the backup was taken from, never an env/default guess.
  ROOT=$(cat "$ROLLBACK/ROOT")
  echo "rolling back under $ROOT"
  for p in $(cat "$ROLLBACK/PROFILES"); do
    H=$(home_of "$p"); B="$ROLLBACK/$p"
    for f in SOUL.md config.yaml persona_manifest.json; do
      if [ -f "$B/$f" ]; then cp -p "$B/$f" "$H/$f"; else rm -f "$H/$f"; fi
    done
    rm -rf "$H/persona"
    [ -d "$B/persona" ] && cp -Rp "$B/persona" "$H/persona"
    rm -f "$H/plugins/mimi_tavern"
    if [ -f "$B/plugin_link" ]; then ln -s "$(cat "$B/plugin_link")" "$H/plugins/mimi_tavern"; own "$H/plugins/mimi_tavern"; fi
    [ -f "$B/had_plugins_dir" ] || rmdir "$H/plugins" 2>/dev/null || true
    echo "rolled back $p"
  done
  echo "reload the gateway once to apply (persona_state/ is kept for inspection)"
  exit 0
fi

# ---- install ----------------------------------------------------------------------------
[ -n "$ART" ] && [ -d "$ART/plugin/mimi_tavern" ] || { echo "--artifact must be a build.py output dir" >&2; exit 2; }
[ -n "$BACKUP" ] || { echo "--backup-dir is required" >&2; exit 2; }
[ -e "$BACKUP" ] && { echo "backup dir exists, refusing to overwrite: $BACKUP" >&2; exit 1; }
for p in $PROFILES; do
  # Keep this allowlist aligned with build.py CHARACTER_PROFILES.
  case "$p" in default|maint|link-intake|frugal|school) ;; *) echo "not a 秘秘 profile: $p" >&2; exit 2 ;; esac
  [ -d "$(home_of "$p")" ] || { echo "profile home missing: $(home_of "$p")" >&2; exit 1; }
  [ -f "$ART/$p/bundle.json" ] || { echo "artifact lacks $p" >&2; exit 1; }
  if grep -q '^context:' "$(home_of "$p")/config.yaml" && ! grep -q 'engine: mimi_tavern' "$(home_of "$p")/config.yaml"; then
    echo "$p: config.yaml already has a context: section; edit it by hand" >&2; exit 1
  fi
done

# One backup, before anything changes.
mkdir -p "$BACKUP"; chmod 700 "$BACKUP"
echo "$PROFILES" > "$BACKUP/PROFILES"
echo "$ROOT" > "$BACKUP/ROOT"
for p in $PROFILES; do
  H=$(home_of "$p"); B="$BACKUP/$p"; mkdir -p "$B"
  for f in SOUL.md config.yaml persona_manifest.json; do [ -f "$H/$f" ] && cp -p "$H/$f" "$B/$f"; done
  [ -d "$H/persona" ] && cp -Rp "$H/persona" "$B/persona"
  [ -L "$H/plugins/mimi_tavern" ] && readlink "$H/plugins/mimi_tavern" > "$B/plugin_link"
  [ -d "$H/plugins" ] && : > "$B/had_plugins_dir"
done

# Shared read-only code release.
REL_ID=${SRC_REF:-$(date +%Y%m%d%H%M%S)}
REL="$REL_ROOT/releases/$REL_ID/mimi_tavern"
if [ ! -d "$REL" ]; then
  mkdir -p "$REL"
  cp -R "$ART/plugin/mimi_tavern/." "$REL/"
  chmod -R a+rX,go-w "$REL_ROOT"
fi

for p in $PROFILES; do
  H=$(home_of "$p")
  mkdir -p "$H/persona" "$H/plugins"; chmod 750 "$H/persona"; own "$H/persona" "$H/plugins"
  cp "$ART/$p/bundle.json" "$H/persona/bundle.json"; chmod 640 "$H/persona/bundle.json"; own "$H/persona/bundle.json"
  python3 - "$ART/$p/persona_manifest.json" "$H/persona_manifest.json" "$REL_ID" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
m["engine_source_ref"] = sys.argv[3]
open(sys.argv[2], "w").write(json.dumps(m, ensure_ascii=False, indent=1) + "\n")
PY
  chmod 640 "$H/persona_manifest.json"; own "$H/persona_manifest.json"
  rm -f "$H/plugins/mimi_tavern"; ln -s "$REL" "$H/plugins/mimi_tavern"; own "$H/plugins/mimi_tavern"
  if [ "$ACTIVATE" = 1 ]; then
    cp "$ART/$p/SOUL.md" "$H/SOUL.md.new"; chmod 640 "$H/SOUL.md.new"; own "$H/SOUL.md.new"; mv "$H/SOUL.md.new" "$H/SOUL.md"
    if ! grep -q 'engine: mimi_tavern' "$H/config.yaml"; then
      printf '\ncontext:\n  engine: mimi_tavern\n' >> "$H/config.yaml"
    fi
  fi
  echo "$p: release $REL_ID$( [ "$ACTIVATE" = 1 ] && echo ', activated' || echo ', staged only')"
done
echo "backup: $BACKUP   rollback: sh $0 --rollback $BACKUP"

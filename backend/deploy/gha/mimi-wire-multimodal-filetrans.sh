#!/usr/bin/env bash
# C0 only: install reviewed source + filetrans allowlist, no provider call/deployment here.
set -eEuo pipefail
umask 022
UNIT=assisthub-school.service
PY=${WIRE_FT_PYTHON:-/opt/assisthub-school/venv/bin/python}
SOURCE=${WIRE_FT_SOURCE:-}
ENV_FILE=${WIRE_FT_ENV:-/etc/assisthub-providers/bailian.env}
BK=${WIRE_FT_BACKUPS:-/root/runcaihub-backups}/mimi-wire-filetrans-$(date -u +%Y%m%dT%H%M%S)-$$
ENV_CHANGED=0; RESTARTED=0
helper() {
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" -m adapters.multimodal.filetrans_wire "$@"
}
verify() {
  if [[ -n "${WIRE_FT_VERIFY_COMMAND:-}" ]]; then
    # Synthetic shell harness only; helper verification is independently tested.
    runuser -u "$SCHOOL_USER" -- "$WIRE_FT_VERIFY_COMMAND"
  else
    runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" \
      "$PY" -m adapters.multimodal.filetrans_wire verify --config "$SCHOOL_HOME/config.yaml" \
      --env "$ENV_FILE" --source "$SOURCE" --python "$PY"
  fi
}
rollback() {
  trap - ERR HUP INT TERM
  set +e
  printf '%s\n' 'ROLLBACK filetrans; private backup retained'
  local failed=0
  if (( ENV_CHANGED )); then
    helper restore --env "$ENV_FILE" --backup "$BK/bailian.env" || failed=1
    chown root:assisthub-school "$ENV_FILE" || failed=1
    chmod 0640 "$ENV_FILE" || failed=1
  fi
  if [[ -f "$BK/config-patched" ]]; then cp -a "$BK/config.yaml" "$SCHOOL_HOME/config.yaml" || failed=1; fi
  if (( RESTARTED )); then systemctl restart "$UNIT" >/dev/null 2>&1 || failed=1; fi
  if (( failed )); then printf '%s\n' 'ROLLBACK incomplete; C0 recovery required'; fi
  exit 1
}
trap rollback ERR HUP INT TERM
[[ "$(id -u)" = 0 ]]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
shown=$(systemctl show "$UNIT" -p User -p Environment)
target=$("$PY" - "$shown" <<'PY'
import pathlib,shlex,sys
try:
    lines=sys.argv[1].splitlines()
    pairs=[line.split('=',1) for line in lines]
    if any(len(p)!=2 for p in pairs) or len({p[0] for p in pairs})!=len(pairs): raise ValueError()
    rows=dict(pairs)
    if rows['User']!='assisthub-school': raise ValueError()
    homes=[v.partition('=')[2] for v in shlex.split(rows['Environment']) if v.startswith('HERMES_HOME=')]
    if len(homes)!=1 or not pathlib.Path(homes[0]).is_absolute() or any(ord(c)<32 for c in homes[0]): raise ValueError()
except Exception: raise SystemExit('ABORT school target missing or ambiguous')
print(rows['User']+'\n'+homes[0])
PY
)
SCHOOL_USER=${target%%$'\n'*}; SCHOOL_HOME=${target#*$'\n'}
[[ -f "$ENV_FILE" && ! -L "$ENV_FILE" && -f "$SCHOOL_HOME/config.yaml" && ! -L "$SCHOOL_HOME/config.yaml" ]]
# Back up before staging/mutation; backup is opaque, key never inspected.
install -d -m 0700 "$BK"
cp -a "$ENV_FILE" "$BK/bailian.env"; chmod 0600 "$BK/bailian.env"
cp -a "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
if [[ -z "$SOURCE" ]]; then
  [[ -n "${SRC_TGZ:-}" && -f "$SRC_TGZ" ]]
  SOURCE="/opt/assisthub-school/releases/$SRC_REV-wire-filetrans"
  [[ ! -e "$SOURCE" && ! -e "$SOURCE.tmp" ]]
  install -d -m 0755 "$SOURCE.tmp"
  tar -xzf "$SRC_TGZ" --no-same-owner -C "$SOURCE.tmp" adapters core deploy/hermes/wecom_cards.py
  chown -R root:root "$SOURCE.tmp"; chmod -R u=rwX,go=rX "$SOURCE.tmp"
  mv "$SOURCE.tmp" "$SOURCE"
fi
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" \
  "$PY" -c 'import adapters.multimodal.filetrans_wire, adapters.multimodal.providers.bailian' >/dev/null 2>&1
helper preflight --env "$ENV_FILE"
ENV_CHANGED=1
helper patch --env "$ENV_FILE"
chown root:assisthub-school "$ENV_FILE"; chmod 0640 "$ENV_FILE"
# Only the isolated multimodal MCP's public source path changes; no toolsets/profile migration.
helper source --config "$SCHOOL_HOME/config.yaml" --source "$SOURCE" --python "$PY" --backup "$BK/config.yaml"
verify
RESTARTED=1
systemctl restart "$UNIT" >/dev/null 2>&1
systemctl is-active --quiet "$UNIT"
verify
trap - ERR HUP INT TERM
printf '%s\n' 'VERIFIED filetrans configuration/tools/host only; no provider call; C0 live canary pending'

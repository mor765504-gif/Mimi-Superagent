#!/usr/bin/env bash
# C0 reviewed-source installer. No deployment by the implementation worker.
set -eEuo pipefail
umask 022
UNIT=assisthub-school.service
PY=${WIRE_R4_PYTHON:-/opt/assisthub-school/venv/bin/python}
SOURCE=${WIRE_R4_SOURCE:-}
ENV_FILE=${WIRE_R4_ENV:-/etc/assisthub-providers/bailian.env}
WAIT_SECONDS=${WIRE_R4_WAIT_SECONDS:-600}
BK=${WIRE_R4_BACKUPS:-/root/runcaihub-backups}/mimi-wire-r4-$(date -u +%Y%m%dT%H%M%S)-$$
RESTARTED=0; ENV_CHANGED=0
helper() {
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" -m adapters.multimodal.r4_wire "$@"
}
env_helper() {
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" -m adapters.multimodal.filetrans_wire "$@"
}
verify() {
  if [[ -n "${WIRE_R4_VERIFY_COMMAND:-}" ]]; then
    # Synthetic host harness only; actual tools/list and helper tested separately.
    runuser -u "$SCHOOL_USER" -- "$WIRE_R4_VERIFY_COMMAND"
  else
    runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" \
      "$PY" -m adapters.multimodal.r4_wire verify --config "$SCHOOL_HOME/config.yaml" \
      --env "$ENV_FILE" --source "$SOURCE" --python "$PY" --wait-seconds "$WAIT_SECONDS"
  fi
}
rollback() {
  trap - ERR HUP INT TERM
  set +e
  printf '%s\n' 'ROLLBACK R4; private config backup retained'
  local failed=0
  if (( ENV_CHANGED )); then
    env_helper restore --env "$ENV_FILE" --backup "$BK/bailian.env" || failed=1
    chown root:assisthub-school "$ENV_FILE" || failed=1
    chmod 0640 "$ENV_FILE" || failed=1
  fi
  if [[ -f "$BK/config-patched" ]]; then helper restore --config "$SCHOOL_HOME/config.yaml" --backup "$BK/config.yaml" || failed=1; fi
  if (( RESTARTED )); then systemctl restart "$UNIT" >/dev/null 2>&1 || failed=1; fi
  if (( failed )); then printf '%s\n' 'ROLLBACK incomplete; C0 recovery required'; fi
  exit 1
}
trap rollback ERR HUP INT TERM
[[ "$(id -u)" = 0 ]]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
[[ "$WAIT_SECONDS" =~ ^[0-9]+$ && "$WAIT_SECONDS" -le 3600 ]]
shown=$(systemctl show "$UNIT" -p User -p Environment)
target=$("$PY" - "$shown" <<'PY'
import pathlib,shlex,sys
try:
    pairs=[line.split('=',1) for line in sys.argv[1].splitlines()]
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
[[ -f "$SCHOOL_HOME/config.yaml" && ! -L "$SCHOOL_HOME/config.yaml" && -f "$ENV_FILE" && ! -L "$ENV_FILE" ]]
install -d -m 0700 "$BK"
cp -a "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
cp -a "$ENV_FILE" "$BK/bailian.env"; chmod 0600 "$BK/bailian.env"
if [[ -z "$SOURCE" ]]; then
  [[ -n "${SRC_TGZ:-}" && -f "$SRC_TGZ" ]]
  SOURCE="/opt/assisthub-school/releases/$SRC_REV-wire-mm-r4"
  [[ ! -e "$SOURCE" && ! -e "$SOURCE.tmp" ]]
  install -d -m 0755 "$SOURCE.tmp"
  tar -xzf "$SRC_TGZ" --no-same-owner -C "$SOURCE.tmp" adapters core deploy/hermes/wecom_cards.py
  chown -R root:root "$SOURCE.tmp"; chmod -R u=rwX,go=rX "$SOURCE.tmp"
  mv "$SOURCE.tmp" "$SOURCE"
fi
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" \
  "$PY" -m adapters.multimodal.r4_wire preflight --config "$SCHOOL_HOME/config.yaml" --wait-seconds "$WAIT_SECONDS"
env_helper preflight --env "$ENV_FILE"
# Existing filetrans metadata splice: writes AFTER the key range, never sources
# or rewrites the key. Corrected C0 baseline still has the two-model allowlist.
ENV_CHANGED=1
env_helper patch --env "$ENV_FILE"
chown root:assisthub-school "$ENV_FILE"; chmod 0640 "$ENV_FILE"
helper patch --config "$SCHOOL_HOME/config.yaml" --backup "$BK/config.yaml" \
  --source "$SOURCE" --python "$PY" --wait-seconds "$WAIT_SECONDS"
verify
RESTARTED=1
systemctl restart "$UNIT" >/dev/null 2>&1
systemctl is-active --quiet "$UNIT"
verify
trap - ERR HUP INT TERM
printf '%s\n' 'VERIFIED R4 configuration/tools/host only; no provider call; C0 live canary pending'

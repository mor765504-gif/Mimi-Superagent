#!/usr/bin/env bash
# C0 deploy only. Resolve isolated school profile; outage ~5-30s (estimate).
# No Core restart, external sends or Bailian probes. Never enable paid spillover.
set -eEuo pipefail
umask 022
UNIT=assisthub-school.service
SCHOOL_HOME=
SCHOOL_USER=
PY=${WIRE_MM_PYTHON:-/opt/assisthub-school/venv/bin/python}
SOURCE=${WIRE_MM_SOURCE:-/opt/assisthub-lean/current}
ENV_FILE=${WIRE_MM_ENV:-/etc/assisthub-providers/bailian.env}
RUNTIME=${WIRE_MM_RUNTIME:-/etc/assisthub-school/runtime.json}
STATE=${WIRE_MM_STATE:-/var/lib/assisthub-school/multimodal-blobs}
HOST_FILE="$(dirname "$ENV_FILE")/multimodal-host.json"
BK=${WIRE_MM_BACKUPS:-/root/runcaihub-backups}/mimi-wire-multimodal-$(date -u +%Y%m%dT%H%M%S)-$$
ENV_CHANGED=0; RESTARTED=0; HOST_CHANGED=0; HAD_HOST=0
resolve_target() {
  local shown target
  shown=$(systemctl show "$UNIT" -p User -p Environment) || return 1
  # Parse systemd's quoted Environment assignments as data, never shell code.
  target=$("$PY" - "$shown" <<'PYTARGET'
import pathlib, re, shlex, sys
try:
    rows = sys.argv[1].splitlines()
    users = [row.removeprefix('User=') for row in rows if row.startswith('User=')]
    environments = [row.removeprefix('Environment=') for row in rows if row.startswith('Environment=')]
    if len(users) != 1 or len(environments) != 1: raise ValueError()
    user = users[0]
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user): raise ValueError()
    homes = [value.partition('=')[2] for value in shlex.split(environments[0])
             if value.startswith('HERMES_HOME=')]
    if len(homes) != 1: raise ValueError()
    home = homes[0]
    if not home or not pathlib.Path(home).is_absolute() or any(ord(c) < 32 for c in home): raise ValueError()
except Exception:
    raise SystemExit('ABORT school service target missing or ambiguous')
print(user + '\n' + home)
PYTARGET
  ) || return 1
  SCHOOL_USER=${target%%$'\n'*}
  SCHOOL_HOME=${target#*$'\n'}
  # These overrides belong to the synthetic host harness only. Even tests must
  # provide an unambiguous service readback before an override is considered.
  SCHOOL_USER=${WIRE_MM_USER:-$SCHOOL_USER}
  SCHOOL_HOME=${WIRE_MM_HOME:-$SCHOOL_HOME}
}
step() { printf '%s\n' "$1"; }
wire() {
  if [[ "$1" = patch ]]; then
    # Entry and matching toolsets must be committed together: otherwise the
    # real school allowlist gate would regress before school-mcp can run.
    env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" - \
      "$SCHOOL_HOME/config.yaml" "$ENV_FILE" "$STATE" "$SOURCE" "$PY" "$BK" <<'PYCONFIG'
import json, pathlib, sys
from types import SimpleNamespace
import yaml
from adapters.multimodal.wire import entry, read_config, replace_owned
from adapters.secretary_school.preflight import RESEARCH_TOOLSETS
try:
    args=SimpleNamespace(**dict(zip(('config','env','state','source','python','backup'),sys.argv[1:])))
    path=pathlib.Path(args.config); backup=pathlib.Path(args.backup)
    if path.read_bytes()!=(backup/'config.yaml').read_bytes(): raise ValueError('config_changed_since_backup')
    cfg,is_json=read_config(path)
    toolsets=cfg.get('platform_toolsets')
    if toolsets is not None:
        if not isinstance(toolsets,dict): raise ValueError('invalid_toolsets')
        permitted=set(RESEARCH_TOOLSETS)|{'mcp-multimodal'}
        for surface in ('feishu','cli'):
            current=toolsets.get(surface)
            if not isinstance(current,list) or len(current)!=len(set(current)) or set(current)-permitted or not set(RESEARCH_TOOLSETS)<=set(current):
                raise ValueError('unexpected_toolset')
            toolsets[surface]=RESEARCH_TOOLSETS+['mcp-multimodal']
    cfg.setdefault('mcp_servers',{})['multimodal']=entry(args)
    text=json.dumps(cfg,ensure_ascii=False,indent=2)+'\n' if is_json else yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False)
    (backup/'config-patched').touch(mode=0o600)
    replace_owned(path,text)
except Exception:
    raise SystemExit('ABORT multimodal patch failed')
print('PASS config_patch')
PYCONFIG
    return
  fi
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" -m adapters.multimodal.wire "$1" \
    --config "$SCHOOL_HOME/config.yaml" --env "$ENV_FILE" --runtime "$RUNTIME" --state "$STATE" \
    --source "$SOURCE" --python "$PY" --user "$SCHOOL_USER" --backup "$BK"
}
service_wire() {
  runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" \
    "$PY" -m adapters.multimodal.wire verify --config "$SCHOOL_HOME/config.yaml" --env "$ENV_FILE" \
    --runtime "$RUNTIME" --state "$STATE" --source "$SOURCE" --python "$PY" --user "$SCHOOL_USER" --backup "$BK"
}
preflight_school() {
  local phase=$1 rc=0
  if [[ -n "${WIRE_MM_PREFLIGHT_COMMAND:-}" ]]; then
    "$WIRE_MM_PREFLIGHT_COMMAND" > "$BK/preflight-$phase" 2> "$BK/preflight-$phase.err" || rc=$?
  else
    env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" -m adapters.secretary_school.preflight \
      "$SCHOOL_HOME" --lark-env-file /etc/assisthub-core/school-lark.env \
      --protected-root /var/lib/assisthub-core --protected-root /home/hermes/.hermes \
      > "$BK/preflight-$phase" 2> "$BK/preflight-$phase.err" || rc=$?
  fi
  [[ "$rc" = 0 || "$rc" = 1 ]]
}
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step 'ROLLBACK multimodal; private backups retained'
  local failed=0
  if [[ -f "$BK/config-patched" ]]; then cp -a "$BK/config.yaml" "$SCHOOL_HOME/config.yaml" || failed=1; fi
  if (( ENV_CHANGED )); then
    cp -a "$BK/bailian.env" "$ENV_FILE" || failed=1
    # Restore original ownership/mode from the nonsecret stat receipt.
    chown "$(cat "$BK/env-owner")" "$ENV_FILE" || failed=1
    chmod "$(cat "$BK/env-mode")" "$ENV_FILE" || failed=1
    chown "$(cat "$BK/dir-owner")" "$(dirname "$ENV_FILE")" || failed=1
    chmod "$(cat "$BK/dir-mode")" "$(dirname "$ENV_FILE")" || failed=1
  fi
  if (( HOST_CHANGED )); then
    if (( HAD_HOST )); then cp -a "$BK/host.json" "$HOST_FILE" || failed=1
    else rm -f "$HOST_FILE" || failed=1; fi
  fi
  if (( RESTARTED )); then systemctl restart "$UNIT" >/dev/null 2>&1 || failed=1; fi
  if (( failed )); then step 'ROLLBACK incomplete; C0 recovery required'; fi
  exit 1
}
trap rollback ERR HUP INT TERM
step PREFLIGHT
[[ "$(id -u)" = 0 ]]
resolve_target
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
# Reject missing/empty/duplicate keys before unpacking or creating any directory.
"$PY" - "$ENV_FILE" "$SCHOOL_HOME/config.yaml" "$SCHOOL_USER" <<'PYGUARD'
import os,pathlib,pwd,stat,sys
try:
    paths=[pathlib.Path(p) for p in sys.argv[1:3]]
    for p in paths:
        if not p.is_absolute() or p.resolve()!=p or not stat.S_ISREG(p.stat().st_mode): raise ValueError()
    if paths[1].stat().st_uid!=pwd.getpwnam(sys.argv[3]).pw_uid: raise ValueError()
    count=length=0
    with open(paths[0],'rb') as stream:
        if os.fstat(stream.fileno()).st_size>65536: raise ValueError()
        for line in stream:
            name,sep,value=line.strip().partition(b'=')
            if sep and name==b'DASHSCOPE_API_KEY':
                count+=1; length=len(value.strip().strip(b"\"'"))
            del line,value
    if count!=1 or length==0: raise ValueError()
except Exception:
    raise SystemExit('ABORT initial multimodal preflight failed')
PYGUARD
# C0 may supply an already installed reviewed source tree. Otherwise stage the
# SRC_TGZ adapters as public root-owned code; never change the Core release pointer.
if [[ -z "${WIRE_MM_SOURCE:-}" && -n "${SRC_TGZ:-}" ]]; then
  SOURCE="/opt/assisthub-school/releases/$SRC_REV-wire-mm"
  if [[ -d "$SOURCE" && ! -L "$SOURCE" && -f "$SOURCE/.wire-rev" ]]; then
    [[ "$(cat "$SOURCE/.wire-rev")" = "$SRC_REV" ]]
  else
    [[ ! -e "$SOURCE" && ! -e "$SOURCE.tmp" ]]
    install -d -m 0755 "$SOURCE.tmp"
    tar -xzf "$SRC_TGZ" --no-same-owner -C "$SOURCE.tmp" adapters core deploy/hermes/wecom_cards.py
    printf '%s\n' "$SRC_REV" > "$SOURCE.tmp/.wire-rev"
    chown -R root:root "$SOURCE.tmp"
    chmod -R u=rwX,go=rX "$SOURCE.tmp"
    mv "$SOURCE.tmp" "$SOURCE"
  fi
fi
wire preflight
# Use the service identity BEFORE touching config or stopping the gateway.
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" \
  "$PY" -c 'import adapters.multimodal, adapters.multimodal.production, adapters.multimodal.wire' >/dev/null 2>&1
step BACKUP
install -d -m 0700 "$BK"
cp -a "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
cp -a "$ENV_FILE" "$BK/bailian.env"
chmod 0600 "$BK/bailian.env"
# Python stat receipts are portable to fixture hosts; no env contents printed.
"$PY" - "$ENV_FILE" "$BK" <<'PY'
import pathlib,sys
p=pathlib.Path(sys.argv[1]); b=pathlib.Path(sys.argv[2])
for prefix,path in [('env',p),('dir',p.parent)]:
    s=path.stat()
    (b/(prefix+'-owner')).write_text(str(s.st_uid)+':'+str(s.st_gid))
    (b/(prefix+'-mode')).write_text(oct(s.st_mode & 0o777)[2:])
PY
if [[ -e "$HOST_FILE" ]]; then cp -a "$HOST_FILE" "$BK/host.json"; HAD_HOST=1; fi
preflight_school before
step CANDIDATE
ENV_CHANGED=1
wire append
chown "root:$SCHOOL_USER" "$ENV_FILE" "$(dirname "$ENV_FILE")"
chmod 0750 "$(dirname "$ENV_FILE")"
chmod 0640 "$ENV_FILE"
install -d -o "$SCHOOL_USER" -g "$SCHOOL_USER" -m 0700 "$STATE"
HOST_CHANGED=1
wire host
chown "root:$SCHOOL_USER" "$HOST_FILE"
chmod 0640 "$HOST_FILE"
# Positive and negative access checks must execute successfully under each
# identity; a failed runuser is not evidence of isolation.
runuser -u "$SCHOOL_USER" -- test -r "$ENV_FILE"
runuser -u hermes -- test ! -r "$ENV_FILE"
# Probe host readability/bindings and tools before committing to a restart.
wire patch
wire preflight
preflight_school after
wire regression
service_wire
step RESTART
RESTARTED=1
systemctl restart "$UNIT" >/dev/null 2>&1
step VERIFY
systemctl is-active --quiet "$UNIT"
runuser -u hermes -- test ! -r "$ENV_FILE"
service_wire
trap - ERR HUP INT TERM
step 'VERIFIED configuration/tools/host only; no provider call; ~5-30s estimated restart downtime'

#!/usr/bin/env bash
# C0 only: session -> core -> multimodal -> school-mcp. No deployment by worker.
# Isolated school-only outage ~5-30s, unmeasured. No credentials/provider calls/Core restart.
set -eEuo pipefail
umask 022
UNIT=assisthub-school.service
SCHOOL_HOME=
SCHOOL_USER=
PY=${WIRE_SCHOOL_PYTHON:-/opt/assisthub-school/venv/bin/python}
SOURCE=${WIRE_SCHOOL_SOURCE:-/opt/assisthub-lean/current}
BK=${WIRE_SCHOOL_BACKUPS:-/root/runcaihub-backups}/mimi-wire-school-mcp-$(date -u +%Y%m%dT%H%M%S)-$$
MUTATED=0; RESTARTED=0; HAD_PLUGIN=0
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
  SCHOOL_USER=${WIRE_SCHOOL_USER:-$SCHOOL_USER}
  SCHOOL_HOME=${WIRE_SCHOOL_HOME:-$SCHOOL_HOME}
}
step() { printf '%s\n' "$1"; }
helper() {
  env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" - "$@" <<'PY'
import json, os, pathlib, pwd, re, shutil, stat, subprocess, sys, tempfile
import yaml
from adapters.secretary_school.preflight import RESEARCH_TOOLSETS, school_toolsets
phase=sys.argv[1]; home=pathlib.Path(sys.argv[2]); backup=pathlib.Path(sys.argv[3]); user=sys.argv[4]
path=home/'config.yaml'
def regular(p):
    info=p.lstat()
    if not p.is_absolute() or p.resolve()!=p or not stat.S_ISREG(info.st_mode): raise ValueError('unsafe_path')
    return info
def read(p):
    regular(p); raw=p.read_text()
    try: return json.loads(raw),True
    except ValueError: return yaml.safe_load(raw),False
def replacement(p, text, metadata):
    info=regular(metadata)
    fd, name=tempfile.mkstemp(prefix='.school-mcp-',dir=p.parent)
    try:
        # Native cp preserves macOS ACLs/xattrs too; copy2 alone does not.
        subprocess.run(['cp','-p',str(metadata),name],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        with os.fdopen(fd,'w') as stream:
            os.fchmod(stream.fileno(),stat.S_IMODE(info.st_mode))
            if os.geteuid()==0: os.fchown(stream.fileno(),info.st_uid,info.st_gid)
            stream.seek(0);stream.truncate()
            stream.write(text);stream.flush();os.fsync(stream.fileno())
        # macOS ACLs aren't copied by copy2; Linux ACL xattrs are. Preserve any
        # readable xattrs explicitly and fail on errors rather than lose ACLs.
        if hasattr(os,'listxattr'):
            for nameattr in os.listxattr(metadata): os.setxattr(name,nameattr,os.getxattr(metadata,nameattr))
        os.replace(name,p)
        fd=os.open(p.parent,os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(name): os.unlink(name)
def expected_toolsets(servers):
    # The school account has no direct Core socket access. Do not activate a
    # dormant multimodal entry or invent a toolset before its owner installs it.
    multimodal=servers.get('multimodal')
    if multimodal is not None and not isinstance(multimodal,dict): raise ValueError('invalid_multimodal')
    return school_toolsets({k:v for k,v in servers.items() if k!='moodle-core'})
def candidate():
    info=regular(path)
    if info.st_uid!=pwd.getpwnam(user).pw_uid: raise ValueError('config_owner')
    cfg,is_json=read(path)
    if not isinstance(cfg,dict): raise ValueError('invalid_config')
    servers=cfg.setdefault('mcp_servers',{})
    if not isinstance(servers,dict): raise ValueError('invalid_servers')
    # Remove the obsolete direct-Core entry, without executing its command.
    servers.pop('moodle-core',None)
    # Never replace/enable the multimodal entry: its script owns it.
    toolsets=cfg.setdefault('platform_toolsets',{})
    permitted=set(RESEARCH_TOOLSETS)|{'mcp-multimodal'}
    if not isinstance(toolsets,dict): raise ValueError('invalid_toolsets')
    for surface in ('feishu','cli'):
        current=toolsets.get(surface)
        if not isinstance(current,list) or len(current)!=len(set(current)) or set(current)-permitted or not set(RESEARCH_TOOLSETS)<=set(current):
            raise ValueError('unexpected_toolset')
    expected=expected_toolsets(servers)
    for surface in ('feishu','cli'): toolsets[surface]=expected
    text=json.dumps(cfg,ensure_ascii=False,indent=2)+'\n' if is_json else yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False)
    return text
try:
    if phase=='preflight':
        candidate()
        plugins=home/'plugins'
        if not plugins.is_dir() or plugins.is_symlink() or plugins.resolve()!=plugins: raise ValueError('unsafe_plugins')
        for suffix in ('school_ingress.new','school_ingress.previous'):
            p=plugins/suffix
            if p.exists() or p.is_symlink(): raise ValueError('stale_plugin_stage')
        old=plugins/'school_ingress'
        if old.is_symlink() or (old.exists() and not old.is_dir()): raise ValueError('unsafe_plugin')
    elif phase=='patch':
        if path.read_bytes()!=(backup/'config.yaml').read_bytes(): raise ValueError('config_changed_since_backup')
        text=candidate()
        (backup/'config-patched').touch(mode=0o600)
        replacement(path,text,path)
    elif phase=='restore':
        replacement(path,(backup/'config.yaml').read_text(),backup/'config.yaml')
    elif phase=='regression':
        def checks(name):
            rows={}
            for line in (backup/('preflight-'+name)).read_text().splitlines():
                m=re.fullmatch(r'(PASS|MISSING|FAIL) ([A-Za-z0-9_.-]+)',line)
                if not m or m[2] in rows: raise ValueError('invalid_receipt')
                rows[m[2]]=m[1]
            if not rows: raise ValueError('empty_receipt')
            return rows
        before,after=checks('before'),checks('after')
        if set(before)-set(after) or any(v!='PASS' and before.get(k)=='PASS' for k,v in after.items()) or any(v!='PASS' and k not in before for k,v in after.items()): raise ValueError('regression')
        for name in ('mcp.tool_allowlist','plugins.school_ingress_mount'):
            if after.get(name)!='PASS': raise ValueError('unresolved_wiring')
    elif phase=='verify':
        cfg,_=read(path)
        if 'moodle-core' in cfg['mcp_servers']: raise ValueError('direct_core_entry')
        if any(cfg['platform_toolsets'][s]!=expected_toolsets(cfg['mcp_servers']) for s in ('feishu','cli')): raise ValueError('toolset_drift')
    else: raise ValueError('invalid_phase')
except Exception:
    raise SystemExit('ABORT school-mcp '+phase+' failed; no private diagnostics printed')
print('PASS school-mcp '+phase)
PY
}
preflight_school() {
  local phase=$1 rc=0
  if [[ -n "${WIRE_SCHOOL_PREFLIGHT_COMMAND:-}" ]]; then
    WIRE_SCHOOL_PHASE="$phase" "$WIRE_SCHOOL_PREFLIGHT_COMMAND" > "$BK/preflight-$phase" 2> "$BK/preflight-$phase.err" || rc=$?
  else
    env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/core:$SOURCE" "$PY" -m adapters.secretary_school.preflight \
      "$SCHOOL_HOME" --lark-env-file /etc/assisthub-core/school-lark.env \
      --protected-root /var/lib/assisthub-core --protected-root /home/hermes/.hermes \
      > "$BK/preflight-$phase" 2> "$BK/preflight-$phase.err" || rc=$?
  fi
  [[ "$rc" = 0 || "$rc" = 1 ]]
}
verify_school() {
  if [[ -n "${WIRE_SCHOOL_VERIFY_COMMAND:-}" ]]; then
    runuser -u "$SCHOOL_USER" -- "$WIRE_SCHOOL_VERIFY_COMMAND"
  else
    # stdin carries only reviewed helper code; no env/session secrets.
    runuser -u "$SCHOOL_USER" -- bash "$SOURCE/deploy/gha/mimi-wire-school-mcp.sh" --verify "$SOURCE" "$SCHOOL_HOME" "$PY" "$SCHOOL_USER"
  fi
}
# Run the same helper under the service identity without root backup access.
if [[ "${1:-}" = --verify ]]; then
  SOURCE=$2; SCHOOL_HOME=$3; PY=$4; SCHOOL_USER=$5
  helper verify "$SCHOOL_HOME" /nonexistent "$SCHOOL_USER"
  exit
fi
rollback() {
  trap - ERR HUP INT TERM
  set +e
  local failed=0
  step 'ROLLBACK school-mcp; backups retained'
  if [[ -f "$BK/config-patched" ]]; then helper restore "$SCHOOL_HOME" "$BK" "$SCHOOL_USER" || failed=1; fi
  if (( MUTATED )); then
    rm -rf "$SCHOOL_HOME/plugins/school_ingress" "$SCHOOL_HOME/plugins/school_ingress.new" || failed=1
    if (( HAD_PLUGIN )); then cp -a "$BK/school_ingress" "$SCHOOL_HOME/plugins/school_ingress" || failed=1; fi
    rm -rf "$SCHOOL_HOME/plugins/school_ingress.previous" || failed=1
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
if [[ -z "${WIRE_SCHOOL_SOURCE:-}" ]]; then
  SOURCE="/opt/assisthub-school/releases/$SRC_REV-school-mcp"
  if [[ -d "$SOURCE" && ! -L "$SOURCE" && -f "$SOURCE/.wire-rev" ]]; then
    [[ "$(cat "$SOURCE/.wire-rev")" = "$SRC_REV" ]]
  else
    [[ -f "${SRC_TGZ:?SRC_TGZ required}" && ! -e "$SOURCE" && ! -e "$SOURCE.tmp" ]]
    install -d -m 0755 "$SOURCE.tmp"
    tar -xzf "$SRC_TGZ" --no-same-owner -C "$SOURCE.tmp" deploy adapters core
    printf '%s\n' "$SRC_REV" > "$SOURCE.tmp/.wire-rev"
    chown -R root:root "$SOURCE.tmp"
    chmod -R u=rwX,go=rX "$SOURCE.tmp"
    mv "$SOURCE.tmp" "$SOURCE"
fi
fi
helper preflight "$SCHOOL_HOME" "$BK" "$SCHOOL_USER"
step SERVICE_READABILITY
PLUGIN="$SOURCE/deploy/hermes/plugins/school_ingress"
runuser -u "$SCHOOL_USER" -- test -r "$PLUGIN/plugin.yaml"
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SOURCE/deploy/hermes/plugins:$SOURCE/core:$SOURCE" \
  "$PY" -c 'import sys; sys.path=[p for p in sys.path if p]; import school_ingress; import adapters.multimodal.production' >/dev/null 2>&1
step BACKUP
install -d -m 0700 "$BK"
cp -a "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
if [[ -d "$SCHOOL_HOME/plugins/school_ingress" ]]; then
  cp -a "$SCHOOL_HOME/plugins/school_ingress" "$BK/school_ingress"; HAD_PLUGIN=1
fi
preflight_school before
step CANDIDATE
helper patch "$SCHOOL_HOME" "$BK" "$SCHOOL_USER"
MUTATED=1
cp -a "$PLUGIN" "$SCHOOL_HOME/plugins/school_ingress.new"
chown -R "$SCHOOL_USER:$SCHOOL_USER" "$SCHOOL_HOME/plugins/school_ingress.new"
if (( HAD_PLUGIN )); then mv "$SCHOOL_HOME/plugins/school_ingress" "$SCHOOL_HOME/plugins/school_ingress.previous"; fi
mv "$SCHOOL_HOME/plugins/school_ingress.new" "$SCHOOL_HOME/plugins/school_ingress"
preflight_school after
helper regression "$SCHOOL_HOME" "$BK" "$SCHOOL_USER"
verify_school
step RESTART
RESTARTED=1
systemctl restart "$UNIT" >/dev/null 2>&1
step VERIFY
systemctl is-active --quiet "$UNIT"
verify_school
rm -rf "$SCHOOL_HOME/plugins/school_ingress.previous"
trap - ERR HUP INT TERM
step 'VERIFIED isolated school config/plugin/toolsets only; no provider call; ~5-30s estimated school outage'

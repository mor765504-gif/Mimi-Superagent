#!/usr/bin/env bash
# C0 review + AUTH-6 required. Steps: resolve unit HERMES_HOME -> backup config/plugins
# -> unpack plugin -> baseline preflight -> patch two fields -> regression gate
# -> restart -> active/log gate.
# Estimated outage: one gateway restart, 5-30s (unmeasured). Rollback restores the
# exact config and previous plugin; no model/provider/key/persona edits.
set -eEuo pipefail
umask 077
BK=/root/runcaihub-backups/mimi-expansion-school-$(date -u +%Y%m%dT%H%M%S)-$$
LEAN=/opt/assisthub-lean
SCHOOL_HOME=''; SCHOOL_USER=''; NEW=''; MUTATED=0; RESTARTED=0; HAD_PLUGIN=0
step() { printf '%s\n' "$1"; }
school_preflight() {
  local phase=$1 rc
  step "$phase"
  # Both observations use the same integrated preflight and arguments. Exit 1
  # describes an incomplete existing layout, not a deployment regression.
  # Keep raw output private, including unexpected diagnostics/tracebacks.
  if PYTHONPATH="$LEAN/current/core:$LEAN/current" PYTHONDONTWRITEBYTECODE=1 \
      python3 - school-preflight "$SCHOOL_HOME" "$LEAN/current" \
      > "$BK/preflight-$phase.log" 2> "$BK/preflight-$phase.err" <<'PY'
# school-preflight
import sys
from adapters.secretary_school.preflight import main
sys.exit(main([sys.argv[2], '--lark-env-file', '/etc/assisthub-core/school-lark.env',
              '--protected-root', '/var/lib/assisthub-core',
              '--protected-root', '/home/hermes/.hermes']))
PY
  then rc=0; else rc=$?; fi
  PYTHONDONTWRITEBYTECODE=1 python3 - school-preflight-result \
      "$BK/preflight-$phase.log" "$BK/preflight-$phase.json" "$rc" <<'PY'
# school-preflight-result
import json, pathlib, re, sys
try:
    if int(sys.argv[4]) not in (0, 1): raise ValueError('preflight execution failed')
    checks = {}
    for line in pathlib.Path(sys.argv[2]).read_text().splitlines():
        match = re.fullmatch(r'(PASS|MISSING|FAIL) ([A-Za-z0-9_]+(?:[.-][A-Za-z0-9_]+)*)', line)
        if not match or match[2] in checks: raise ValueError('invalid check output')
        checks[match[2]] = match[1]
    if not checks: raise ValueError('no checks collected')
    pathlib.Path(sys.argv[3]).write_text(json.dumps(checks)+'\n')
except Exception:
    raise SystemExit('ABORT: school preflight evidence invalid; private diagnostics retained')
# Only validated check IDs and fixed status labels reach stdout.
for name, status in sorted(checks.items()):
    if status != 'PASS': print(status, name)
PY
}
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step "ROLLBACK school (line $1); backups retained"
  if (( RESTARTED )); then systemctl stop assisthub-school || exit 1; fi
  if (( MUTATED )); then
    cp -a "$BK/config.yaml" "$SCHOOL_HOME/config.yaml" || exit 1
    rm -rf "$SCHOOL_HOME/plugins/mimi_capabilities" || exit 1
    if (( HAD_PLUGIN )); then
      cp -a "$BK/plugins/mimi_capabilities" "$SCHOOL_HOME/plugins/" || exit 1
    fi
  fi
  if (( RESTARTED )); then
    systemctl restart assisthub-school
    systemctl is-active assisthub-school
  fi
  exit 1
}
trap 'rollback "$LINENO"' ERR HUP INT TERM

step PREFLIGHT
[ "$(id -u)" = 0 ]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]] || false
[ -f "${SRC_TGZ:?SRC_TGZ required}" ]
NEW="$LEAN/releases/$SRC_REV-mimi-expansion-school"
[ ! -e "$NEW" ] && [ ! -e "$NEW.tmp" ] || false
SETTINGS=$(python3 - school-settings <<'PY'
# school-settings
import pathlib, re, shlex, subprocess, sys
try:
    def prop(name):
        return subprocess.check_output(['systemctl','show','assisthub-school',
            '--property='+name,'--value'], text=True).strip()
    values = dict(item.split('=',1) for item in shlex.split(prop('Environment')) if '=' in item)
    # Resolve systemd precedence literally; never source any private env file.
    raw = prop('EnvironmentFiles')
    if re.sub(r'\S+ \(ignore_errors=(?:yes|no)\)', '', raw).strip():
        raise ValueError('unsupported environment file syntax')
    for filename, optional in re.findall(r'(\S+) \(ignore_errors=(yes|no)\)', raw):
        path = pathlib.Path(filename)
        if not path.exists() and optional == 'yes': continue
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition('=')
            if sep and key == 'HERMES_HOME':
                parts = shlex.split(value, comments=True)
                if len(parts) != 1: raise ValueError('ambiguous home')
                values[key] = parts[0]
    home = values['HERMES_HOME']
    if not pathlib.Path(home).is_absolute() or any(x in home for x in ('\n','\r','$','%','`')):
        raise ValueError('nonliteral home')
    user = prop('User')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', user): raise ValueError('invalid user')
    print(home); print(user)
except Exception:
    print('ABORT: school unit home could not be resolved', file=sys.stderr); sys.exit(1)
PY
)
SCHOOL_HOME=$(printf '%s\n' "$SETTINGS" | sed -n '1p')
SCHOOL_USER=$(printf '%s\n' "$SETTINGS" | sed -n '2p')
[ -f "$SCHOOL_HOME/config.yaml" ] && [ ! -L "$SCHOOL_HOME/config.yaml" ] || false
[ -d "$SCHOOL_HOME/plugins" ] && [ ! -L "$SCHOOL_HOME/plugins" ] || false
[ ! -e "$SCHOOL_HOME/plugins/mimi_capabilities.new" ]

step BACKUP
install -d -m 0700 "$BK"
cp -a "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
cp -a "$SCHOOL_HOME/plugins" "$BK/plugins"
if [ -e "$SCHOOL_HOME/plugins/mimi_capabilities" ] || [ -L "$SCHOOL_HOME/plugins/mimi_capabilities" ]; then HAD_PLUGIN=1; fi
step UNPACK
mkdir "$NEW.tmp"
tar -xzf "$SRC_TGZ" --no-same-owner -C "$NEW.tmp" deploy
mv "$NEW.tmp" "$NEW"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
PLUGIN="$NEW/deploy/hermes/plugins/mimi_capabilities"
[ -f "$PLUGIN/plugin.yaml" ] && [ -f "$PLUGIN/__init__.py" ] || false
step SERVICE_READABILITY
# Stage public source outside the private backup root, before mutating the profile.
# Exclude python -c's cwd entry so an old checkout cannot shadow the candidate.
if ! runuser -u "$SCHOOL_USER" -- test -r "$NEW/deploy/hermes/plugins/mimi_capabilities/__init__.py" ||
   ! runuser -u "$SCHOOL_USER" -- test -r "$NEW/deploy/hermes/plugins/mimi_capabilities/plugin.yaml" ||
   ! runuser -u "$SCHOOL_USER" -- env PYTHONPATH="$NEW/deploy/hermes/plugins:$LEAN/current/core:$LEAN/current" PYTHONDONTWRITEBYTECODE=1 \
       python3 -c 'import sys; sys.path = [p for p in sys.path if p]; import mimi_capabilities'; then
  step 'ABORT: school release is unreadable or plugin import failed for service user'
  exit 1
fi
school_preflight BASELINE
step SWITCH
MUTATED=1
cp -a "$PLUGIN" "$SCHOOL_HOME/plugins/mimi_capabilities.new"
chown -R "$SCHOOL_USER:$SCHOOL_USER" "$SCHOOL_HOME/plugins/mimi_capabilities.new"
rm -rf "$SCHOOL_HOME/plugins/mimi_capabilities"
mv "$SCHOOL_HOME/plugins/mimi_capabilities.new" "$SCHOOL_HOME/plugins/mimi_capabilities"
python3 - school-patch "$SCHOOL_HOME/config.yaml" <<'PY'
# school-patch
import json, os, pathlib, shutil, sys
try:
    path = pathlib.Path(sys.argv[2])
    text = path.read_text()
    try: config = json.loads(text); is_json = True
    except ValueError:
        import yaml
        config = yaml.safe_load(text); is_json = False
    if not isinstance(config, dict): raise ValueError('config mapping required')
    plugins = config.setdefault('plugins', {})
    enabled = plugins.setdefault('enabled', [])
    if not isinstance(enabled, list) or not all(isinstance(v,str) for v in enabled):
        raise ValueError('plugin list required')
    if 'mimi_capabilities' in plugins.get('disabled', []):
        raise ValueError('plugin explicitly disabled; C0 decision required')
    if 'mimi_capabilities' not in enabled: enabled.append('mimi_capabilities')
    config.setdefault('delegation', {})['fallback_providers'] = []
    out = json.dumps(config, ensure_ascii=False, indent=2)+'\n' if is_json else yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
    temp = path.with_name(path.name+'.mimi-new')
    if temp.exists() or temp.is_symlink(): raise ValueError('stale staging config')
    shutil.copy2(path, temp)
    # Preserve production ownership and mode; copy2 alone does not preserve uid/gid.
    info = path.stat()
    if os.geteuid() == 0: os.chown(temp, info.st_uid, info.st_gid)
    temp.write_text(out)
    os.replace(temp, path)
except Exception:
    print('ABORT: school config patch rejected', file=sys.stderr); sys.exit(1)
PY
step PROBE
school_preflight AFTER
PYTHONDONTWRITEBYTECODE=1 python3 - school-regression \
    "$BK/preflight-BASELINE.json" "$BK/preflight-AFTER.json" <<'PY'
# school-regression
import json, pathlib, sys
try:
    baseline, after = [json.loads(pathlib.Path(p).read_text()) for p in sys.argv[2:4]]
    failures = lambda checks: {name for name, status in checks.items() if status in ('MISSING', 'FAIL')}
    new_failures = failures(after) - failures(baseline)
    # A missing result cannot prove that a formerly failing check improved.
    disappeared = set(baseline) - set(after)
    unresolved = set()
    for name in ('plugins.mimi_capabilities_enabled', 'plugins.mimi_capabilities_mount'):
        if name in failures(baseline):
            if after.get(name) != 'PASS': unresolved.add(name)
        elif name not in baseline or name not in after:
            print('SKIP', name, '(check absent from preflight)')
    for label, names in (('REGRESSION', new_failures), ('NO_RESULT', disappeared), ('UNRESOLVED', unresolved)):
        for name in sorted(names): print(label, name)
except Exception:
    raise SystemExit('ABORT: school preflight comparison failed')
if new_failures or disappeared or unresolved:
    raise SystemExit('ABORT: school preflight regression gate failed')
PY
RESTARTED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
RESTARTED=1
systemctl restart assisthub-school
step VERIFY
sleep 10
systemctl is-active assisthub-school
# Logs are private: inspect silently; only a fixed result may reach stdout.
journalctl -u assisthub-school --since "$RESTARTED_AT" --no-pager > "$BK/restart.log"
python3 - school-logs "$BK/restart.log" <<'PY'
# school-logs
import pathlib, re, sys
text = pathlib.Path(sys.argv[2]).read_text()
error = re.search(r'(?im)(?:plugin|mimi_capabilities).*?(?:error|failed|exception|traceback|not found|cannot|unable)|(?:error|failed|exception|traceback).*?(?:plugin|mimi_capabilities)', text)
if error: raise SystemExit('ABORT: school plugin load error; private log retained')
PY
trap - ERR HUP INT TERM
step 'VERIFIED school active; config/plugins and private logs retained in backups'

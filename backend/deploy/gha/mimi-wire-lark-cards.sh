#!/usr/bin/env bash
# C0 only: shared Hermes code, no config/ACL/Core changes or Lark sends.
# Each gateway restart: estimated 5-30s outage, unmeasured.
set -eEuo pipefail
umask 022
UNITS=(hermes-gateway-7944f2ae.service assisthub-school.service)
PY=${WIRE_CARDS_PYTHON:-/usr/bin/python3}
SOURCE=${WIRE_CARDS_SOURCE:-}
BK=${WIRE_CARDS_BACKUPS:-/root/runcaihub-backups}/mimi-wire-lark-cards-$(date -u +%Y%m%dT%H%M%S)-$$
TARGET=''; BACKED=0; CHANGED=0; RESTARTED=0
USERS=(); ROOTS=(); PYS=()
step() { printf '%s\n' "$1"; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  local failed=0
  step 'ROLLBACK shared Hermes code; private backups retained'
  if (( BACKED && CHANGED )); then
    "$PY" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --restore-dir "$BK/code" > "$BK/rollback.log" 2>&1 || failed=1
  fi
  # Both consume shared files: restart both after any attempted restart, even
  # when systemctl failed before returning a successful receipt.
  if (( RESTARTED )); then
    for unit in "${UNITS[@]}"; do
      systemctl restart "$unit" > /dev/null 2>&1 || failed=1
      systemctl is-active --quiet "$unit" || failed=1
    done
  fi
  if (( failed )); then step 'ROLLBACK incomplete; C0 recovery required'; fi
  exit 1
}
trap rollback ERR HUP INT TERM
step PREFLIGHT
[[ "$(id -u)" = 0 ]]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
if [[ -z "$SOURCE" ]]; then
  [[ -f "${SRC_TGZ:?SRC_TGZ required}" ]]
  SOURCE=/opt/assisthub-school/releases/$SRC_REV-lark-cards
  [[ ! -e "$SOURCE" && ! -L "$SOURCE" ]] || exit 1
  # Reject traversal everywhere; links/devices only matter in unpacked prefixes.
  "$PY" - "$SRC_TGZ" "$SOURCE" <<'PYSTAGE' || exit 1
import pathlib,shutil,sys,tarfile
source=pathlib.Path(sys.argv[2])
# Exclusive creation is outside the cleanup block: never remove an existing path.
source.mkdir(mode=0o755,parents=True,exist_ok=False)
try:
    with tarfile.open(sys.argv[1]) as t:
        members=[]
        for m in t.getmembers():
            p=pathlib.PurePosixPath(m.name)
            if p.is_absolute() or '..' in p.parts:
                raise SystemExit('ABORT unsafe source archive')
            if p.parts and p.parts[0] in ('deploy','adapters','core','attendance'):
                if not (m.isfile() or m.isdir()):
                    raise SystemExit('ABORT unsafe source archive')
                members.append(m)
        t.extractall(source,members=members)
except BaseException:
    shutil.rmtree(source)
    raise
PYSTAGE
fi
[[ -f "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" ]]
for unit in "${UNITS[@]}"; do
  shown=$(systemctl show "$unit" -p User -p WorkingDirectory -p ExecStart)
  resolved=$("$PY" - "$shown" <<'PYTARGET'
import pathlib,re,stat,sys
rows=dict(line.partition('=')[::2] for line in sys.argv[1].splitlines() if '=' in line)
user=rows.get('User','')
executables=re.findall(r'\bpath=([^ ;]+)',rows.get('ExecStart',''))
if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*',user) or user=='root' or len(executables)!=1:
    raise SystemExit('ABORT service target missing or ambiguous')
exe=executables[0]
match=re.fullmatch(r'(/.+)/venv/bin/(?:python|hermes)',exe)
if not match or str(pathlib.Path(exe))!=exe:
    raise SystemExit('ABORT service interpreter does not belong to Hermes installation')
root=pathlib.Path(match[1])
python=root/'venv/bin/python'
try:
    # WorkingDirectory is the profile home, not the shared code installation.
    if not root.is_absolute() or root.resolve(strict=True)!=root:
        raise SystemExit('ABORT Hermes installation root missing or ambiguous')
    metadata=root.stat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid!=0 or metadata.st_mode & 0o022:
        raise SystemExit('ABORT Hermes installation root must be a root-owned non-writable directory')
    resolved=python.resolve(strict=True)
    if not resolved.is_relative_to(root) or not stat.S_ISREG(resolved.stat().st_mode):
        raise SystemExit('ABORT service interpreter does not belong to Hermes installation')
except (OSError,RuntimeError):
    raise SystemExit('ABORT Hermes installation root or interpreter unavailable')
print(user);print(root);print(python)
PYTARGET
  )
  USERS+=("${resolved%%$'\n'*}")
  rest=${resolved#*$'\n'}; ROOTS+=("${rest%%$'\n'*}"); PYS+=("${rest#*$'\n'}")
  systemctl is-active --quiet "$unit"
done
if [[ "${ROOTS[0]}" != "${ROOTS[1]}" ]]; then
  printf '%s\n' 'ABORT services do not share a Hermes installation' >&2
  exit 1
fi
TARGET=${ROOTS[0]}
# Bootstrap Python only stages and resolves targets; patch/restore use Hermes.
PY=${PYS[0]}
step 'BACKUP shared patched files'
install -d -m 0700 "$BK"
"$PY" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --check > "$BK/check.log" 2>&1
"$PY" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --backup-dir "$BK/code" > "$BK/backup.log" 2>&1
BACKED=1
# Read-only candidate planning under BOTH consumers before any code write.
for index in 0 1; do
  runuser -u "${USERS[$index]}" -- env PYTHONDONTWRITEBYTECODE=1 \
    "${PYS[$index]}" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --check > "$BK/preflight-$index.log" 2>&1
done
step CANDIDATE
CHANGED=1
"$PY" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" > "$BK/patch.log" 2>&1
# Idempotence and dependency checks execute against the actual shared files.
"$PY" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --check > "$BK/idempotence.log" 2>&1
for index in 0 1; do
  runuser -u "${USERS[$index]}" -- env PYTHONDONTWRITEBYTECODE=1 \
    "${PYS[$index]}" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --verify-installed > "$BK/import-$index.log" 2>&1
  # Existing #143 suite: actual installation used as audited source and SDK.
  # No pinned-source requirement on a production archive without its Git object.
  # This suite uses synthetic homes/transports and cannot send Lark messages.
  runuser -u "${USERS[$index]}" -- env PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$SOURCE/deploy/hermes:$SOURCE/core:$SOURCE" \
    HERMES_UI_AUDITED_SOURCE_ROOT="$TARGET" HERMES_UI_SDK_PATH="$TARGET" HERMES_UI_PYTHON="${PYS[$index]}" \
    "${PYS[$index]}" -m unittest \
      test_feishu_card_style test_feishu_result_cards test_feishu_task_cards test_feishu_ui_delivery test_feishu_evidence_views test_cards_wiring \
      test_patch_hermes_feishu_ui.PortableSourceTests \
      test_patch_hermes_feishu_ui.AuditedPatchTests \
      test_patch_hermes_feishu_ui.AuditedInstalledNativeTests \
      > "$BK/tests-$index.log" 2>&1
  # 0 tests and skipped source/native checks cannot qualify as a pass.
  if ! "$PY" - "$BK/tests-$index.log" <<'PYTESTS'
import pathlib,re,sys
s=pathlib.Path(sys.argv[1]).read_text()
m=re.search(r'Ran (\d+) tests? in',s)
if not m or int(m[1])==0 or re.search(r'\bskipped\b|\bFAILED\b',s) or not re.search(r'^OK$',s,re.M):
    raise SystemExit('ABORT regression suite incomplete')
PYTESTS
  then false; fi
done
for index in 0 1; do
  unit=${UNITS[$index]}
  step "RESTART $unit; estimated outage 5-30s"
  RESTARTED=1
  systemctl restart "$unit" > /dev/null 2>&1
  systemctl is-active --quiet "$unit"
  runuser -u "${USERS[$index]}" -- env PYTHONDONTWRITEBYTECODE=1 \
    "${PYS[$index]}" "$SOURCE/deploy/hermes/patch_hermes_feishu_ui.py" "$TARGET" --verify-installed > "$BK/verify-$index.log" 2>&1
done
trap - ERR HUP INT TERM
step 'VERIFIED shared code and regression only; U5 device acceptance pending; no Lark messages sent'

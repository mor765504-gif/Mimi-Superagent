#!/usr/bin/env bash
# Standalone watcher installation; never switches the Core release.
set -eEuo pipefail
umask 077

# Synthetic filesystem rebasing only. Production leaves this variable unset.
TEST_ROOT=${HERMES_CONFIG_ACL_TEST_ROOT:-}
[[ -z "$TEST_ROOT" || ( "$TEST_ROOT" = /* && -d "$TEST_ROOT" ) ]] || false
CONFIG="$TEST_ROOT/home/hermes/.hermes/config.yaml"
LIBEXEC="$TEST_ROOT/usr/local/libexec/assisthub"
SYSTEMD="$TEST_ROOT/etc/systemd/system"
BK="$TEST_ROOT/root/runcaihub-backups/hermes-config-acl-$(date -u +%Y%m%dT%H%M%S)-$$"
FILES=("$LIBEXEC/hermes-config-acl.sh" "$SYSTEMD/hermes-config-acl.path" "$SYSTEMD/hermes-config-acl.service")
NAMES=(hermes-config-acl.sh hermes-config-acl.path hermes-config-acl.service)
HAD=(0 0 0)
READY=0; MUTATED=0; STAGE=''
step() { printf '%s\n' "$1"; }
cleanup() { if [[ -n "$STAGE" ]]; then rm -rf -- "$STAGE"; fi; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step ROLLBACK
  local i failed=0
  # Failed preflight has no authority to mutate system services/files.
  if (( READY )); then
    systemctl disable --now hermes-config-acl.path >/dev/null 2>&1 || failed=1
    systemctl stop hermes-config-acl.service >/dev/null 2>&1 || failed=1
    systemctl reset-failed hermes-config-acl.path hermes-config-acl.service >/dev/null 2>&1 || true
    if (( MUTATED )); then
      for i in 0 1 2; do
        if rm -f -- "${FILES[$i]}"; then
          if (( HAD[i] )); then
            cp -a -- "$BK/${NAMES[$i]}" "${FILES[$i]}" || failed=1
          fi
        else failed=1
        fi
      done
    fi
    systemctl daemon-reload >/dev/null 2>&1 || failed=1
  fi
  cleanup || failed=1
  if (( failed )); then step 'ROLLBACK incomplete; backups retained'; fi
  exit 1
}
trap rollback ERR HUP INT TERM

step PREFLIGHT
[ "$(id -u)" = 0 ]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]] || false
[ -f "${SRC_TGZ:-}" ]
id hermes >/dev/null 2>&1
id assisthub-core >/dev/null 2>&1
for cmd in getfacl setfacl systemctl runuser stat install tar bash sleep; do
  command -v "$cmd" >/dev/null
done
[ ! -L "$CONFIG" ] && [ -f "$CONFIG" ] || false
[ "$(stat -c '%U' -- "$CONFIG")" = hermes ]
CONFIG_ATTR=$(stat -c '%u:%g:%a' -- "$CONFIG")
for i in 0 1 2; do
  if [ -e "${FILES[$i]}" ] || [ -L "${FILES[$i]}" ]; then
    [ -f "${FILES[$i]}" ] || [ -L "${FILES[$i]}" ]
    HAD[$i]=1
  fi
done
READY=1

step BACKUP
install -d -m 0700 "$BK"
for i in 0 1 2; do
  if (( HAD[i] )); then cp -a -- "${FILES[$i]}" "$BK/${NAMES[$i]}"; fi
done

step INSTALL
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/hermes-config-acl-stage-XXXXXXXX")
tar -xzf "$SRC_TGZ" --no-same-owner -C "$STAGE" \
  deploy/systemd/hermes-config-acl.path \
  deploy/systemd/hermes-config-acl.service \
  deploy/systemd/hermes-config-acl.sh >/dev/null 2>&1
CANDIDATE="$STAGE/deploy/systemd"
for name in "${NAMES[@]}"; do
  [ ! -L "$CANDIDATE/$name" ] && [ -f "$CANDIDATE/$name" ] || false
done
bash -n "$CANDIDATE/hermes-config-acl.sh" >/dev/null 2>&1
if command -v systemd-analyze >/dev/null; then
  systemd-analyze verify "$CANDIDATE/hermes-config-acl.path" \
    "$CANDIDATE/hermes-config-acl.service" >/dev/null 2>&1
fi
# All candidate checks precede changes to the installed watcher.
MUTATED=1
install -d -o root -g root -m 0755 "$LIBEXEC"
install -d -o root -g root -m 0755 "$SYSTEMD"
for i in 0 1 2; do
  # Unlink first so installation cannot follow a previous symlink.
  rm -f -- "${FILES[$i]}"
  mode=0644
  if (( i == 0 )); then mode=0755; fi
  install -o root -g root -m "$mode" "$CANDIDATE/${NAMES[$i]}" "${FILES[$i]}"
done
systemctl daemon-reload >/dev/null 2>&1
systemctl reset-failed hermes-config-acl.path hermes-config-acl.service >/dev/null 2>&1 || true

step ENABLE
systemctl enable --now hermes-config-acl.path >/dev/null 2>&1
systemctl start hermes-config-acl.service >/dev/null 2>&1

# Checks expose only yes/no, never ACL output or config content.
yes_no() {
  if "$@" >/dev/null 2>&1; then step yes; else step no; return 1; fi
}
path_active() {
  local value
  value=$(systemctl is-active hermes-config-acl.path 2>/dev/null) || return 1
  [[ "$value" = active ]]
}
service_success() {
  local value
  value=$(systemctl show hermes-config-acl.service --property=Result --value 2>/dev/null) || return 1
  [[ "$value" = success ]]
}
service_not_failed() {
  local state result
  state=$(systemctl show hermes-config-acl.service --property=ActiveState --value 2>/dev/null) || return 1
  result=$(systemctl show hermes-config-acl.service --property=Result --value 2>/dev/null) || return 1
  [[ "$state" != failed && "$result" != start-limit-hit ]]
}
acl_present() {
  local value line
  value=$(getfacl -cp -- "$CONFIG" 2>/dev/null) || return 1
  while IFS= read -r line; do
    line=${line%%[[:space:]]*}
    if [[ "$line" = user:assisthub-core:r-- ]]; then return 0; fi
  done <<< "$value"
  return 1
}
config_unchanged() {
  local attributes owner
  [ ! -L "$CONFIG" ] && [ -f "$CONFIG" ] || return 1
  owner=$(stat -c '%U' -- "$CONFIG" 2>/dev/null) || return 1
  attributes=$(stat -c '%u:%g:%a' -- "$CONFIG" 2>/dev/null) || return 1
  [[ "$owner" = hermes && "$attributes" = "$CONFIG_ATTR" ]]
}
step VERIFY
# Let delayed trigger loops exceed the default systemd start-rate window.
sleep "${HERMES_CONFIG_ACL_SETTLE_SECONDS:-12}"
yes_no path_active
yes_no service_not_failed
yes_no service_success
yes_no acl_present
yes_no runuser -u assisthub-core -- test -r "$CONFIG"
yes_no config_unchanged
cleanup
trap - ERR HUP INT TERM

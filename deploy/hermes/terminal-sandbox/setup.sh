#!/bin/bash
# Idempotent infrastructure setup. No Docker group/socket/sudo grants.
set -euo pipefail
sandbox_preflight() {
  id || return
  python3 --version || return
  pdftotext -v || return
}

check_required_units() {
  local unit
  for unit in "$@"; do
    systemctl is-active --quiet "$unit" || return 1
  done
}

setup_handoff_mount() {
  local source=$1 handoff=$2 mount_unit=$3 unit_dir=${4:-/etc/systemd/system}
  local media_unit actual required
  # Never hide unrelated files or remount an unrelated filesystem.
  if mountpoint -q "$handoff"; then
    [ "$(stat -c '%d:%i' "$source")" = "$(stat -c '%d:%i' "$handoff")" ] || {
      echo 'handoff mount does not match sandbox source' >&2; return 1;
    }
  else
    if [ -d "$handoff" ] && [ -n "$(ls -A "$handoff")" ]; then
      echo 'handoff target contains unowned files' >&2; return 1
    fi
    install -d -m 755 "$handoff"
  fi
  media_unit=$(systemd-escape --path --suffix=mount "$handoff")
  cat > "$unit_dir/$media_unit" <<EOF
[Unit]
Description=Mimi artifacts read-only no-symlink view for gateway
Requires=$mount_unit
After=$mount_unit
Before=hermes-gateway-7944f2ae.service
[Mount]
What=$source
Where=$handoff
Type=none
Options=bind,ro,nosuid,nodev,noexec,nosymfollow
[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now "$media_unit"
  # enable --now leaves an already active mount unchanged. Enforce its VFS flags.
  if ! mount -o remount,bind,ro,nosuid,nodev,noexec,nosymfollow "$handoff"; then
    echo 'kernel must support nosymfollow; handoff remount failed (no downgrade)' >&2
    return 1
  fi
  actual=$(findmnt -rn -M "$handoff" -o VFS-OPTIONS) || return 1
  for required in ro nosuid nodev noexec nosymfollow; do
    case ",$actual," in
      *",$required,"*) ;;
      *) echo "handoff missing required mount option $required: $actual" >&2; return 1 ;;
    esac
  done
  printf 'handoff VFS options: %s\n' "$actual"
}

main() {
[ "$(id -u)" = 0 ] || { echo 'root required' >&2; exit 1; }
here=$(cd -- "$(dirname -- "$0")" && pwd)
# Targeted repair of the existing infrastructure; no SSH or gateway restart.
if [ "${1:-}" = --handoff-only ]; then
  [ "$#" = 1 ] || { echo 'usage: setup.sh [--handoff-only]' >&2; exit 1; }
  mountpoint -q /srv/mimi-sandbox || { echo 'existing sandbox mount required' >&2; exit 1; }
  setup_handoff_mount /srv/mimi-sandbox/handoff /home/hermes/.hermes/cache/documents/sandbox \
    "$(systemd-escape --path --suffix=mount /srv/mimi-sandbox)"
  return
fi
[ "$#" = 0 ] || { echo 'usage: setup.sh [--handoff-only]' >&2; exit 1; }
for cmd in bwrap pdftotext python3 sshd setfacl mkfs.ext4; do
  command -v "$cmd" >/dev/null || { echo "missing OS package/tool: $cmd" >&2; exit 1; }
done
if ! id mimi-sandbox >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /srv/mimi-sandbox/home --shell /bin/sh mimi-sandbox
fi
# Never silently strip existing groups or repurpose an unrelated user.
[ "$(id -Gn mimi-sandbox)" = mimi-sandbox ] || { echo 'unexpected sandbox groups' >&2; exit 1; }
# PAM login permits locked password with pubkey; password auth disabled below.
install -d -m 700 /var/lib/mimi-terminal-sandbox
install -d -m 755 /srv/mimi-sandbox /etc/mimi-sandbox /usr/local/lib/mimi-terminal-sandbox
image=/var/lib/mimi-terminal-sandbox/workspace.ext4
if [ ! -e "$image" ]; then
  [ "$(df -Pm /var/lib | awk 'END {print $4}')" -ge 1024 ] || { echo 'need 1GiB free before setup' >&2; exit 1; }
  truncate -s 512M "$image"
  chmod 600 "$image"
  mkfs.ext4 -q -m 0 "$image"
fi
mount_unit=$(systemd-escape --path --suffix=mount /srv/mimi-sandbox)
cat > "/etc/systemd/system/$mount_unit" <<EOF
[Unit]
Description=Mimi sandbox bounded 512MiB workspace
[Mount]
What=$image
Where=/srv/mimi-sandbox
Type=ext4
Options=loop,nosuid,nodev,noexec
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now "$mount_unit"
install -d -m 700 -o mimi-sandbox -g mimi-sandbox /srv/mimi-sandbox/home /srv/mimi-sandbox/tmp /srv/mimi-sandbox/state
install -d -m 755 -o hermes -g hermes /srv/mimi-sandbox/inbox
install -d -m 750 -o mimi-sandbox -g mimi-sandbox /srv/mimi-sandbox/handoff
setfacl -m u:hermes:rx,d:u:hermes:rx /srv/mimi-sandbox/handoff
# Ubuntu userns policy: allow only this root-owned, sandbox-group executable.
# Preserve the global AppArmor/sysctl restrictions and /usr/bin/bwrap profile.
install -m 750 -o root -g mimi-sandbox /usr/bin/bwrap /usr/local/lib/mimi-terminal-sandbox/bwrap
cat > /etc/apparmor.d/mimi-terminal-sandbox <<'EOF'
abi <abi/4.0>,
include <tunables/global>
profile mimi-terminal-sandbox /usr/local/lib/mimi-terminal-sandbox/bwrap flags=(unconfined) {
  userns,
}
EOF
apparmor_parser -r /etc/apparmor.d/mimi-terminal-sandbox
install -m 755 "$here/launcher.py" /usr/local/lib/mimi-terminal-sandbox/launcher.py
key=/home/hermes/.hermes/mimi-sandbox-key
if [ ! -f "$key" ]; then
  runuser -u hermes -- ssh-keygen -q -t ed25519 -N '' -f "$key"
fi
install -m 644 "$key.pub" /etc/mimi-sandbox/authorized_keys
if [ ! -f /etc/mimi-sandbox/ssh_host_ed25519_key ]; then
  ssh-keygen -q -t ed25519 -N '' -f /etc/mimi-sandbox/ssh_host_ed25519_key
fi
printf '[127.0.0.1]:2227 %s\n' "$(cat /etc/mimi-sandbox/ssh_host_ed25519_key.pub)" > /etc/mimi-sandbox/known_hosts
cat > /etc/mimi-sandbox/sshd_config <<'EOF'
Port 2227
ListenAddress 127.0.0.1
HostKey /etc/mimi-sandbox/ssh_host_ed25519_key
PidFile /run/mimi-sandbox-sshd.pid
AuthorizedKeysFile /etc/mimi-sandbox/authorized_keys
AllowUsers mimi-sandbox
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AuthenticationMethods publickey
UsePAM yes
PermitUserEnvironment no
PermitUserRC no
AllowAgentForwarding no
AllowTcpForwarding no
X11Forwarding no
PermitTunnel no
PermitTTY no
GatewayPorts no
DisableForwarding yes
MaxSessions 8
ForceCommand /usr/local/lib/mimi-terminal-sandbox/launcher.py
Subsystem sftp internal-sftp
EOF
/usr/sbin/sshd -t -f /etc/mimi-sandbox/sshd_config
# Only this service sees this root-owned PAM account/session stack. The host
# sshd and global PAM files remain unchanged. pam_systemd would move login
# children into user.slice, escaping this service's MemoryMax/TasksMax.
cat > /etc/mimi-sandbox/pam-session <<'EOF'
account required pam_nologin.so
@include common-account
session required pam_loginuid.so
session required pam_limits.so
session required pam_unix.so
EOF
chown root:root /etc/mimi-sandbox/pam-session
chmod 644 /etc/mimi-sandbox/pam-session
cat > /etc/systemd/system/mimi-sandbox-sshd.service <<EOF
[Unit]
Description=Mimi sandbox loopback SSH entry (no forwarding)
Requires=$mount_unit
After=$mount_unit
[Service]
ExecStart=/usr/sbin/sshd -D -e -f /etc/mimi-sandbox/sshd_config
Restart=on-failure
KillMode=control-group
MemoryMax=768M
TasksMax=128
CPUQuota=100%
BindReadOnlyPaths=/etc/mimi-sandbox/pam-session:/etc/pam.d/sshd
[Install]
WantedBy=multi-user.target
EOF
handoff=/home/hermes/.hermes/cache/documents/sandbox
setup_handoff_mount /srv/mimi-sandbox/handoff "$handoff" "$mount_unit"
media_unit=$(systemd-escape --path --suffix=mount "$handoff")
systemctl enable --now mimi-sandbox-sshd.service
systemctl restart mimi-sandbox-sshd.service
check_required_units "$mount_unit" "$media_unit" mimi-sandbox-sshd.service || exit 1
# Prove namespace support and binary availability before gateway configuration.
probe=$(printf '%s\n' "$(declare -f sandbox_preflight)" 'sandbox_preflight' | base64 -w0)
for attempt in {1..10}; do
token=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
if runuser -u hermes -- ssh -F /dev/null -T -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile=/etc/mimi-sandbox/known_hosts -o IdentitiesOnly=yes \
  -i "$key" -p 2227 mimi-sandbox@127.0.0.1 "run $token 15 $probe" < /dev/null; then exit 0; fi
sleep 0.3
done
echo "sandbox SSH readiness failed" >&2
exit 1
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi

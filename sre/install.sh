#!/bin/sh
# Install or update the VPS state mirror. Run as root from a repository source tree.
#   sh install.sh          full state mirror + agent installation (may clone GitHub)
#   sh install.sh --agent-only      offline agent overlay + restart
#   sh install.sh --rollback-agent  restore previous code/unit + restart
set -eu
SRC=$(cd "$(dirname "$0")" && pwd)
LIB=/usr/local/lib/sre
HOME_DIR=/var/lib/sre-state
KEY=/root/.ssh/sre_state_ed25519
REMOTE=git@github.com:mor765504-gif/assisthub.git

# --agent-only is the offline overlay path: no clone, deploy key or state timer.
# Staging requires an explicit option; an inherited DESTDIR must not silently
# turn a live installation into a successful service-free packaging run.
INHERITED_DESTDIR=${DESTDIR+x}
DESTDIR=
STAGING=0
MODE=all
usage() { echo "usage: $0 [--agent-only|--rollback-agent] [--destdir /absolute/staging/root]" >&2; exit 2; }
while [ "$#" -gt 0 ]; do
  case "$1" in
    all|--agent-only|--rollback-agent) MODE=$1; shift ;;
    --destdir)
      [ "$#" -ge 2 ] || usage
      case "$2" in /|//*) usage ;; /*) ;; *) usage ;; esac
      DESTDIR=$2; STAGING=1; shift 2 ;;
    *) usage ;;
  esac
done
if [ "$STAGING" = 0 ] && [ "$INHERITED_DESTDIR" = x ]; then
  echo 'inherited DESTDIR is not accepted; use explicit --destdir /absolute/staging/root' >&2
  exit 2
fi
STATE_FILES='collect.py nodeprobe.py redact.py'
LIB="$DESTDIR$LIB"
UNITS="$DESTDIR/etc/systemd/system"
REPO_SRC=$(cd "$SRC/.." && pwd)
install -d -m 0755 "$LIB" "$UNITS"
# A second installer must not race the directory switches or rollback pointer.
mkdir "$LIB/.install-lock" || { echo "another install (or stale .install-lock) exists" >&2; exit 1; }
STAGE=
cleanup() {
  [ -z "$STAGE" ] || rm -rf "$STAGE"
  rmdir "$LIB/.install-lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
STAGE=$(mktemp -d "$LIB/.install.XXXXXXXX")

if [ "$MODE" = --rollback-agent ]; then
  [ -d "$LIB/previous" ] || { echo "no previous SRE installation" >&2; exit 1; }
  for name in agent sre-agent.service; do
    [ ! -e "$LIB/previous/$name" ] || cp -Rp "$LIB/previous/$name" "$STAGE/$name"
  done
  install -d -m 0755 "$STAGE/state"
  for name in $STATE_FILES; do
    [ ! -e "$LIB/previous/state/$name" ] || cp -p "$LIB/previous/state/$name" "$STAGE/state/"
  done
else
  install -d -m 0755 "$STAGE/agent/adapters/notify" "$STAGE/agent/adapters/lark_status" "$STAGE/state"
  install -m 0644 "$SRC"/agent/*.py "$STAGE/agent/"
  if [ "$MODE" = all ]; then
    install -m 0644 "$SRC"/state/*.py "$STAGE/state/"
  else
    for name in $STATE_FILES; do
      install -m 0644 "$SRC/state/$name" "$STAGE/state/"
    done
  fi
  # daemon.py runs by filename, so agent/ is already Python's import root.
  # factory -> outbox (stdlib); Lark rollback -> lark_status.lark (stdlib).
  # get_documents is an unused lazy API: no Core, P34, cards or CLI modules.
  install -m 0644 "$REPO_SRC/adapters/__init__.py" "$STAGE/agent/adapters/"
  for name in __init__ factory outbox lark; do
    install -m 0644 "$REPO_SRC/adapters/notify/$name.py" "$STAGE/agent/adapters/notify/"
  done
  for name in __init__ lark; do
    install -m 0644 "$REPO_SRC/adapters/lark_status/$name.py" "$STAGE/agent/adapters/lark_status/"
  done
  install -m 0644 "$SRC/systemd/sre-agent.service" "$STAGE/sre-agent.service"
fi

same_state() {
  if [ "$MODE" = all ]; then
    diff -r -x __pycache__ "$STAGE/state" "$LIB/state" >/dev/null 2>&1
  else
    for name in $STATE_FILES; do
      if [ -e "$STAGE/state/$name" ] || [ -e "$LIB/state/$name" ]; then
        cmp -s "$STAGE/state/$name" "$LIB/state/$name" || return 1
      fi
    done
  fi
}
if diff -r -x __pycache__ "$STAGE/agent" "$LIB/agent" >/dev/null 2>&1 &&
   same_state &&
   cmp -s "$STAGE/sre-agent.service" "$UNITS/sre-agent.service"; then
  echo "SRE agent payload unchanged; previous installation preserved"
else
  # Preserve the old agent directory and unit. Scoped overlays snapshot only
  # the daemon's state imports; publisher and unrelated files stay in place.
  # Snapshots are root-private and retained; a no-op never advances previous.
  if [ -e "$LIB/agent" ] || [ -e "$LIB/state" ] || [ -e "$UNITS/sre-agent.service" ]; then
    BACKUP=$(mktemp -d "$LIB/rollback.XXXXXXXX")
    [ ! -e "$LIB/agent" ] || cp -Rp "$LIB/agent" "$BACKUP/agent"
    if [ "$MODE" = all ]; then
      [ ! -e "$LIB/state" ] || cp -Rp "$LIB/state" "$BACKUP/state"
    else
      install -d -m 0755 "$BACKUP/state"
      for name in $STATE_FILES; do
        [ ! -e "$LIB/state/$name" ] || cp -p "$LIB/state/$name" "$BACKUP/state/"
      done
    fi
    [ ! -e "$UNITS/sre-agent.service" ] || cp -p "$UNITS/sre-agent.service" "$BACKUP/"
    ln -sfn "$BACKUP" "$LIB/previous"
    echo "previous installation saved: $BACKUP"
  fi
  REPLACE_DIRS=agent
  [ "$MODE" != all ] || REPLACE_DIRS='agent state'
  for name in $REPLACE_DIRS; do
    [ ! -e "$LIB/$name" ] || mv "$LIB/$name" "$STAGE/replaced-$name"
    [ ! -e "$STAGE/$name" ] || mv "$STAGE/$name" "$LIB/$name"
  done
  if [ "$MODE" != all ]; then
    install -d -m 0755 "$LIB/state"
    for name in $STATE_FILES; do
      if [ -e "$STAGE/state/$name" ]; then
        cp -p "$STAGE/state/$name" "$LIB/state/.$name.new"
        mv -f "$LIB/state/.$name.new" "$LIB/state/$name"
      else
        rm -f "$LIB/state/$name"
      fi
    done
  fi
  if [ -f "$STAGE/sre-agent.service" ]; then
    install -m 0644 "$STAGE/sre-agent.service" "$UNITS/.sre-agent.service.new"
    mv -f "$UNITS/.sre-agent.service.new" "$UNITS/sre-agent.service"
  else
    rm -f "$UNITS/sre-agent.service"
  fi
fi

# Root retains DAC override and group assignment for the 2770 core-owned spool.
# Do not chmod/chown the shared spool or silently change a drop-in's identity.
echo 'sre-agent requires User=root, Group=root; check systemd drop-ins before restarting.'
echo 'For a non-root override: grant traversal + rwx on the outbox and tmp/new, and membership in the outbox group (see sre/README.md).'
NOTIFY_ENV="$DESTDIR/etc/sre-agent/notify.env"
if [ ! -f "$NOTIFY_ENV" ] || ! grep -Eq '^[[:space:]]*ASSISTHUB_NOTIFY_BACKEND[[:space:]]*=' "$NOTIFY_ENV"; then
  echo 'WARNING: /etc/sre-agent/notify.env is missing or has no ASSISTHUB_NOTIFY_BACKEND; backend falls back to lark, and approvals will be disabled unless Lark credentials are configured.' >&2
fi
if [ "$STAGING" = 1 ]; then
  echo "staged SRE agent in $DESTDIR; no services changed"
  exit 0
fi
if [ "$MODE" != all ]; then
  systemctl daemon-reload
  systemctl restart sre-agent.service
  systemctl is-active --quiet sre-agent.service
  echo "agent: active"
  exit 0
fi
install -m 0644 "$SRC/systemd/sre-state.service" "$SRC/systemd/sre-state.timer" "$UNITS/"
install -d -m 0700 "$HOME_DIR"

[ -f "$KEY" ] || { echo "missing $KEY (deploy key registered on GitHub)"; exit 1; }
if [ ! -d "$HOME_DIR/repo/.git" ]; then
  GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" \
    git clone -q --single-branch --branch state/vps "$REMOTE" "$HOME_DIR/repo"
fi
# This clone may only ever push the state branch.
cat > "$HOME_DIR/repo/.git/hooks/pre-push" <<'HOOK'
#!/bin/sh
while read -r local_ref local_sha remote_ref remote_sha; do
  [ "$remote_ref" = "refs/heads/state/vps" ] || { echo "sre-state: only state/vps may be pushed" >&2; exit 1; }
done
HOOK
chmod 0755 "$HOME_DIR/repo/.git/hooks/pre-push"

systemctl daemon-reload
systemctl enable --now sre-state.timer sre-agent.service
systemctl restart sre-agent.service
echo "installed; timer: $(systemctl is-active sre-state.timer); agent: $(systemctl is-active sre-agent.service)"

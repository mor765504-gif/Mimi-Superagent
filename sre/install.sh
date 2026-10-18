#!/bin/sh
# Install or update the VPS state mirror. Run as root from a repository source tree.
#   sh install.sh          install code + units, clone state/vps once, enable timer
set -eu
SRC=$(cd "$(dirname "$0")" && pwd)
LIB=/usr/local/lib/sre
HOME_DIR=/var/lib/sre-state
KEY=/root/.ssh/sre_state_ed25519
REMOTE=git@github.com:mor765504-gif/assisthub.git

install -d -m 0755 "$LIB/state" "$LIB/agent"
install -m 0644 "$SRC"/state/*.py "$LIB/state/"
install -m 0644 "$SRC"/agent/*.py "$LIB/agent/"
# daemon.py is launched by filename: its own directory is the import root.
# Ship both notifier backends so Feishu rollback remains usable too.
REPO_SRC=$(cd "$SRC/.." && pwd)
install -d -m 0755 "$LIB/agent/adapters/notify" "$LIB/agent/adapters/lark_status" "$LIB/agent/deploy/hermes"
install -m 0644 "$REPO_SRC/adapters/__init__.py" "$LIB/agent/adapters/"
install -m 0644 "$REPO_SRC"/adapters/notify/*.py "$LIB/agent/adapters/notify/"
install -m 0644 "$REPO_SRC"/adapters/lark_status/*.py "$LIB/agent/adapters/lark_status/"
install -m 0644 "$REPO_SRC/deploy/hermes/wecom_cards.py" "$LIB/agent/deploy/hermes/"
install -m 0644 "$SRC/systemd/sre-state.service" "$SRC/systemd/sre-state.timer" "$SRC/systemd/sre-agent.service" /etc/systemd/system/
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

for f in "$LIB"/state/*.py "$LIB"/agent/*.py; do cmp -s "$f" "$SRC/$(basename "$(dirname "$f")")/$(basename "$f")" || { echo "install mismatch: $f"; exit 1; }; done
systemctl daemon-reload
systemctl enable --now sre-state.timer sre-agent.service
systemctl restart sre-agent.service
echo "installed; timer: $(systemctl is-active sre-state.timer); agent: $(systemctl is-active sre-agent.service)"

#!/usr/bin/env bash
# Usage: ops/deploy.sh {release|migrate|db-test|install|run-once|status}
# Deploys the committed ops/ tree (never the dirty tree). Secrets are never read or printed.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${ASSISTHUB_HOST:-root@23.27.96.243}
PORT=${ASSISTHUB_SSH_PORT:-2222}
SHA=$(git rev-parse --short=16 HEAD)
REL=/opt/assisthub/ops/releases/$SHA
PY=/opt/assisthub/intelligence-eval/venv/bin/python
S="ssh -p $PORT -o BatchMode=yes $HOST"
SECRETS=/etc/runcaihub/secrets

envrun() {
  local envs=$1; shift
  local props=""; for f in $envs; do props="$props -p EnvironmentFile=$f"; done
  $S "systemd-run --quiet --wait --pipe --collect -p User=assisthub -p Group=assisthub $props -p WorkingDirectory=/opt/assisthub/ops/current/ops $*"
}

case "${1:-}" in
  release)
    git diff --quiet HEAD -- ops || { echo "ops/ has uncommitted changes; commit first" >&2; exit 1; }
    git archive HEAD ops | $S "set -e; mkdir -p $REL; tar -x -C $REL; chown -R root:root $REL; chmod -R go-w,a+rX $REL; ln -sfn $REL /opt/assisthub/ops/current.new; mv -T /opt/assisthub/ops/current.new /opt/assisthub/ops/current; echo release $SHA" ;;
  migrate) envrun "$SECRETS/neon-prod.env" $PY -m assisthub_ops migrate ;;
  db-test) envrun "$SECRETS/neon-prod.env" /bin/sh -c "'OPS_TEST_DATABASE_URL=\$DATABASE_URL exec $PY -m unittest discover -s tests -v'" ;;
  install)
    $S "set -e; cp /opt/assisthub/ops/current/ops/systemd/assisthub-ops-probe.{service,timer} /etc/systemd/system/; systemctl daemon-reload; systemctl enable --now assisthub-ops-probe.timer; systemctl is-active assisthub-ops-probe.timer" ;;
  run-once) $S "systemctl start assisthub-ops-probe.service; systemctl show assisthub-ops-probe.service -p Result,ExecMainStatus --no-pager; journalctl -u assisthub-ops-probe.service -n 5 -o cat --no-pager" ;;
  status) envrun "$SECRETS/neon-app.env" $PY -m assisthub_ops status ;;
  *) echo "usage: $0 {release|migrate|db-test|install|run-once|status}" >&2; exit 2 ;;
esac

#!/usr/bin/env bash
# Usage: deploy/deploy.sh {release|migrate|db-test|moodle|extractor|api|all}
# Deploys the committed HEAD (never the dirty tree) to the AssistHub VPS.
set -euo pipefail
cd "$(dirname "$0")/.."  # the attendance root, standalone or inside the monorepo
TREE="HEAD:$(git rev-parse --show-prefix)"  # archive only this subtree
: "${ASSISTHUB_HOST:?ASSISTHUB_HOST must be explicitly provided}"
: "${ASSISTHUB_SSH_PORT:?ASSISTHUB_SSH_PORT must be explicitly provided}"
HOST=$ASSISTHUB_HOST
PORT=$ASSISTHUB_SSH_PORT
SHA=$(git rev-parse --short=16 HEAD)
REL=/opt/assisthub/attendance/releases/$SHA
PY=/opt/assisthub/intelligence-eval/venv/bin/python
S="ssh -p $PORT -o BatchMode=yes $HOST"

release() {
  git diff --quiet HEAD || { echo "working tree dirty; commit first" >&2; exit 1; }
  git -C "$(git rev-parse --show-toplevel)" archive "$TREE" | $S "set -e; mkdir -p $REL; tar -x -C $REL; chown -R assisthub:assisthub /opt/assisthub/attendance; chmod -R go-w $REL; ln -sfn $REL /opt/assisthub/attendance/current.new; mv -T /opt/assisthub/attendance/current.new /opt/assisthub/attendance/current; echo release $SHA"
}
# Run as the assisthub user with secret env files loaded by systemd (as for the
# production services); secrets are never read or printed by this script.
envrun() {
  local envs=$1; shift
  local props=""; for f in $envs; do props="$props -p EnvironmentFile=$f"; done
  $S "systemd-run --quiet --wait --pipe --collect -p User=assisthub -p Group=assisthub $props -p WorkingDirectory=/opt/assisthub/attendance/current/extractor $*"
}
migrate() { envrun /etc/runcaihub/secrets/neon-prod.env $PY -m attendance migrate; }
db_test() {
  envrun /etc/runcaihub/secrets/neon-prod.env /bin/sh -c "'ATTENDANCE_TEST_DATABASE_URL=\$DATABASE_URL exec $PY -m unittest discover -s tests -v'"
}
moodle() {
  $S "set -e; cd /opt/assisthub/moodle; B=backups/attendance-\$(date -u +%Y%m%dT%H%M%SZ); mkdir -p \$B; cp collector.mjs attendance_helpers.mjs attendance_capture.mjs Dockerfile compose.yaml \$B/; cp attendance_watch.mjs login_monitor.mjs lean_spool.mjs lean_mapping.mjs \$B/ 2>/dev/null || true;
      mkdir -p gateway;
      for f in package.json entrypoint.sh collector.mjs assignment_titles.mjs calendar.mjs attendance_helpers.mjs attendance_capture.mjs attendance_watch.mjs login_monitor.mjs lean_spool.mjs lean_mapping.mjs gateway/auth.mjs gateway/cookie_jar.mjs gateway/transport.mjs gateway/contracts.mjs gateway/cli.mjs gateway/catalog.mjs gateway/content.mjs gateway/assignment.mjs gateway/files.mjs gateway/changes.mjs gateway/sync_bridge.mjs Dockerfile compose.yaml; do cp /opt/assisthub/attendance/current/moodle/\$f \$f; done;
      docker compose build && docker compose up -d && echo backup=\$B"
}
extractor() {
  $S "set -e; cp /opt/assisthub/attendance/current/deploy/systemd/assisthub-attendance-extract.{service,timer} /etc/systemd/system/; systemctl daemon-reload; systemctl enable --now assisthub-attendance-extract.timer"
}
api() {
  $S "set -e; cp /opt/assisthub/attendance/current/deploy/systemd/assisthub-api.service.d-zz-attendance.conf /etc/systemd/system/assisthub-api.service.d/zz-attendance.conf; systemctl daemon-reload; systemctl restart assisthub-api; sleep 3; systemctl is-active assisthub-api; curl -fsS http://127.0.0.1:8787/health"
}
case "${1:-}" in
  release) release ;; migrate) migrate ;; db-test) db_test ;; moodle) moodle ;; extractor) extractor ;; api) api ;;
  all) release; migrate; db_test; moodle; extractor; api ;;
  *) echo "usage: $0 {release|migrate|db-test|moodle|extractor|api|all}" >&2; exit 2 ;;
esac

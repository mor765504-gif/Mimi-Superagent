# Mail provider -> OpenRouter (2026-10-01 user decision): mail-watch and share-intake read a new
# /etc/runcaihub/secrets/mail-llm.env (OpenRouter, deepseek/deepseek-v4-flash, Hermes upstream pin)
# instead of attendance-deepseek.env, which attendance-extract and assisthub-api keep using.
# Core is not stopped (no schema or tool change); only the two mail consumers restart.
# Order: preflight -> backups -> unpack -> env -> live probe -> switch -> units -> restart -> verify.
# Any failure after the switch rolls back the release, units and env.
set -eEuo pipefail
cd /
sec() { printf '\n===== %s =====\n' "$*"; }
TS=$(date -u +%Y%m%dT%H%MZ)
LEAN=/opt/assisthub-lean
NEW="$LEAN/releases/$SRC_REV-mail-openrouter"
OLD=$(readlink -f "$LEAN/current")
BK=/root/runcaihub-backups/mail-openrouter-$TS
UNITS=/etc/systemd/system
ENV=/etc/runcaihub/secrets/mail-llm.env
SI_ENV=/etc/assisthub-core/share-intake.env
OR_SRC=/home/hermes/.hermes/.env
MODEL=deepseek/deepseek-v4-flash

sec preflight
echo "old release: $OLD"; echo "new release: $NEW"
[ ! -e "$NEW" ] || { echo "ABORT: $NEW already exists"; exit 1; }
grep -q '^OPENROUTER_API_KEY=.' "$OR_SRC" || { echo "ABORT: no OPENROUTER_API_KEY in $OR_SRC"; exit 1; }
grep -q '^SHARE_INTAKE_MODEL=' "$SI_ENV" || { echo "ABORT: no SHARE_INTAKE_MODEL in $SI_ENV"; exit 1; }

sec backups
install -d -m 0700 "$BK"
cp -a "$UNITS/assisthub-mail-watch.service" "$UNITS/assisthub-share-intake.service" "$SI_ENV" "$BK/"
[ -f "$ENV" ] && cp -a "$ENV" "$BK/"
echo "$OLD" > "$BK/previous-release"

sec unpack release
mkdir "$NEW.tmp" && tar -xzf "$SRC_TGZ" --no-same-owner -C "$NEW.tmp" adapters core deploy ops sre && mv "$NEW.tmp" "$NEW"
chmod -R go-w "$NEW"

sec env
umask 077
{ printf 'DEEPSEEK_API_KEY=%s\n' "$(grep '^OPENROUTER_API_KEY=' "$OR_SRC" | head -1 | cut -d= -f2-)"
  printf 'DEEPSEEK_BASE_URL=https://openrouter.ai/api/v1\nDEEPSEEK_MODEL=%s\n' "$MODEL"; } > "$ENV.new"
chown root:root "$ENV.new"; chmod 0600 "$ENV.new"; mv "$ENV.new" "$ENV"
echo "wrote $ENV (key not shown)"

sec live probe with the new release
set -a; . "$ENV"; set +a
PYTHONPATH="$NEW/core:$NEW" /usr/bin/python3 - <<'PY'
from adapters.google_sources.llm import DeepSeek
content, usage = DeepSeek().json_chat('Reply with a JSON object {"ok": true}.', "ping", "deploy-probe")
print("probe content", content, "provider", usage["provider"], "model", usage.get("response_model"),
      "cost", usage["cost_usd"], usage["cost_status"])
assert content.get("ok") is True and usage["provider"] == "openrouter" and usage["cost_usd"] is not None
PY

rollback() {
  trap - ERR
  set +e
  sec "ROLLBACK: $1"
  ln -sfn "$OLD" "$LEAN/current.new" && mv -T "$LEAN/current.new" "$LEAN/current"
  cp -a "$BK/assisthub-mail-watch.service" "$BK/assisthub-share-intake.service" "$UNITS/"
  cp -a "$BK/share-intake.env" "$SI_ENV"
  systemctl daemon-reload
  systemctl restart assisthub-mail-watch assisthub-share-intake
  sleep 3
  echo "after rollback: current $(readlink -f "$LEAN/current") mail $(systemctl is-active assisthub-mail-watch) intake $(systemctl is-active assisthub-share-intake)"
  exit 1
}
trap 'rollback "command failed at line $LINENO"' ERR

sec switch release and units
ln -sfn "$NEW" "$LEAN/current.new" && mv -T "$LEAN/current.new" "$LEAN/current"
install -m 0644 "$NEW/deploy/systemd/assisthub-mail-watch.service" "$NEW/deploy/systemd/assisthub-share-intake.service" "$UNITS/"
sed -i "s#^SHARE_INTAKE_MODEL=.*#SHARE_INTAKE_MODEL=$MODEL#" "$SI_ENV"
systemctl daemon-reload

sec restart mail consumers
RESTARTED_AT=$(date -Is)
systemctl restart assisthub-mail-watch assisthub-share-intake
sleep 10
systemctl is-active assisthub-mail-watch assisthub-share-intake
systemctl show -p EnvironmentFiles assisthub-mail-watch assisthub-share-intake | grep -o 'mail-llm.env' | wc -l | grep -qx 2
journalctl -u assisthub-mail-watch -u assisthub-share-intake --since "$RESTARTED_AT" --no-pager | tail -12
trap - ERR

sec done
echo "current $(readlink -f "$LEAN/current"); backups $BK"
systemctl --failed --no-pager | head -10

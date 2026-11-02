# Rollback for agy-switch-public-research.sh: restores luna.env and the p34-code pointer from the
# newest backup and restarts the Hermes gateway. Keeps the agy gateway, releases and group membership.
set -eu
LEAN=/opt/assisthub-lean; GW=hermes-gateway-7944f2ae
BK=$(ls -d /root/runcaihub-backups/agy-public-research-* | sort | tail -1)
echo "restoring from $BK"
cp -p "$BK/luna.env" /etc/assisthub-mcp/luna.env
ln -sfn "$(cat "$BK/p34-code.target")" "$LEAN/p34-code.new" && mv -T "$LEAN/p34-code.new" "$LEAN/p34-code"
systemctl restart "$GW"; sleep 5; systemctl is-active "$GW"
grep -E '^LUNA_(PROVIDER|MODEL)=' /etc/assisthub-mcp/luna.env; readlink -f "$LEAN/p34-code"

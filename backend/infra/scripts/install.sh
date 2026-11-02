#!/bin/bash
# Install versioned repository scripts only; never run generators or restart services.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DESTDIR=""
if [ "$#" -gt 0 ]; then
  [ "$#" -eq 2 ] && [ "$1" = "--destdir" ] && [[ "$2" = /* ]] && [ "$2" != / ] || {
    echo "usage: install.sh [--destdir /absolute/staging-directory]" >&2; exit 2;
  }
  # Resolve //, .. and symlinks before any install/mkdir/redirection.
  DESTDIR="$(python3 - "$2" <<'PY_PATH'
from pathlib import Path
import sys
try:
    destination = Path(sys.argv[1]).resolve()
    if destination == Path('/'):
        raise ValueError('root destination')
except (OSError, RuntimeError, ValueError):
    print('ERROR: --destdir must resolve to a non-root staging directory', file=sys.stderr)
    sys.exit(2)
print(destination)
PY_PATH
)" || exit 2
else
  [ "$(id -u)" -eq 0 ] || { echo "需要 root" >&2; exit 1; }
fi
# Fail before any write if the real crypto backend cannot derive X25519.
python3 "$SRC/scripts/infra_validation.py" --check-dependencies
LIB=/usr/local/lib/runcaihub
BIN=/usr/local/bin
install -d -m 755 "$DESTDIR$LIB" "$DESTDIR$BIN"
for file in infra_io.py identity_model.py infra_validation.py routing_policy.py genkeys.py genkeys.sh buildconfig.py subs.py verify-conf.py verify-reality.py; do
  install -m 755 "$SRC/scripts/$file" "$DESTDIR$LIB/$file"
done
# Keep the exact pinned snapshot, provenance and upstream license together.
install -d -m 755 "$DESTDIR$LIB/data/rules"
for file in gfw.list gfw.metadata.json LICENCE-ACL4SSR; do
  install -m 644 "$SRC/data/$file" "$DESTDIR$LIB/data/rules/$file"
done
install -m 755 "$SRC/scripts/status.sh" "$DESTDIR$BIN/runcaihub-status"
install -m 755 "$SRC/scripts/traffic.py" "$DESTDIR$BIN/runcaihub-traffic"
install -m 755 "$SRC/scripts/netlog.py" "$DESTDIR$BIN/runcaihub-netlog"
for name in genkeys buildconfig subs verify-conf verify-reality; do
  wrapper="$DESTDIR$BIN/runcaihub-$name"
  printf '#!/bin/sh\nexec python3 "%s/%s.py" "$@"\n' "$LIB" "$name" > "$wrapper"
  chmod 755 "$wrapper"
done
for unit in runcaihub-traffic.service; do
  if [ -f "$DESTDIR/etc/systemd/system/$unit" ]; then
    install -m 644 "$SRC/templates/$unit" "$DESTDIR/etc/systemd/system/$unit"
  fi
done
# The netlog units are installed but only run once the timer is enabled by hand.
install -d -m 755 "$DESTDIR/etc/systemd/system"
# runcaihub-hy2-hop is installed here and enabled by hand (systemctl enable --now).
install -d -m 755 "$DESTDIR/etc/runcaihub"
install -m 644 "$SRC/templates/runcaihub-hy2-hop.nft" "$DESTDIR/etc/runcaihub/hy2-hop.nft"
for unit in runcaihub-netlog.service runcaihub-netlog.timer runcaihub-hy2-hop.service; do
  install -m 644 "$SRC/templates/$unit" "$DESTDIR/etc/systemd/system/$unit"
done
if [ -z "$DESTDIR" ]; then
  systemctl daemon-reload
fi
echo "Installed repository scripts: /usr/local/bin/runcaihub-* -> $LIB"
echo "No generators, network probes or service restarts were executed."
echo "Use runcaihub-buildconfig only to refresh credentials in a reviewed existing config."
echo "Use runcaihub-subs to validate all formats and atomically exchange the subscription directory."
echo "Stop using legacy /root script copies; no legacy files were removed."

# Run new-code Core tests on the server's python and print failure details. Touches nothing in production.
set -uo pipefail
REL=/var/tmp/gha/rel-$SRC_REV
trap 'rm -rf "$REL"' EXIT
mkdir -p "$REL" && tar -xzf "$SRC_TGZ" -C "$REL"
cd "$REL/core" && PYTHONPATH="$REL/core:$REL" PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s tests -t . > /var/tmp/gha/core-tests.log 2>&1
tail -3 /var/tmp/gha/core-tests.log
awk '/^FAIL: /{p=1} p&&/^(ERROR: |-{20,}$)/&&!/^FAIL: /{if(seen++)p=0} p' /var/tmp/gha/core-tests.log | head -60
rm -f /var/tmp/gha/core-tests.log

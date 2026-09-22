#!/bin/bash
# Bootstrap only: never rotate or overwrite an existing credential file.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$SRC/genkeys.py" "$@"

#!/bin/sh
# Standalone host-approved entrypoint. No existing workflow invokes this script.
set -eu
if [ "$#" -ne 2 ]; then
    echo 'usage: controlled-run.sh PRIVATE_ABSOLUTE_STATE_ROOT APPROVED_DESCRIPTOR_BASENAME' >&2
    exit 2
fi
repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
export PYTHONPATH="$repo_root"
export PYTHONDONTWRITEBYTECODE=1
exec "${PARALLEL_CONTROL_PYTHON:-python3}" -m engineering.parallel_control.cli \
    --state-root "$1" controlled-run --descriptor "$2"

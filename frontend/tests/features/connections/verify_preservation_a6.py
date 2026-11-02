#!/usr/bin/env python3
"""Read-only comparison with the pre-attempt scoped input manifest."""
import hashlib
import json
from pathlib import Path

folder = Path(__file__).resolve().parent
root = folder.parents[2]
original = json.loads((folder / 'a6-baseline/input-sha256.json').read_text())
changed = [name for name, digest in original.items()
           if not (root / name).is_file()
           or hashlib.sha256((root / name).read_bytes()).hexdigest() != digest]
expected = ['.local/backend/deploy/hermes/ui26_connections_bridge.py']
if changed != expected:
    raise SystemExit('FAIL: unexpected pre-existing file changes: ' + repr(changed))
for name in ('stage_cross_uid_linux_a4.sh', 'verify_cross_uid_linux_a4.py'):
    if (folder / name).read_bytes() != (folder / 'a6-baseline' / name).read_bytes():
        raise SystemExit('FAIL: original a5 harness changed: ' + name)
print('PASS: sole pre-existing delta is the allocated backend bridge')
print(f'PASS: {len(original)-1} other scoped pre-existing files preserved, including all prior reports/logs and a5 harness')

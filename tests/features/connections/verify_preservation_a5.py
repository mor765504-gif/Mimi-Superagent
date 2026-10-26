#!/usr/bin/env python3
"""Read-only hash comparison against this repair's scoped input manifest."""
import hashlib
import json
from pathlib import Path


folder = Path(__file__).resolve().parent
root = folder.parents[2]
original = json.loads((folder / 'a5-baseline/input-sha256.json').read_text())
changed = [name for name, digest in original.items()
           if not (root / name).is_file()
           or hashlib.sha256((root / name).read_bytes()).hexdigest() != digest]
expected = ['tests/features/connections/' + name for name in
            ('stage_cross_uid_linux_a4.sh', 'verify_cross_uid_linux_a4.py')]
if sorted(changed) != sorted(expected):
    raise SystemExit('FAIL: unexpected pre-existing file changes: ' + repr(changed))
product = [name for name in original if not name.startswith('tests/features/connections/')]
print('PASS: only the two intended pre-existing harness scripts changed')
print(f'PASS: {len(product)} scoped product files unchanged')
print(f'PASS: all {len(original)-2} other pre-existing scoped files preserved')

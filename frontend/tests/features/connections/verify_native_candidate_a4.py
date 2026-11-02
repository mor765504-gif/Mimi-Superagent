#!/usr/bin/env python3
"""C0 runs locally on each isolated candidate; no SSH/Git/install/provider access.

python verify_native_candidate_a4.py --output /ABS/NEW_RECEIPT_DIR \
    --lab-head VERIFIED_LAB_HEAD --backend-head VERIFIED_BACKEND_HEAD
Python >=3.11 with aiohttp/httpx is required only by the native test harness.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--lab-head', required=True)
    parser.add_argument('--backend-head', required=True)
    parser.add_argument('--stop-file', type=Path,
                        default=Path.home() / '.control-plane/failover/STOP_REQUESTED')
    args = parser.parse_args()
    if args.stop_file.exists():
        raise SystemExit('STOP_REQUESTED: no test launched')
    if sys.version_info < (3, 11):
        raise SystemExit('native harness requires Python >=3.11')
    root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from native_runtime import load_cache_dependencies
    load_cache_dependencies()
    import aiohttp
    import httpx
    args.output.mkdir(parents=True, exist_ok=False)
    paths = ['.local/backend/adapters/ui26_connections.py',
             '.local/backend/deploy/mimi_cli/ui26_connections.py',
             '.local/backend/deploy/hermes/ui26_connections_bridge.py',
             'tests/features/connections/test_connections.py',
             'tests/features/connections/test_native_bridge.py',
             'tests/features/connections/test_access_a4.py',
             'tests/features/connections/test_bili_a4.py',
             'tests/features/connections/verify_cross_uid_linux_a4.py',
             'tests/features/connections/stage_cross_uid_linux_a4.sh',
             'tests/features/connections/verify_native_candidate_a4.py',
             '../U08/tests/features/preferences/U08-a3-producer-contract.md',
             '../U08/.local/backend/deploy/mimi-bili/bili_api.py',
             '../U08/.local/backend/deploy/mimi-bili/ui26_preferences.py',
             'tests/features/connections/native_runtime.py',
             'tests/features/connections/native_c07501ec/manifest.json']
    inputs = {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in paths}
    cmd = [sys.executable, '-m', 'unittest', 'discover', '-s',
           'tests/features/connections', '-p', 'test_*.py', '-v']
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    # No actual Hermes installation/config is launched by this harness. Every
    # gateway child supplies its own private temporary config and loopback URL.
    with (args.output / 'python.log').open('w') as log:
        result = subprocess.run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                timeout=180, check=False)
    after = {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in paths}
    unchanged = inputs == after
    receipt = dict(status='PASS' if result.returncode == 0 and unchanged else 'FAIL',
        evidence_level='isolated local processes; pinned native lifecycle AST; loopback fake provider; actual U08 grant consumer',
        lab_head_supplied_by_C0=args.lab_head, backend_head_supplied_by_C0=args.backend_head,
        native_commit='c07501ec411b5364e5b12b7258c25a6a4c758545', command=cmd,
        cwd=str(root), exit=result.returncode, candidate_unchanged=unchanged,
        platform=platform.platform(), python=sys.version, aiohttp=aiohttp.__version__, httpx=httpx.__version__,
        input_sha256=inputs, stop_requested_after=args.stop_file.exists(),
        not_run=['actual distinct service UIDs and Linux SO_PEERCRED (separate C0 script)', 'full native gateway boot', 'real provider accounts/effects',
                 'I0 running shared mount', 'independent Luna acceptance'])
    (args.output / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(dict(status=receipt['status'], exit=result.returncode,
                          receipt=str(args.output / 'receipt.json'))))
    return 0 if receipt['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())

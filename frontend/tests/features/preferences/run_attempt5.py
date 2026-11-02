"""Bounded U07-denial closure; synthetic analysis only, no native rerun."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / '.local/backend'
I0 = ROOT.parent / 'I0'
OUT = Path(__file__).parent / 'evidence/U08-a5'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--stage', choices=('red', 'green'), required=True)
parser.add_argument('--receipt', help='new immutable receipt/log label, e.g. green-final')
args = parser.parse_args()
label = args.receipt or args.stage
if not label or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in label):
    raise SystemExit('Receipt label must contain lowercase letters, numbers or hyphens')
if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
    raise SystemExit('STOP_REQUESTED: no verification started')
OUT.mkdir(parents=True, exist_ok=True)
if (OUT / (label + '.json')).exists() or (OUT / (label + '.log')).exists():
    raise SystemExit('Existing evidence is immutable; choose a new receipt name in the runner')
env = {k: os.environ[k] for k in ('PATH', 'TMPDIR', 'LANG', 'LC_ALL') if k in os.environ}
env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(I0 / '.local/backend'))
tests = ['test_scoring_permissions.ScoringPermissionTests.test_actual_readonly_u07_completed_job_report_and_cache_both_policies']
if args.stage == 'green':
    tests = ['test_scoring_permissions',
        'test_consumers.ConsumersTests.test_unauthorized_and_source_failures_are_not_success',
        'test_producer_paths.ProducerTests.test_exact_u07_read_binding_adapter_scope_and_read_only_capability',
        'test_producer_paths.ProducerTests.test_permission_and_preference_rechecked_after_identity_read']
cwd = BACKEND / 'tests/ui26/preferences'
command = [sys.executable, '-m', 'unittest', '-v', *tests]
result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
(OUT / (label + '.log')).write_text(result.stdout + result.stderr)
paths = [BACKEND / 'deploy/mimi-bili/ui26_preferences.py', BACKEND / 'deploy/mimi-bili/ui26_scoring.py',
         BACKEND / 'deploy/mimi-bili/bili_job.py', BACKEND / 'deploy/mimi-bili/bili_api.py',
         BACKEND / 'deploy/hermes/ui26_rating.py', BACKEND / 'core/assisthub_core/preferences.py',
         BACKEND / 'core/assisthub_core/store.py', BACKEND / 'core/assisthub_core/ui26_schema_preferences.sql',
         I0 / '.local/backend/adapters/ui26_connections.py',
         I0 / '.local/backend/core/assisthub_core/ui26_schema_connections.sql',
         I0 / '.local/backend/tests/ui26/scoring_host/check.py',
         I0 / 'contracts/common/i0-attempt16-results.md',
         Path(__file__), *[cwd / (name + '.py') for name in ('test_scoring_permissions', 'test_consumers', 'test_producer_paths')]]
receipt = dict(stage=args.stage, label=label, command=command, cwd=str(cwd), env=env,
    exit=result.returncode, result='PASS' if result.returncode == 0 else 'FAIL',
    fixed_input_labels=dict(own_UI='95047f908cc439f26033eff02e380d1c0234ddf3',
        own_backend='9634885ea10e88a28e7ec41dc2fe0cf8408d25b3',
        I0_UI_readonly='572ca83444e34f283a7fd04857d81ac4fec7fab7',
        I0_backend_readonly='24b760a78f7d2d598f68f43a7be86d9573f0f6a6'),
    working_sha256={str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p):
                    hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
    boundary='actual current I0 U07 BilibiliSource/ConnectionService/grant, own Core PreferencesService/Store and job/scorer/consumer; synthetic analysis port and isolated Bili protocol opener; no native/model/provider/live Bili calls',
    preserved='U08-a4 native implementation/empty-tools/session proof remains on its original baseline; not rerun',
    remaining=['C0 independent Luna High', 'I0 integration', 'C0 actual-Mimi entry and live gates'])
(OUT / (label + '.json')).write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(dict(stage=args.stage, exit=result.returncode, log=str(OUT / (label + '.log')))))
if result.returncode: print(result.stdout + result.stderr)
raise SystemExit(result.returncode)

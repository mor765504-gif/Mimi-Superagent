"""Focused action-OFF analysis regression; private native/loopback fixtures only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / '.local/backend'
NATIVE = ROOT.parent / 'I0/.local/i0-attempt6/native-original'
OUT = Path(__file__).parent / 'evidence/U08-a6'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--receipt', required=True)
parser.add_argument('--green', action='store_true')
args = parser.parse_args()
if not args.receipt or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in args.receipt):
    raise SystemExit('Receipt must contain lowercase letters, numbers or hyphens')
if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
    raise SystemExit('STOP_REQUESTED: no verification started')
OUT.mkdir(parents=True, exist_ok=True)
if any((OUT / (args.receipt + ext)).exists() for ext in ('.json', '.log')):
    raise SystemExit('Evidence already exists; use a new receipt')
tests = ['test_scoring.ScoringTests.' + name for name in (
    'test_actions_off_native_analysis_cached_and_no_bili',
    'test_actions_off_after_reservation_still_analyzes',
    'test_actions_off_during_native_analysis_blocks_both',
    'test_legacy_pre_call_veto_unknown_is_never_reset_or_rekeyed',
    'test_preference_version_grant_and_invalid_sources')]
if args.green:
    tests += ['test_scoring.RatingParserTests',
              'test_scoring.ScoringTests.test_reserved_pending_and_cached_provenance_never_call_native_or_effects',
              'test_scoring_permissions.ScoringPermissionTests.test_actual_readonly_u07_completed_job_report_and_cache_both_policies']
records, logs = [], []
with tempfile.TemporaryDirectory(prefix='u08-a6-profile-') as profile:
    Path(profile, 'config.yaml').write_text(json.dumps({
        'model': {'default': 'synthetic-loopback', 'provider': 'openai-compat'},
        'agent': {'max_turns': 1}, 'compression': {'enabled': False},
        'memory': {'memory_enabled': False}, 'display': {'reasoning': False}}))
    env = {k: os.environ[k] for k in ('PATH', 'TMPDIR', 'LANG', 'LC_ALL') if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE='1', HOME=profile, HERMES_HOME=profile,
               HERMES_STATE_DIR=profile, PYTHONPATH=str(NATIVE),
               HERMES_TELEMETRY_ENABLED='false', NO_PROXY='127.0.0.1,localhost')
    commands = [(BACKEND / 'tests/ui26/preferences', tests)]
    if args.green:
        commands.append((BACKEND / 'core/tests', [
            'test_ui26_preferences.PreferencesTests.test_numeric_source_rating_and_two_distinct_actions',
            'test_ui26_preferences.PreferencesTests.test_proactive_quota_concurrent_restarts_toggles_and_next_day']))
    for cwd, names in commands:
        if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
            raise SystemExit('STOP_REQUESTED: no next check started')
        command = [sys.executable, '-m', 'unittest', '-v', *names]
        run_env = {**env, 'PYTHONPATH': str(BACKEND / 'core') + os.pathsep + str(NATIVE)}
        result = subprocess.run(command, cwd=cwd, env=run_env, capture_output=True, text=True, timeout=90)
        records.append(dict(command=command, cwd=str(cwd), exit=result.returncode))
        logs.append(result.stdout + result.stderr)
paths = [BACKEND / p for p in (
    'deploy/mimi-bili/ui26_scoring.py', 'core/assisthub_core/preferences.py',
    'tests/ui26/preferences/test_scoring.py', 'deploy/hermes/ui26_rating.py',
    'deploy/mimi-bili/ui26_preferences.py', 'tests/ui26/preferences/test_scoring_permissions.py',
    'core/tests/test_ui26_preferences.py')]
paths.append(Path(__file__))
code = next((r['exit'] for r in records if r['exit']), 0)
(OUT / (args.receipt + '.log')).write_text('\n'.join(logs))
receipt = dict(result='PASS' if code == 0 else 'FAIL', exit=code, runs=records,
    fixed_own_inputs=dict(UI='b79faa72f251bc91ca5eaca4d9c81130c73d0fcb',
                          backend='64a3c0bc03f863d3eb6325a8673642ac74df304e'),
    native_source=str(NATIVE),
    boundary='actual pinned native AIAgent + loopback synthetic model HTTP; actual owned Core/consumer/BiliAPI with fake protocol opener; read-only actual current I0 U07 for denial test; private synthetic profile; no real model/provider/Bili actions',
    working_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
    unchanged_baselines='a4/a5 receipts and red states retained; these focused checks do not relabel or fully rerun them',
    remaining=['independent Luna review', 'I0 integration and matching invocation gate',
               'C0 actual-Mimi probe', 'later account/threshold configuration and authorized live gates'])
(OUT / (args.receipt + '.json')).write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(dict(receipt=args.receipt, exit=code, runs=records)))
if code:
    print('\n'.join(logs))
raise SystemExit(code)

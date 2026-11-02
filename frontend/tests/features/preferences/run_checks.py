"""Bounded repeatable local verification; no Git, network services or deployment."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'tests/features/preferences/evidence'
CHECKS = [
    ('core', ['python3', '-m', 'unittest', 'discover', '-s', '.local/backend/core/tests', '-p', 'test_ui26_preferences.py', '-v'], 'isolated_real_core'),
    ('consumers', ['python3', '-m', 'unittest', 'discover', '-s', '.local/backend/tests/ui26/preferences', '-p', 'test_*.py', '-v'], 'real_adapters_external_http_fixture'),
    ('http', ['python3', '-m', 'unittest', 'discover', '-s', 'tests/features/preferences', '-p', 'test_*.py', '-v'], 'isolated_real_host_core_http'),
    ('frontend', ['node', '--test', 'tests/features/preferences/test_frontend.mjs'], 'feature_actions_with_dom_http_fixtures'),
]

OUT.mkdir(parents=True, exist_ok=True)
results = []
for name, command, stage in CHECKS:
    environment = dict(os.environ)
    environment['PYTHONPATH'] = str(ROOT / '.local/backend/core')
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True)
    log = OUT / (name + '.log')
    log.write_text(result.stdout + result.stderr)
    receipt = {'status': 'PASS' if result.returncode == 0 else 'FAIL', 'stage': stage,
               'command': command, 'exit_status': result.returncode,
               'expected': 'All scoped assertions pass',
               'actual': (result.stdout + result.stderr).strip(),
               'evidence': [str(log.relative_to(ROOT))], 'suspected_class': None if result.returncode == 0 else 'TEST_HARNESS',
               'reproducibility': 'command recorded', 'downstream_impact': ['U08 local verification']}
    results.append(receipt)
    print(name, receipt['status'], 'exit=' + str(result.returncode), str(log.relative_to(ROOT)))
(OUT / 'checks.json').write_text(json.dumps(results, indent=2, ensure_ascii=False))
raise SystemExit(0 if all(item['status'] == 'PASS' for item in results) else 1)

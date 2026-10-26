"""C0 local-only replay: explicit existing runtime, immutable new evidence dir."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'tests/features/asr/attempt5'))
from bootstrap import stop_check, drift, MANIFEST


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--output', required=True, type=Path)
    options = parser.parse_args()
    stop_check()
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    sources = [*sorted((ROOT/'tests/features/asr/attempt5').glob('*.py')),
               *sorted((ROOT/'tests/features/asr/attempt5').glob('*.mjs')), Path(__file__).resolve()]
    hashes = lambda: {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    before = hashes()
    env = {key:os.environ[key] for key in ('PATH','LANG','LC_ALL','TZ','TMPDIR',
        'UI26_I0_ROOT','UI26_U09_ROOT','UI26_NATIVE_ROOT') if key in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', UI26_U10_A5_EVIDENCE=str(output))
    checks = [('local-focused', [options.python, 'tests/features/asr/attempt5/test_live_candidate.py'], 0),
              ('browser-syntax', ['node', '--check', 'tests/features/asr/attempt5/browser_adapter.mjs'], 0),
              ('no-implicit-provider', [options.python, 'tests/features/asr/attempt5/run_canary.py'], 2)]
    results = []
    for name, argv, expected in checks:
        stop_check()
        started = datetime.now(timezone.utc).isoformat()
        with (output/(name+'.log')).open('w') as stream:
            child = subprocess.run(argv, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
        results.append(dict(name=name, command=argv, cwd=str(ROOT), expected_exit=expected,
            exit=child.returncode, status='PASS' if child.returncode==expected else 'FAIL',
            started_at=started, finished_at=datetime.now(timezone.utc).isoformat(),
            log=name+'.log', sha256=hashlib.sha256((output/(name+'.log')).read_bytes()).hexdigest()))
        print(name+': '+results[-1]['status']+'; exit '+str(child.returncode))
    after = hashes()
    report = dict(fixed_inputs=MANIFEST['supplied'], platform=platform.platform(),
        python=options.python, evidence_level='local fake transport/key and synthetic account/audio; real client/native/Core/U09/U10',
        source_before=before, source_after=after, source_unchanged=before==after,
        producer_drift=drift(), checks=results,
        real_provider='NOT_RUN: C0 exactly-one canary after independent review',
        independent_luna='NOT_RUN: C0 owns subsequent gpt-6-luna high dispatch')
    (output/'commands.json').write_text(json.dumps(report, indent=2)+'\n')
    stop_check()
    return 0 if before==after and all(item['status']=='PASS' for item in results) else 1


if __name__=='__main__': sys.exit(main())

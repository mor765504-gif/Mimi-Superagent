"""Run the required unittest suites; fail on any failure/error, a suite collecting 0 tests,
or a skip that is not an allow-listed OPTIONAL test. Stdlib only.

    python .github/scripts/run_required_tests.py            # all required suites
    python .github/scripts/run_required_tests.py core/tests # selected suites

Each suite runs in its own interpreter (as `python -m unittest discover -s <suite>` would),
with backend paths on PYTHONPATH and the canonical frontend pair for Core suites.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = ['core/tests', 'adapters/tests', 'adapters/intelligence/tests', 'adapters/agy_gateway/tests', 'adapters/public_research/tests',
            'adapters/p34_host/tests', 'adapters/google_sources/tests', 'adapters/ebook_acquire/tests',
            'adapters/resources/tests', 'adapters/subscriptions/tests', 'adapters/web_search/tests',
            'adapters/flight_compare/tests', 'adapters/secretary_school/tests', 'sre/tests',
            'engineering/parallel_control/tests']
# Reviewed LINK12 leaves live outside adapters/tests. Select their affected
# modules explicitly rather than silently expanding to unrelated leaf suites.
REQUIRED += ['adapters/link_intake/tests/' + name + '.py' for name in (
    'test_provider_claude_artifact', 'test_provider_gemini_canvas',
    'test_x_acquisition', 'test_x_content', 'test_auxiliary_capture',
    'test_av_review_regressions', 'test_av_auxiliary')]
REQUIRED += ['deploy/gha/tests/test_wecom_finalize.py',
             'adapters/lark_status/tests/test_wecom_brief_render.py',
             'deploy/mimi_cli/tests/test_public_extract.py',
             'deploy/mimi_cli/tests/test_wecom_brief_payload.py']

# OPTIONAL (live / private / real Hermes install): may skip in CI, but only with this reason.
# (test id prefix, reason substring)
_HERMES = 'HERMES_SOURCE_ROOT not provided'
OPTIONAL = [
    ('adapters.secretary_school.tests.test_runtime.NativeSessionTests.', _HERMES),
    ('adapters.secretary_school.tests.test_runtime.LayoutTests.test_native_register_owner_chat_and_current_message_upload', _HERMES),
    ('adapters.secretary_school.tests.test_runtime.AdmissionOrderingTests.test_release_command_is_deferred_until_authenticated_llm_hook', _HERMES),
    ('adapters.secretary_school.tests.test_runtime.AdmissionOrderingTests.test_duplicate_dispatch_and_lost_response_never_retry', _HERMES),
    ('adapters.secretary_school.tests.test_profile.ProfileTests.test_native_slash_policy_from_final_sample', _HERMES),
    ('adapters.secretary_school.tests.test_native_discovery.NativeDiscoveryTests.', 'P56_NATIVE_PYTHON/HERMES_SOURCE_ROOT not provided'),
    ('adapters.secretary_school.tests.test_runtime.RuntimeTests.test_official_four_page_pdf_cache_text_only_acceptance', 'private official material'),
    ('test_actual_socket.ActualHostSocketTests.test_configured_factory_and_actual_hermes_session_to_core', _HERMES),
    ('test_gateway_session_snapshot.GatewaySessionSnapshotTests.', _HERMES),
    ('adapters.flight_compare.tests.test_native_local.NativeLocal.', 'requires installed Hermes interpreter'),
    ('adapters.flight_compare.tests.test_hermes_boundary.HermesBoundary.', 'installed Hermes PYTHONPATH'),
]


def required_environment(suite=None):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / 'core')]),
               PYTHONDONTWRITEBYTECODE='1', LINK12_NATIVE_CORE='1')
    # Core owns the UI-dependent tests. Independent suites, including their
    # temporary runner fixtures, must work without a frontend checkout or link.
    if suite is not None and not (ROOT / suite).resolve().is_relative_to(ROOT / 'core'):
        return env
    frontend = ROOT / 'frontend'
    for name in ('server/shared/profiles_host.py', 'server/app.py',
                 'web/shared/genui/validate.mjs'):
        if not (frontend / name).is_file():
            raise FileNotFoundError(f'Canonical frontend is incomplete: {frontend / name}')
    if (frontend / '.local/backend').resolve() != ROOT.resolve():
        raise ValueError('Canonical frontend .local/backend must resolve to this source tree')
    # These inputs are read at import time and inherited by Core subprocesses.
    # Replace ambient legacy UI roots as a group so one run cannot mix pairs.
    env['PYTHONPATH'] = os.pathsep.join([str(ROOT), str(ROOT / 'core'), str(frontend)])
    for name in ('CI_UI26_ROOT', 'UI26_LAB_ROOT', 'UI26_U13_ROOT', 'UI26_I0_ROOT'):
        env[name] = str(frontend)
    return env


def discover_suite(suite):
    # skipUnless is evaluated at import time, including direct --child calls.
    os.environ['LINK12_NATIVE_CORE']='1'
    path = ROOT / suite
    pattern = path.name if path.is_file() else 'test*.py'
    if path.is_file(): path = path.parent
    top = str(ROOT) if (path / '__init__.py').exists() else None
    return unittest.TestLoader().discover(str(path), pattern=pattern, top_level_dir=top)


def _run_one(suite, out):
    """Child mode: discover and run one suite, write counts and skips as JSON."""
    env = required_environment(suite)
    os.environ.update(env)
    sys.path[:0] = env['PYTHONPATH'].split(os.pathsep)
    # Core's authority closure requires the exact native MCP handler. Keep the
    # fixture scoped to Core so unrelated optional native suites retain their
    # existing environment and acceptance scope.
    if (ROOT / suite).resolve().is_relative_to(ROOT / 'core/tests') and os.environ.get('CI_CORE_HERMES_SOURCE_ROOT'):
        source = os.environ['CI_CORE_HERMES_SOURCE_ROOT']
        os.environ['HERMES_SOURCE_ROOT'] = source
        sys.path.insert(0, source)
    tests = discover_suite(suite)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(tests)
    Path(out).write_text(json.dumps({
        'collected': tests.countTestCases(), 'run': result.testsRun,
        'failed': len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses),
        'skipped': [[t.id(), str(reason)] for t, reason in result.skipped]}))


def _allowed(test_id, reason):
    return any(test_id.startswith(prefix) and text in reason for prefix, text in OPTIONAL)


def main(suites):
    rows, bad = [], []
    for suite in suites:
        env = required_environment(suite)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'result.json'
            proc = subprocess.run([sys.executable, __file__, '--child', suite, str(out)], cwd=ROOT, env=env)
            data = json.loads(out.read_text()) if out.exists() else None
        if data is None:
            rows.append((suite, '-', '-', '-', '-')); bad.append('%s: runner crashed (exit %s)' % (suite, proc.returncode)); continue
        skipped = data['skipped']
        passed = data['run'] - data['failed'] - len(skipped)
        rows.append((suite, data['collected'], passed, len(skipped), data['failed']))
        if data['collected'] == 0: bad.append('%s: collected 0 tests' % suite)
        if data['failed'] or proc.returncode: bad.append('%s: %d failed/errored' % (suite, data['failed']))
        for test_id, reason in skipped:
            if not _allowed(test_id, reason): bad.append('%s: unexpected skip %s (%s)' % (suite, test_id, reason))
            else: print('optional skip: %s (%s)' % (test_id, reason))
    print('\n%-34s %9s %7s %8s %7s' % ('suite', 'collected', 'passed', 'skipped', 'failed'))
    for row in rows: print('%-34s %9s %7s %8s %7s' % row)
    for line in bad: print('REQUIRED FAILURE: ' + line)
    return 1 if bad else 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['--child']:
        _run_one(sys.argv[2], sys.argv[3])
    else:
        sys.exit(main(sys.argv[1:] or REQUIRED))

"""CLI contract tests using disposable trees, never product acceptance evidence."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/superagent.py"


class ScaffoldCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mimi-scaffold-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "tools").mkdir()
        self.script = self.root / "tools/superagent.py"
        if SCRIPT.is_file():
            shutil.copy2(SCRIPT, self.script)
        (self.root / "frontend/tools").mkdir(parents=True)
        (self.root / "backend/core/assisthub_core").mkdir(parents=True)
        self.write("frontend/package.json", json.dumps({"scripts": {
            "build": "node -e \"require('fs').appendFileSync('steps.txt', 'build\\n')\"",
            "test": "node -e \"require('fs').appendFileSync('steps.txt', 'test\\n')\"",
        }}))
        self.write("frontend/tests/integration/d03_finance_backend_contract.py", """
import os
from pathlib import Path
assert Path(os.environ['D03_BACKEND_ROOT']).resolve() == Path.cwd().parent / 'backend'
with open('steps.txt', 'a') as out: out.write('finance\\n')
""")
        self.write("tools/check_mcp_lifecycle.py", """
import os, sys
from pathlib import Path
assert Path(os.environ['D03_BACKEND_ROOT']).resolve() == Path.cwd() / 'backend'
assert Path(sys.executable).absolute() == Path(os.environ['UI26_PYTHON']).absolute()
with open('frontend/steps.txt', 'a') as out: out.write('mcp\\n')
""")
        self.write("frontend/tools/run-ui26.py", """
import json, sys
from pathlib import Path
Path('launch.json').write_text(json.dumps(sys.argv[1:]))
""")
        self.write("frontend/tests/integration/ui26/isolated_host.py", "TEST_CONFIGURATION = True\n")
        self.write("sources.lock.json", json.dumps({"format_version": 1, "sources": {
            "backend": {"repo": "https://github.com/example/backend", "ref": "a" * 40, "tree": "b" * 40},
            "frontend": {"repo": "https://github.com/example/frontend", "ref": "c" * 40, "tree": "d" * 40},
        }}))
        # Only dependency probing is isolated. No copied application logic is used.
        self.write("probe_modules/httpx.py", "# dependency probe fixture\n")
        self.write("probe_modules/yaml.py", "# dependency probe fixture\n")
        self.env = {**os.environ, "PYTHONPATH": str(self.root / "probe_modules")}

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def call(self, *args, env=None):
        return subprocess.run([sys.executable, str(self.script), *args], cwd=self.root,
                              env=env or self.env, text=True, capture_output=True)

    def test_prepare_creates_relative_link_and_is_idempotent(self):
        first = self.call("prepare")
        self.assertEqual(first.returncode, 0, first.stderr)
        link = self.root / "frontend/.local/backend"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "../../backend")
        self.assertEqual(link.resolve(), self.root / "backend")
        again = self.call("prepare")
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_prepare_preserves_user_file_and_dangling_link(self):
        link = self.root / "frontend/.local/backend"
        link.parent.mkdir()
        link.write_text("user data")
        rejected = self.call("prepare")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("frontend/.local/backend", rejected.stderr)
        self.assertEqual(link.read_text(), "user data")
        link.unlink()
        link.symlink_to("../../missing")
        rejected = self.call("prepare")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(os.readlink(link), "../../missing")

    def test_prepare_does_not_write_through_local_directory_symlink(self):
        outside = self.root / "elsewhere"
        outside.mkdir()
        (self.root / "frontend/.local").symlink_to(outside, target_is_directory=True)
        rejected = self.call("prepare")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("frontend/.local", rejected.stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_check_runs_build_test_and_finance_in_order(self):
        if not shutil.which("npm") or not shutil.which("node"):
            self.skipTest("Node/npm unavailable; CLI dependency failure is covered separately")
        result = self.call("check", "--python", sys.executable)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / "frontend/steps.txt").read_text(), "build\ntest\nfinance\nmcp\n")

    def test_check_preserves_failed_step_and_does_not_run_finance(self):
        if not shutil.which("npm") or not shutil.which("node"):
            self.skipTest("Node/npm unavailable")
        package = json.loads((self.root / "frontend/package.json").read_text())
        package["scripts"]["test"] = "node -e \"process.exit(7)\""
        self.write("frontend/package.json", json.dumps(package))
        result = self.call("check", "--python", sys.executable)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("npm test", result.stderr)
        self.assertEqual((self.root / "frontend/steps.txt").read_text(), "build\n")

    def test_check_propagates_mandatory_mcp_failure(self):
        self.write("tools/check_mcp_lifecycle.py", "raise SystemExit(23)\n")
        result = self.call("check", "--python", sys.executable)
        self.assertEqual(result.returncode, 23, result.stdout + result.stderr)
        self.assertIn("check_mcp_lifecycle.py", result.stderr)
        self.assertNotIn("PASS 构建", result.stdout)
        self.assertEqual((self.root / "frontend/steps.txt").read_text(), "build\ntest\nfinance\n")

    def test_missing_dependency_is_reported_before_checks(self):
        self.write("probe_modules/httpx.py", "raise ImportError('dependency deliberately absent')\n")
        result = self.call("check", "--python", sys.executable)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("httpx", result.stderr)
        self.assertIn("requirements-convergence.txt", result.stderr)
        self.assertFalse((self.root / "frontend/steps.txt").exists())

    def test_fixture_launcher_receives_all_required_arguments_and_explicit_marker(self):
        state = self.root / "fresh-state"
        result = self.call("fixture", "--python", sys.executable, "--state-root", str(state))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = json.loads((self.root / "frontend/launch.json").read_text())
        self.assertIn("--test-config", args)
        self.assertEqual(args[args.index("--backend") + 1], str(self.root / "backend"))
        self.assertEqual(args[args.index("--state-root") + 1], str(state))
        self.assertEqual(args[args.index("--factory") + 1], str(self.root / "frontend/tests/integration/ui26/isolated_host.py"))
        self.assertIn("FIXTURE", result.stdout)

    def test_live_requires_factory_and_never_adds_fixture_flag(self):
        state = self.root / "new-live-state"
        absent = self.call("live", "--state-root", str(state))
        self.assertNotEqual(absent.returncode, 0)
        self.assertIn("--factory", absent.stderr)
        self.assertFalse((self.root / "frontend/launch.json").exists())
        factory = self.root / "trusted.py"
        factory.write_text("def build(core_host, root, state_root): pass\n")
        result = self.call("live", "--python", sys.executable, "--state-root", str(state), "--factory", str(factory))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = json.loads((self.root / "frontend/launch.json").read_text())
        self.assertNotIn("--test-config", args)
        self.assertEqual(args[args.index("--factory") + 1], str(factory))

    def test_sources_reports_locked_refs_without_claiming_product_acceptance(self):
        result = self.call("sources")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("a" * 40, result.stdout)
        self.assertIn("c" * 40, result.stdout)

    def test_release_sources_uses_explicit_marker_without_private_lock(self):
        (self.root / "sources.lock.json").unlink()
        marker = {"format_version": 1, "layout": "paired", "path_mapping": {
            "backend": "backend", "frontend": "frontend", "mac": "mac"}}
        self.write("release-layout.json", json.dumps(marker))
        result = self.call("sources")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Paired release distribution", result.stdout)
        marker["path_mapping"]["backend"] = "."
        self.write("release-layout.json", json.dumps(marker))
        self.assertNotEqual(self.call("sources").returncode, 0)
        self.assertFalse((self.root / "sources.lock.json").exists())


class MCPGateRunner(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("tested_mcp_runner", SCRIPT.with_name("check_mcp_lifecycle.py"))
        self.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runner)
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-gate-unit-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_stage_inventory_is_mandatory_and_uses_selected_runtime(self):
        fixtures = self.root / "frontend/tests/features/mcp_lifecycle"
        fixtures.mkdir(parents=True)
        (fixtures / "race.test.mjs").write_text("// fixture inventory only")
        stages = self.runner.stages(self.root, sys.executable, "selected-node")
        self.assertEqual([s[0] for s in stages], ["node", "projection", "support", "groups", "authority", "join", "conversation", "meetings"])
        self.assertIn("--test-timeout=10000", stages[0][1])
        self.assertEqual(stages[0][1][-1], str(fixtures / "race.test.mjs"))
        self.assertTrue(all(s[1][0] == sys.executable for s in stages[1:]))
        self.assertEqual(tuple(stages[4][1][5:]), self.runner.AUTHORITY_TESTS)
        self.assertEqual(len(self.runner.AUTHORITY_TESTS), 7)
        self.assertEqual(stages[-1][1], [sys.executable, "-B", str(self.root / "frontend/tests/features/meeting_authority/check_join.py")])
        self.assertEqual(stages[-1][2], 175)
        self.assertLessEqual(sum(s[2] for s in stages) + 20, 835)

    def test_failing_child_status_and_bounded_tail_are_not_a_pass(self):
        import contextlib, io
        console = io.StringIO()
        with contextlib.redirect_stdout(console):
            code = self.runner.run_stage("fail", [sys.executable, "-c", "print('line\\n'*100); raise SystemExit(9)"], 5,
                root=self.root, env=dict(os.environ), output=self.root)
        self.assertEqual(code, 9)
        self.assertIn("FAIL MCP fail", console.getvalue())
        self.assertNotIn("PASS MCP fail", console.getvalue())
        self.assertLessEqual(len(self.runner.tail(self.root / "fail.log")), 20)
        self.assertIn(str(self.root / "fail.log"), console.getvalue())

    def test_first_failure_and_tail_context_are_bounded_and_redacted(self):
        import contextlib, io
        console = io.StringIO()
        script = "print('at join-browser.mjs:9:146'); print('Error: missing target SECRET_TOKEN'); print('at join-browser.mjs:25:85'); print('BrokenPipeError: REDACTED_PIPE_DETAIL'); print('CalledProcessError: REDACTED_PIPE_DETAIL'); raise SystemExit(7)"
        with contextlib.redirect_stdout(console):
            code = self.runner.run_stage('meetings', [sys.executable, '-c', script], 5,
                root=self.root, env=dict(os.environ), output=self.root)
        output = console.getvalue()
        self.assertEqual(code, 7)
        self.assertIn('first meaningful: JavaScript: missing target', output)
        self.assertIn('test location: join-browser.mjs:25:85', output)
        self.assertIn('BrokenPipeError during cleanup or transport', output)
        self.assertNotIn('SECRET_TOKEN', output)
        self.assertNotIn('REDACTED_PIPE_DETAIL', output)

    def test_independent_failures_do_not_skip_later_stages(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        stages = [(name, ['fixture'], 1) for name in ('node', 'join', 'conversation', 'meetings')]
        seen = []
        def run(name, *args, **kwargs):
            seen.append(name)
            return {'node': 9, 'conversation': 7}.get(name, 0)
        with patch.dict(sys.modules, {'fixture_support': SimpleNamespace(chrome_binary=lambda: '/fixture/chrome')}), \
             patch.object(self.runner, 'stages', return_value=stages), \
             patch.object(self.runner, 'run_stage', side_effect=run):
            code = self.runner.check(self.root, self.root)
        checks = json.loads((self.root / 'checks.json').read_text())
        self.assertEqual(code, 9)
        self.assertEqual(seen, ['node', 'join', 'conversation', 'meetings', 'collect'])
        self.assertEqual(checks['status'], 'FAIL')
        self.assertEqual([(x['stage'],x['exit_code']) for x in checks['checks']],
                         [('node',9),('join',0),('conversation',7),('meetings',0),('collect',0)])
        self.assertEqual(json.loads((self.root / 'conversation-exit.json').read_text())['exit_code'], 7)

    def test_join_python_startup_failure_has_safe_stack_and_original_exit(self):
        import contextlib, io
        log = '\n'.join([
            'Traceback (most recent call last):',
            '  File "/SECRET_HOME/frontend/tests/features/mcp_lifecycle/join_fixture.py", line 60, in <module>',
            '    PRIVATE_SOURCE_AND_TOKEN',
            '  File "/SECRET_HOME/frontend/tests/features/mcp_lifecycle/fixture_support.py", line 58, in wait_devtools',
            '    PRIVATE_SOURCE_AND_TOKEN',
            'RuntimeError: Chrome DevTools startup timed out; inspect local chrome.log',
        ])
        console = io.StringIO()
        with contextlib.redirect_stdout(console):
            code = self.runner.run_stage('join', [sys.executable, '-c',
                'print(' + repr(log) + '); raise SystemExit(17)'], 5,
                root=self.root, env=dict(os.environ), output=self.root)
        output = console.getvalue()
        self.assertEqual(code, 17)
        self.assertIn('join Python traceback (fixture):', output)
        self.assertIn('CHROME_STARTUP_TIMEOUT', output)
        self.assertIn('"file":"frontend/tests/features/mcp_lifecycle/fixture_support.py","line":58', output)
        self.assertNotIn('SECRET_HOME', output)
        self.assertNotIn('PRIVATE_SOURCE_AND_TOKEN', output)
        self.assertNotIn('PASS MCP join', output)
        self.assertIn('PRIVATE_SOURCE_AND_TOKEN', (self.root / 'join.log').read_text())

    def test_join_core_traceback_survives_parent_connection_reset(self):
        import contextlib, io
        child = self.root / 'join'
        child.mkdir()
        (child / 'core.log').write_text('\n'.join([
            'Traceback (most recent call last):',
            '  File "/PRIVATE/backend/core/assisthub_core/server.py", line 614, in __init__',
            '    credential = SECRET_KEY',
            '  File "/PRIVATE/python3.12/socket.py", line 233, in __init__',
            'PermissionError: [Errno 1] PRIVATE_EXCEPTION_VALUE',
        ]))
        console = io.StringIO()
        script = "raise ConnectionResetError('PRIVATE_PARENT_VALUE')"
        with contextlib.redirect_stdout(console):
            code = self.runner.run_stage('join', [sys.executable, '-c', script], 5,
                root=self.root, env=dict(os.environ), output=self.root)
        output = console.getvalue()
        self.assertEqual(code, 1)
        self.assertIn('join Python traceback (core):', output)
        self.assertIn('"type":"PermissionError"', output)
        self.assertIn('"errno":1', output)
        self.assertIn('"type":"ConnectionResetError"', output)
        self.assertNotIn('PRIVATE', output)
        self.assertNotIn('SECRET_KEY', output)

    def test_join_python_traceback_is_bounded_and_does_not_export_unknown_names(self):
        path = self.root / 'trace.log'
        stack = '\n'.join([
            'Traceback (most recent call last):',
            *['  File "/SECRET/frontend/tests/features/mcp_lifecycle/join_fixture.py", line 10, in PRIVATE' for _ in range(20)],
            '  File "/SECRET/PRIVATE.py", line 123, in PRIVATE',
            '  File "/SECRET/frontend/tests/features/mcp_lifecycle/join_fixture.py", line 9999999, in PRIVATE',
            'TimeoutError: PRIVATE_ARGUMENT',
        ])
        path.write_text('SECRET=' + 'x' * 70000 + '\n' + (stack + '\n') * 6 +
                        'PRIVATE_EXCEPTION_NAME: SECRET\n')
        result = self.runner.python_tracebacks(path)
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(result['exceptions']), 4)
        self.assertTrue(all(len(error['frames']) <= 8 for error in result['exceptions']))
        encoded = json.dumps(result)
        self.assertLess(len(encoded), 6000)
        self.assertNotIn('SECRET', encoded)
        self.assertNotIn('PRIVATE', encoded)
        self.assertNotIn('9999999', encoded)

    def test_join_python_traceback_does_not_follow_private_log_symlinks(self):
        private = self.root / 'private.log'
        private.write_text('Traceback (most recent call last):\nRuntimeError: PRIVATE\n')
        link = self.root / 'linked.log'
        link.symlink_to(private)
        self.assertIsNone(self.runner.python_tracebacks(link))
        self.assertIsNone(self.runner.python_tracebacks(self.root / 'missing.log'))
        self.assertIsNone(self.runner.python_tracebacks(self.root))

    def test_join_python_traceback_keeps_primary_and_cleanup_exceptions(self):
        path = self.root / 'trace.log'
        path.write_text('Traceback (most recent call last):\n'
                        'TimeoutError: PRIMARY_SECRET\n'
                        'During handling of the above exception, another exception occurred:\n'
                        'Traceback (most recent call last):\n'
                        'BrokenPipeError: CLEANUP_SECRET\n')
        result = self.runner.python_tracebacks(path)
        self.assertEqual([error['type'] for error in result['exceptions']],
                         ['TimeoutError', 'BrokenPipeError'])
        self.assertNotIn('SECRET', json.dumps(result))

    def test_timeout_is_nonzero_and_terminates_owned_process(self):
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            code = self.runner.run_stage("timeout", [sys.executable, "-c", "import time; time.sleep(10)"], .05,
                root=self.root, env=dict(os.environ), output=self.root)
        self.assertEqual(code, 124)

    def test_meeting_summary_is_bounded_and_carries_real_stage_exit(self):
        source = self.root / "evidence"
        meeting = source / "meetings"
        meeting.mkdir(parents=True)
        (meeting / "summary.json").write_text(json.dumps({"status":"PASS", "tasks":1, "intents":1,
            "durable_minutes":1, "receipt_created":True, "idb_live":0, "watch_count":0,
            "source_unchanged_during_run":True, "private_token":"must-not-export"}))
        (source / "meetings-exit.json").write_text('{"exit_code":7}')
        (meeting / "core.log").write_text("must-not-export")
        destination = self.root / "artifacts"
        script = SCRIPT.parent.parent / "frontend/tests/features/mcp_lifecycle/collect_ci_artifacts.py"
        result = subprocess.run([sys.executable, "-B", str(script), str(source), str(destination)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads((destination / "synthetic-summary.json").read_text())["meetings"]
        self.assertEqual(summary["fixture_exit_code"], 7)
        self.assertEqual(summary["browser_assertion_status"], "PASS")
        self.assertEqual(summary["tasks"], 1)
        self.assertNotIn("must-not-export", (destination / "synthetic-summary.json").read_text())
        self.assertFalse((destination / "core.log").exists())
        (source / "meetings-exit.json").write_text('{"exit_code":0}')
        subprocess.run([sys.executable, "-B", str(script), str(source), str(destination)], check=True)
        self.assertEqual(json.loads((destination / "synthetic-summary.json").read_text())["meetings"]["fixture_exit_code"], 0)

    def test_missing_chrome_is_an_explicit_nonzero_setup_failure(self):
        env = dict(os.environ, CHROME_BIN="/missing-mcp-test-chrome")
        result = subprocess.run([sys.executable, str(SCRIPT.with_name("check_mcp_lifecycle.py")), "--output", str(self.root / "missing")],
            env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Chrome is required", result.stderr)
        self.assertEqual(json.loads((self.root / "missing/checks.json").read_text())["status"], "FAIL")
        self.assertNotIn("PASS MCP mandatory", result.stdout)




    def chrome_record(self):
        return {'code':'CHROME_STARTUP_TIMEOUT','phase':'wait_devtools','pid':123,
                'returncode':None,'port_state':'missing','elapsed_ms':10000,'timeout_ms':10000,
                'stderr':{'state':'sampled','size_bytes':10000,'sampled_bytes':8192,'markers':['sandbox']}}

    def test_chrome_diagnostic_reaches_hosted_output_preserves_failure(self):
        import contextlib, io
        record=self.chrome_record()
        record['stderr']['markers']=['devtools_listening']
        console=io.StringIO()
        script="print('MCP_CHROME_DIAGNOSTIC ' + " + repr(json.dumps(record)) + "); raise SystemExit(17)"
        with contextlib.redirect_stdout(console):
            code=self.runner.run_stage('conversation',[sys.executable,'-c',script],5,
                root=self.root,env=dict(os.environ),output=self.root)
        self.assertEqual(code,17)
        self.assertIn('Chrome startup: ',console.getvalue())
        self.assertIn('CHROME_STARTUP_TIMEOUT',console.getvalue())
        self.assertIn('devtools_listening',console.getvalue())
        self.assertNotIn('PASS MCP',console.getvalue())

    def test_chrome_diagnostic_rejects_content_unknown_shapes_and_unbounded_values(self):
        import copy
        path=self.root/'chrome.log'
        valid=self.chrome_record()
        cases=[]
        for key,value in [('phase','SECRET'),('pid',True),('returncode','SECRET'),('port_state',[]),
                          ('elapsed_ms',float('nan')),('timeout_ms',-1),('extra','SECRET'),('code',{})]:
            record=copy.deepcopy(valid);record[key]=value;cases.append(record)
        for key,value in [('markers',['SECRET']),('markers',[{}]),('sampled_bytes',8193),('state','SECRET')]:
            record=copy.deepcopy(valid);record['stderr'][key]=value;cases.append(record)
        for record in cases:
            with self.subTest(record=record):
                path.write_text('MCP_CHROME_DIAGNOSTIC '+json.dumps(record)+'\n')
                self.assertIsNone(self.runner.chrome_diagnostic(path))
        path.write_text('MCP_CHROME_DIAGNOSTIC '+json.dumps(valid)+'\n')
        self.assertEqual(json.loads(self.runner.chrome_diagnostic(path)),valid)
        link=self.root/'linked.log';link.symlink_to(path)
        self.assertIsNone(self.runner.chrome_diagnostic(link))


class CanonicalScaffoldCLI(unittest.TestCase):
    setUp = ScaffoldCLI.setUp
    write = ScaffoldCLI.write
    call = ScaffoldCLI.call

    def canonicalize(self):
        (self.root / 'backend/core').rename(self.root / 'core')
        (self.root / 'backend').rmdir()
        lock = json.loads((self.root / 'sources.lock.json').read_text())
        lock['canonical'] = dict(layout='canonical', path_mapping={
            'backend': '.', 'frontend': 'frontend', 'mac': 'mac'})
        self.write('sources.lock.json', json.dumps(lock))

    def test_canonical_prepare_never_creates_backend_link(self):
        self.canonicalize()
        for _ in range(2):
            result = self.call('prepare')
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / 'frontend/.local/backend').exists())
        self.assertFalse((self.root / 'frontend/.local/backend').is_symlink())
        self.assertFalse((self.root / 'backend').exists())

    def test_canonical_launch_passes_root_explicitly(self):
        self.canonicalize()
        result = self.call('fixture', '--state-root', str(self.root / 'state'))
        self.assertEqual(result.returncode, 0, result.stderr)
        args = json.loads((self.root / 'frontend/launch.json').read_text())
        self.assertEqual(args[args.index('--backend') + 1], str(self.root))

    def test_canonical_duplicate_and_missing_marker_rejected(self):
        self.canonicalize()
        (self.root / 'backend').mkdir()
        self.assertNotEqual(self.call('prepare').returncode, 0)
        (self.root / 'backend').rmdir()
        lock = json.loads((self.root / 'sources.lock.json').read_text())
        del lock['canonical']
        self.write('sources.lock.json', json.dumps(lock))
        self.assertNotEqual(self.call('prepare').returncode, 0)


if __name__ == "__main__":
    unittest.main()

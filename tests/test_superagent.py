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
        self.assertEqual((self.root / "frontend/steps.txt").read_text(), "build\ntest\nfinance\n")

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


if __name__ == "__main__":
    unittest.main()

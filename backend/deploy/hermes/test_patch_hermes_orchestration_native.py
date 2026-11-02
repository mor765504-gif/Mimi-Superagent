"""Real pinned source patch tests; no provider or live gateway calls."""
import ast
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("native_patch", Path(__file__).with_name("patch_hermes_orchestration_native.py"))
PATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCH)


class PatchTests(unittest.TestCase):
    def setUp(self):
        source = os.environ.get("HERMES_SOURCE")
        if not source:
            self.skipTest("HERMES_SOURCE must point at pinned real Hermes checkout")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for relative in PATCH.CHANGES:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((Path(source) / relative).read_text())

    def test_real_source_application_idempotence_and_native_routing(self):
        self.assertEqual(len(PATCH.patch(self.root)), 3)
        self.assertEqual(PATCH.patch(self.root), [])
        source = (self.root / "tools/delegate_tool_dispatch.py").read_text()
        tree = ast.parse(source)
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_run_batch")
        module = ast.Module(body=[node], type_ignores=[])
        calls = []
        ns = {"_Batch": object, "_dispatch_background": lambda b: calls.append("legacy"), "json": __import__("json")}
        exec(compile(module, "real-dispatch", "exec"), ns)
        class Managed:
            def dispatch(self, batch):
                calls.append("managed")
                return "WAIT_RESOURCE"
        self.assertEqual(ns["_run_batch"](object(), True, managed=Managed()), "WAIT_RESOURCE")
        self.assertEqual(calls, ["managed"])

    def test_drift_does_not_partially_patch(self):
        path = self.root / "tools/delegate_tool_child_run.py"
        path.write_text("# incompatible source\n")
        before = {p: p.read_bytes() for p in self.root.rglob("*.py")}
        with self.assertRaises(ValueError):
            PATCH.patch(self.root)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*.py")})


if __name__ == "__main__":
    unittest.main()

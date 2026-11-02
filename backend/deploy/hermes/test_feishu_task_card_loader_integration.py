"""Integration regression coverage for patched Feishu adapter task-card loader.

Verifies that creating per-turn task card state on the adapter does not shadow
or break the static module loader method, closing the integration test gap from
PR #144 against a temporary synthetic adapter fixture without mutating production
files or leaking sys.modules state.
"""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent


def _load_patcher():
    spec = importlib.util.spec_from_file_location(
        "patch_hermes_feishu_task_cards",
        HERE / "patch_hermes_feishu_task_cards.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


patcher = _load_patcher()

ADAPTER_FIXTURE = (
    "class FeishuAdapter(BasePlatformAdapter):\n"
    "    def x(self):\n"
    "        pass\n\n"
    + patcher.ADAPTER_ANCHOR
    + '        """Edit a previously sent Feishu text/post message."""\n'
)
RUN_TURN_FIXTURE = (
    "def f():\n"
    + patcher.RUN_TURN_OLD
    + "        ):\n            pass\n"
)


class FeishuTaskCardLoaderIntegrationTests(unittest.TestCase):
    def test_installed_adapter_loader_survives_turn_state_creation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "gateway").mkdir(parents=True)
            (root / "plugins/platforms/feishu").mkdir(parents=True)
            (root / patcher.RUN_TURN).write_text(RUN_TURN_FIXTURE, encoding="utf-8")
            (root / patcher.ADAPTER).write_text(ADAPTER_FIXTURE, encoding="utf-8")

            source_override = os.environ.get("FEISHU_TASK_CARDS_SOURCE_OVERRIDE")
            source_file = Path(source_override) if source_override else (HERE / "feishu_task_cards.py")

            with mock.patch.object(patcher, "MODULE_SRC", source_file):
                self.assertEqual(patcher.main([str(root)]), 0, "patcher failed on synthetic tree")

            adapter_path = root / patcher.ADAPTER
            self.assertTrue(adapter_path.is_file())
            self.assertTrue((root / patcher.MODULE_DEST).is_file())

            ns = {
                "BasePlatformAdapter": object,
                "SendResult": object,
                "__file__": str(adapter_path),
            }

            orig_module = sys.modules.pop("assisthub_task_cards", None)
            try:
                code = compile(adapter_path.read_text(encoding="utf-8"), str(adapter_path), "exec")
                exec(code, ns)
                adapter = ns["FeishuAdapter"]()

                # Call native_task_cards_enabled before turn state exists
                self.assertTrue(adapter.native_task_cards_enabled())

                # Create turn state through the dynamically loaded module
                mod = adapter._assisthub_task_cards()
                self.assertTrue(hasattr(mod, "_turns"), "assisthub_task_cards missing _turns function")
                turns = mod._turns(adapter)
                turns[("chat_1", "")] = object()

                # Second call must succeed without 'dict' object is not callable
                self.assertTrue(
                    adapter.native_task_cards_enabled(),
                    "native_task_cards_enabled failed after turn state creation",
                )
                self.assertTrue(
                    callable(adapter._assisthub_task_cards),
                    "adapter._assisthub_task_cards is not callable after turn state creation",
                )
            finally:
                sys.modules.pop("assisthub_task_cards", None)
                if orig_module is not None:
                    sys.modules["assisthub_task_cards"] = orig_module


if __name__ == "__main__":
    unittest.main()

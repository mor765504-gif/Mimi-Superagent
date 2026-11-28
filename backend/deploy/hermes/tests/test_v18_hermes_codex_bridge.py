"""Unit tests for VNext18 Hermes Codex-loop patch and UnifiedT0SessionBridge."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from deploy.hermes.patch_hermes_codex_loop import MARKER, patch_hermes_source
from deploy.hermes.plugins.mimi_orchestration.t0_bridge import UnifiedT0SessionBridge
from engineering.parallel_control.store import Store
from engineering.parallel_control.t0_unified_controller import (
    T0UnifiedController,
    UNIFIED_CONTROLLER_AUTH_MODE,
    UNIFIED_CONTROLLER_MODEL,
    build_unified_authority,
)


class HermesCodexBridgeTests(unittest.TestCase):
    def test_patch_hermes_codex_loop_neutralizes_codex_disables_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'model_tools.py'
            target.write_text(
                "CODEX_DISABLED_TOOLS = {'delegate_task', 'memory', 'session_search', 'todo'}\n"
                "def enabled(codex_app_server_disabled: bool) -> bool:\n"
                "    return not codex_app_server_disabled\n",
                encoding='utf-8',
            )
            changed = patch_hermes_source(root)
            self.assertEqual(changed, ['model_tools.py'])
            patched = target.read_text(encoding='utf-8')
            self.assertIn(MARKER, patched)
            self.assertIn('MIMI_UPSTREAM_CODEX_DISABLED_TOOLS_IGNORED', patched)
            self.assertIn('mimi_codex_app_server_bypassed', patched)
            self.assertIn('def mimi_native_tools_preserved() -> bool:', patched)
            # Second run must be idempotent
            self.assertEqual(patch_hermes_source(root), [])

    def test_unified_t0_session_bridge_lifecycle_and_stale_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@local'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'init'], check=True)

            state = tmp_path / 'state'
            state.mkdir(mode=0o700)
            fake_cli = tmp_path / 'fake-codex'
            fake_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_cli.chmod(0o755)

            auth = build_unified_authority(repo_id='bridge-test', repo_root=repo, unified_epoch=4)
            auth.bootstrap('t0:mimi:gpt-unified-e4', 4)
            store = Store(state, auth)

            def fake_runner(_binding):
                return {
                    'thread_id': 'th-bridge-1',
                    'usage': {'input_tokens': 10, 'output_tokens': 5},
                    'last_message': json.dumps({
                        'summary': 'Plan bridge check',
                        'tasks': [{
                            'task_id': 'BR-1',
                            'goal': 'Inspect app.py',
                            'write_set': ['app.py'],
                            'acceptance_refs': ['T0-01'],
                            'verification_commands': ['python3 -c "import app"'],
                        }],
                    }),
                }

            ctrl = T0UnifiedController(
                state_root=state,
                repo_id='bridge-test',
                repo_root=repo,
                authority=auth,
                store=store,
                controller_principal='t0:mimi:gpt-unified-e4',
                cli_path=fake_cli,
                runner_fn=fake_runner,
            )
            bridge = UnifiedT0SessionBridge(ctrl)
            status = bridge.status()
            self.assertTrue(status['ok'])
            self.assertEqual(status['role'], 'T0=C0=Mimi')
            self.assertEqual(status['model'], UNIFIED_CONTROLLER_MODEL)
            self.assertEqual(status['auth_mode'], UNIFIED_CONTROLLER_AUTH_MODE)

            submitted = bridge.submit_goal(request_id='req-1', goal='Inspect app.py')
            self.assertEqual(submitted['status'], 'ACCEPTED')
            listed = bridge.list_tasks()
            self.assertEqual(listed['count'], 1)
            self.assertEqual(listed['tasks'][0]['task_id'], 'BR-1')
            rec = bridge.recover()
            self.assertEqual(rec['status'], 'RECOVERED')
            self.assertEqual(rec['task_count'], 1)


if __name__ == '__main__':
    unittest.main()

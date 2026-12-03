import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from engineering.parallel_control.authority import Authority, Grant, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import ControlRequest, RegisterTask, TaskSpec
from engineering.parallel_control.store import Store
from engineering.parallel_control.t0_unified_controller import (
    UNIFIED_CONTROLLER_EFFORT,
    UNIFIED_CONTROLLER_MODEL,
    ControllerUnavailableError,
    T0UnifiedController,
    build_unified_authority,
    parse_codex_jsonl_output,
    validate_fixed_controller_model,
)


class UnifiedControllerTests(unittest.TestCase):
    def test_fixed_model_rejects_deepseek_and_dynamic_switch(self):
        validate_fixed_controller_model(UNIFIED_CONTROLLER_MODEL)
        for bad in ('deepseek-chat', 'deepseek-reasoner', 'gpt-6-luna', ''):
            with self.subTest(model=bad), self.assertRaises(ValueError):
                validate_fixed_controller_model(bad)

    def test_parse_codex_jsonl_output(self):
        stream = '\n'.join([
            json.dumps({'type': 'thread.started', 'thread_id': 'th-1'}),
            json.dumps({'type': 'item.completed', 'item': {'id': 'i0', 'type': 'error', 'message': 'warn'}}),
            json.dumps({'type': 'item.completed', 'item': {'id': 'i1', 'type': 'agent_message', 'text': '{"ok":true}'}}),
            json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}),
        ])
        parsed = parse_codex_jsonl_output(stream)
        self.assertEqual(parsed['thread_id'], 'th-1')
        self.assertEqual(parsed['last_message'], '{"ok":true}')
        self.assertEqual(parsed['usage']['output_tokens'], 5)

    def test_succession_handover_and_closed_loop_with_recovery(self):
        with tempfile.TemporaryDirectory(prefix='t0-unified-') as tmp:
            root = Path(tmp).resolve()
            state_root = root / 'state'
            state_root.mkdir(mode=0o700)
            repo_root = root / 'repo'
            repo_root.mkdir()
            subprocess.run(['git', 'init', '-b', 'cand'], cwd=repo_root, check=True, capture_output=True)
            subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=repo_root, check=True)
            subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=repo_root, check=True)
            (repo_root / 'buggy.py').write_text('def add(a, b):\n    return a - b\n')
            subprocess.run(['git', 'add', 'buggy.py'], cwd=repo_root, check=True)
            subprocess.run(['git', 'commit', '-m', 'init buggy'], cwd=repo_root, check=True, capture_output=True)

            old_principal = 'c0:neon:old-e1'
            new_principal = 't0:mimi:gpt-unified-e2'
            auth = build_unified_authority(
                repo_id='mor765504-gif/assisthub',
                repo_root=repo_root,
                previous_principal=old_principal,
                previous_epoch=1,
                unified_principal=new_principal,
                unified_epoch=2,
            )
            auth.bootstrap(old_principal, 1)
            store = Store(state_root, auth)
            try:
                fake_cli = root / 'fake-codex'
                fake_cli.write_text('#!/bin/sh\nexit 0\n')
                fake_cli.chmod(0o755)

                calls = []

                def fake_runner(binding):
                    calls.append((binding.runner_ref, binding.model_id, binding.effort, binding.multi_agent, binding.sandbox))
                    if 't0-planner' in binding.runner_ref:
                        return {
                            'thread_id': 'th-plan-1',
                            'usage': {'input_tokens': 50, 'output_tokens': 20},
                            'last_message': json.dumps({
                                'summary': 'Fix add() sign error in buggy.py',
                                'tasks': [{
                                    'task_id': 'FIX-ADD-01',
                                    'goal': 'Fix add() to return a + b and add test',
                                    'write_set': ['buggy.py'],
                                    'acceptance_refs': ['T0-05'],
                                    'verification_commands': ['python3 -c "from buggy import add; assert add(2,3)==5"'],
                                }],
                            }),
                        }
                    # Worker mutates repo_root to fix buggy.py
                    (repo_root / 'buggy.py').write_text('def add(a, b):\n    return a + b\n')
                    return {
                        'thread_id': 'th-work-1',
                        'usage': {'input_tokens': 80, 'output_tokens': 30},
                        'last_message': 'Fixed buggy.py add() to return a + b.',
                    }

                ctrl = T0UnifiedController(
                    state_root=state_root,
                    repo_id='mor765504-gif/assisthub',
                    repo_root=repo_root,
                    authority=auth,
                    store=store,
                    controller_principal=new_principal,
                    cli_path=fake_cli,
                    runner_fn=fake_runner,
                )
                handover = ctrl.handover_from_previous_owner(old_principal=old_principal)
                self.assertEqual(handover['status'], 'HANDOVER_COMPLETED')
                self.assertEqual(handover['new_epoch'], 2)
                self.assertEqual(handover['new_principal'], new_principal)

                # Old C0 writes must be rejected as stale after handover
                old_ctx = auth.issue_context(old_principal)
                stale_res = store.dispatch(
                    ControlRequest(
                        request_id='stale-req',
                        expected_revision=store.snapshot('mor765504-gif/assisthub').revision,
                        action='register_task',
                        payload=RegisterTask(task=TaskSpec(
                            task_id='STALE', repo_id='mor765504-gif/assisthub',
                            goal='should fail', acceptance_refs=('T0',), base_sha='0' * 40,
                        )),
                    ),
                    old_ctx,
                )
                self.assertEqual(stale_res.status, 'stale')

                # Plan -> Dispatch Worker -> Independent Verify -> Deliver Candidate
                planned = ctrl.submit_engineering_goal(request_id='req-1', goal='Fix add() in buggy.py')
                self.assertEqual(planned['status'], 'ACCEPTED')
                self.assertEqual(planned['tasks'][0]['task_id'], 'FIX-ADD-01')

                worked = ctrl.dispatch_worker(
                    request_id='req-w1', task_id='FIX-ADD-01', worker_cwd=repo_root, prompt='Fix add()',
                )
                self.assertEqual(worked['status'], 'REVIEW_READY')

                ver_ws = root / 'verifier-ws'
                ver_ws.mkdir()
                verified = ctrl.consume_and_verify(
                    request_id='req-v1',
                    task_id='FIX-ADD-01',
                    attempt_id=worked['attempt_id'],
                    acceptance_source=repo_root,
                    verifier_workspace=ver_ws,
                    verification_cmd=['python3', '-c', 'from buggy import add; assert add(2,3)==5'],
                )
                self.assertEqual(verified['outcome'], 'PASS')
                self.assertEqual(verified['status'], 'INTEGRATION_READY')

                delivered = ctrl.deliver_candidate(
                    request_id='req-d1',
                    task_id='FIX-ADD-01',
                    candidate_repo=repo_root,
                    commit_message='fix: correct add() in buggy.py',
                )
                self.assertEqual(delivered['status'], 'ACCEPTED')
                self.assertEqual(delivered['branch'], 'cand')

                # Verify pinned controller model & multi_agent=False were enforced
                self.assertEqual(calls[0][1], UNIFIED_CONTROLLER_MODEL)
                self.assertEqual(calls[0][2], UNIFIED_CONTROLLER_EFFORT)
                self.assertIs(calls[0][3], False)
                self.assertEqual(calls[0][4], 'read-only')

                # Verify cold recovery preserves epoch 2 without creating a second owner
                store.close()
                auth2 = build_unified_authority(
                    repo_id='mor765504-gif/assisthub',
                    repo_root=repo_root,
                    unified_principal=new_principal,
                    unified_epoch=2,
                )
                auth2.bootstrap(new_principal, 2)
                store2 = Store(state_root, auth2)
                try:
                    ctrl2 = T0UnifiedController(
                        state_root=state_root,
                        repo_id='mor765504-gif/assisthub',
                        repo_root=repo_root,
                        authority=auth2,
                        store=store2,
                        controller_principal=new_principal,
                        cli_path=fake_cli,
                        runner_fn=fake_runner,
                    )
                    rec = ctrl2.recover()
                    self.assertEqual(rec['status'], 'RECOVERED')
                    self.assertEqual(rec['controller_epoch'], 2)
                    self.assertEqual(rec['controller_principal'], new_principal)
                    self.assertEqual(rec['task_count'], 1)
                finally:
                    store2.close()
            finally:
                if not store._closed:
                    store.close()

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from engineering.parallel_control.runners import RunnerBinding, codex_binding
from engineering.parallel_control.supervisor import Supervisor
from engineering.parallel_control.contracts import Attempt


class RunnerTests(unittest.TestCase):
    def test_codex_choices_have_no_implicit_defaults(self):
        base = dict(cli_path=Path(sys.executable), cwd=Path.cwd(),
                    runner_ref='task', prompt='inspect')
        with self.assertRaises(TypeError):
            codex_binding(**base, model_id='gpt-6-luna', effort='high')
        explicit = dict(base, model_id='host-model-v2', effort='medium',
                        service_tier='fast', sandbox='read-only')
        for omitted in ('model_id', 'effort', 'service_tier', 'sandbox'):
            with self.subTest(omitted=omitted), self.assertRaises(TypeError):
                codex_binding(**{key: value for key, value in explicit.items() if key != omitted})
        with self.assertRaises(ValueError):
            RunnerBinding(runner_ref='task', cwd=Path.cwd(), kind='codex',
                model_id='gpt-6-luna', effort='high',
                argv=(sys.executable, 'exec', '--model', 'gpt-6-luna',
                      '-c', 'model_reasoning_effort="high"', '--sandbox', 'read-only',
                      '--cd', str(Path.cwd()), '--json', '--', 'inspect'))

    def test_codex_preserves_task_choices_and_configured_route(self):
        cases = (('gpt-6-luna', 'low', 'fast'),
                 ('gpt-6.1-sol', 'medium', 'flex'),
                 ('host/model-v2', 'future-effort', 'future-tier'))
        for model, effort, tier in cases:
            with self.subTest(model=model, effort=effort, tier=tier):
                binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
                    runner_ref='approved-host', model_id=model, effort=effort,
                    service_tier=tier, sandbox='read-only', prompt='inspect')
                self.assertEqual((binding.model_id, binding.effort, binding.service_tier,
                                  binding.sandbox), (model, effort, tier, 'read-only'))
                self.assertEqual(binding.argv, (sys.executable, 'exec', '--model', model,
                    '-c', f'model_reasoning_effort="{effort}"', '-c', f'service_tier="{tier}"',
                    '--sandbox', 'read-only', '--cd', str(Path.cwd()), '--json', '--', 'inspect'))
                for unselected in ('--ignore-user-config', '--profile', '--oss', '--local-provider'):
                    self.assertNotIn(unselected, binding.argv)

    def test_codex_sandbox_is_independent_of_model(self):
        for model in ('gpt-6-luna', 'gpt-6.1-sol', 'host-model-v2'):
            for sandbox in ('read-only', 'workspace-write'):
                with self.subTest(model=model, sandbox=sandbox):
                    binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
                        runner_ref='task', model_id=model, effort='medium',
                        service_tier='fast', sandbox=sandbox, prompt='inspect')
                    self.assertEqual(binding.sandbox, sandbox)
                    self.assertEqual(binding.argv[binding.argv.index('--sandbox') + 1], sandbox)

    def test_codex_config_values_remain_toml_strings(self):
        effort = 'custom"\\effort'
        tier = 'fast";sandbox="danger-full-access'
        binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
            runner_ref='task', model_id='host/model-v2', effort=effort,
            service_tier=tier, sandbox='read-only', prompt='inspect')
        overrides = [binding.argv[i + 1] for i, arg in enumerate(binding.argv[:-1]) if arg == '-c']
        self.assertEqual(len(overrides), 2)
        self.assertEqual(tomllib.loads('\n'.join(overrides)),
                         {'model_reasoning_effort': effort, 'service_tier': tier})

    def test_codex_rejects_unsafe_or_missing_selection_values(self):
        explicit = dict(cli_path=Path(sys.executable), cwd=Path.cwd(),
            runner_ref='task', model_id='host-model-v2', effort='medium',
            service_tier='fast', sandbox='read-only', prompt='inspect')
        invalid = (None, True, 7, '', ' ', ' padded', 'padded ', 'two words',
                   'bad\targ', 'bad\narg', 'bad\rarg', 'bad\x00arg', 'bad\x1barg',
                   'bad\x7farg', 'bad\x85arg', 'bad\u200barg', 'bad\ud800arg', '-', '--override')
        for field in ('model_id', 'effort', 'service_tier'):
            for value in invalid:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    codex_binding(**dict(explicit, **{field: value}))
        for value in (None, '', 'danger-full-access', '--read-only', True, 7):
            with self.subTest(sandbox=value), self.assertRaises(ValueError):
                codex_binding(**dict(explicit, sandbox=value))

    def test_codex_preserves_host_config_location_selectors_by_default(self):
        with patch.dict(os.environ, {'HOME': str(Path.cwd()), 'CODEX_HOME': str(Path.cwd()),
                                    'P2_SECRET': 'not-copied', 'OPENAI_' + 'API_KEY': 'not-' + 'copied',
                                    'HTTP_PROXY': 'not-copied', 'PYTHONPATH': 'not-copied'}):
            binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
                runner_ref='approved-host', model_id='host-model-v2', effort='medium',
                service_tier='fast', sandbox='read-only', prompt='inspect')
        self.assertEqual(binding.env().get('HOME'), str(Path.cwd()))
        self.assertEqual(binding.env().get('CODEX_HOME'), str(Path.cwd()))
        for secret in ('P2_SECRET', 'OPENAI_' + 'API_KEY', 'HTTP_PROXY', 'PYTHONPATH'):
            self.assertNotIn(secret, binding.env())

    def test_codex_explicit_config_location_selectors_take_precedence(self):
        with patch.dict(os.environ, {'HOME': '/ambient/home', 'CODEX_HOME': '/ambient/codex'}):
            binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
                runner_ref='approved-host', model_id='host-model-v2', effort='medium',
                service_tier='fast', sandbox='read-only', prompt='inspect',
                environment=(('HOME', '/selected/home'), ('CODEX_HOME', '/selected/codex')))
        self.assertEqual(binding.env()['HOME'], '/selected/home')
        self.assertEqual(binding.env()['CODEX_HOME'], '/selected/codex')

    def test_acceptance_workspace_is_available_to_task_selected_models(self):
        with tempfile.TemporaryDirectory(prefix='p2-acceptance-') as tmp:
            root = Path(tmp).resolve()
            source, workspace = root / 'source', root / 'artifacts'
            source.mkdir()
            workspace.mkdir()
            for model in ('gpt-6.1-sol', 'host-model-v2'):
                with self.subTest(model=model):
                    binding = codex_binding(cli_path=Path(sys.executable), cwd=workspace,
                        runner_ref='acceptance-task', model_id=model, effort='medium',
                        service_tier='fast', sandbox='workspace-write',
                        prompt='inspect source without edits', acceptance_source=source,
                        environment=(('TMPDIR', str(workspace)),))
                    self.assertEqual(binding.sandbox, 'workspace-write')
                    self.assertEqual(binding.acceptance_source, str(source))
                    self.assertNotIn('--add-dir', binding.argv)
                    self.assertIn('sandbox_workspace_write.exclude_slash_tmp=true', binding.argv)
                    self.assertIn('sandbox_workspace_write.exclude_tmpdir_env_var=true', binding.argv)
                    self.assertNotIn(str(source), binding.argv)
                    self.assertEqual(binding.env()['TMPDIR'], str(workspace))

    def test_acceptance_source_cannot_overlap_writable_workspace(self):
        with tempfile.TemporaryDirectory(prefix='p2-acceptance-') as tmp:
            root = Path(tmp).resolve()
            source, workspace = root / 'source', root / 'artifacts'
            source.mkdir()
            workspace.mkdir()
            nested = workspace / 'nested'
            nested.mkdir()
            alias = root / 'workspace-alias'
            alias.symlink_to(workspace, target_is_directory=True)
            explicit = dict(cli_path=Path(sys.executable), cwd=workspace,
                runner_ref='acceptance-task', model_id='host-model-v2', effort='medium',
                service_tier='fast', sandbox='workspace-write', prompt='inspect')
            for unsafe_source in (workspace, root, nested, alias, root / 'missing'):
                with self.subTest(source=unsafe_source), self.assertRaises(ValueError):
                    codex_binding(**explicit, acceptance_source=unsafe_source)
            with self.assertRaises(ValueError):
                codex_binding(**dict(explicit, sandbox='read-only'), acceptance_source=source)

    def test_environment_and_codex_argv_cannot_override_binding(self):
        for environment in ((('OPENAI_API_KEY', 'forbidden'),),
                            (('PYTHONPATH', 'forbidden'),),
                            (('LD_PRELOAD', 'forbidden'),),
                            (('HOME', '/one'), ('HOME', '/two')),
                            (('PYTHONDONTWRITEBYTECODE', '0'),)):
            with self.subTest(environment=environment), self.assertRaises(ValueError):
                RunnerBinding(runner_ref='s', argv=(sys.executable, '-c', 'pass'),
                    cwd=Path.cwd(), model_id='synthetic', effort='high', environment=environment)
        binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
            runner_ref='task', model_id='host-model-v2', effort='medium',
            service_tier='fast', sandbox='read-only', prompt='inspect')
        for metadata in ({'model_id': 'another-model'}, {'effort': 'high'},
                         {'service_tier': 'flex'}, {'service_tier': None},
                         {'sandbox': 'workspace-write'}, {'sandbox': None}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                replace(binding, **metadata)
        for inserted in (('--ignore-user-config',), ('--add-dir', str(Path.cwd())),
                         ('-c', 'service_tier="flex"'), ('-c', 'model_reasoning_effort="high"'),
                         ('--sandbox', 'workspace-write')):
            with self.subTest(inserted=inserted), self.assertRaises(ValueError):
                replace(binding, argv=binding.argv[:-2] + inserted + binding.argv[-2:])
        with self.assertRaises(ValueError):
            replace(binding, argv=binding.argv[:-2] + binding.argv[-1:])

    def test_codex_prompt_is_literal_and_cannot_select_stdin(self):
        explicit = dict(cli_path=Path(sys.executable), cwd=Path.cwd(), runner_ref='task',
            model_id='host-model-v2', effort='medium', service_tier='fast', sandbox='read-only')
        for prompt in ('$(touch forbidden); $P2_SECRET', '--sandbox danger-full-access',
                       'inspect\n--add-dir /private'):
            with self.subTest(prompt=prompt):
                binding = codex_binding(**explicit, prompt=prompt)
                self.assertEqual(binding.argv[-2:], ('--', prompt))
        for prompt in (None, 7, '', '-', 'bad\x00prompt'):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                codex_binding(**explicit, prompt=prompt)
        binding = codex_binding(**explicit, prompt='inspect')
        for prompt in ('', '-'):
            with self.subTest(raw_prompt=prompt), self.assertRaises(ValueError):
                replace(binding, argv=binding.argv[:-1] + (prompt,))

    def test_task_choices_survive_supervisor_receipt_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix='p2-binding-') as tmp:
            root = Path(tmp).resolve()
            binding = codex_binding(cli_path=Path(sys.executable), cwd=root,
                runner_ref='task', model_id='host/model-v2', effort='future-effort',
                service_tier='future-tier', sandbox='read-only', prompt='inspect')
            supervisor = Supervisor(root / 'receipts', bindings=(binding,))
            attempt = Attempt(attempt_id='a', task_id='t', generation=1, state='RESERVED')
            token = supervisor.reserve(attempt, binding)
            raw = json.loads((root / 'receipts' / 'a' / 'starting.json').read_text())['binding']
            self.assertEqual({key: raw[key] for key in ('model_id', 'effort', 'service_tier', 'sandbox')},
                {'model_id': 'host/model-v2', 'effort': 'future-effort',
                 'service_tier': 'future-tier', 'sandbox': 'read-only'})
            restored = RunnerBinding(**dict(raw, cwd=Path(raw['cwd']), argv=tuple(raw['argv']),
                cancel_grants=tuple(raw['cancel_grants']),
                environment=tuple(tuple(pair) for pair in raw['environment'])))
            self.assertEqual(restored, binding)
            restarted = Supervisor(root / 'receipts', bindings=(restored,))
            self.assertEqual(restarted.reserve(attempt, restored), token)

    def test_stdin_closed_env_scrubbed_literal_argv_private_output(self):
        with tempfile.TemporaryDirectory(prefix='p2-runner-') as tmp:
            root = Path(tmp)
            script = "import os,sys,json; print(json.dumps([sys.stdin.read(),os.environ.get('P2_SECRET'),sys.argv[1]]),flush=True)"
            literal = '$(touch should-never-exist); $P2_SECRET'
            binding = RunnerBinding(runner_ref='synthetic', argv=(sys.executable, '-c', script, literal),
                cwd=root, model_id='synthetic', effort='high')
            self.assertIsNone(binding.service_tier)
            self.assertIsNone(binding.sandbox)
            supervisor = Supervisor(root / 'receipts', bindings=(binding,))
            with patch.dict(os.environ, {'P2_SECRET': 'must-not-be-inherited'}):
                process = supervisor.start(Attempt(attempt_id='a', task_id='t', generation=1, state='RESERVED'), binding)
                import time
                deadline = time.monotonic() + 5
                while True:
                    observation = supervisor.inspect(process)
                    if observation.state == 'EXITED':
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                output = Path(observation.result_refs[0])
                self.assertEqual(json.loads(output.read_text()), ['', None, literal])
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
                self.assertFalse((root / 'should-never-exist').exists())


if __name__ == '__main__':
    unittest.main()

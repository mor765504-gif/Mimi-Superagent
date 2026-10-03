import os
from pathlib import Path
import sys
import tempfile
import unittest
from engineering.parallel_control.runners import RunnerBinding, codex_binding
from engineering.parallel_control.supervisor import Supervisor
from engineering.parallel_control.contracts import Attempt

class RunnerTests(unittest.TestCase):
    def test_codex_explicit_model_effort_read_only(self):
        binding = codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
            runner_ref='luna', model_id='gpt-6-luna', effort='high', prompt='$(touch forbidden)',
            cancel_grants=('cancel-test',))
        self.assertIn('gpt-6-luna', binding.argv)
        self.assertIn('model_reasoning_effort="high"', binding.argv)
        self.assertIn('read-only', binding.argv)
        self.assertEqual(binding.argv[-1], '$(touch forbidden)')
        with self.assertRaises(ValueError):
            codex_binding(cli_path=Path(sys.executable), cwd=Path.cwd(),
                runner_ref='luna', model_id='fallback', effort='high', prompt='x')

    def test_codex_preserves_configured_route_without_silent_reset(self):
        for model, sandbox in (('gpt-6-luna', 'read-only'), ('gpt-6.1-sol', 'workspace-write')):
            with self.subTest(model=model):
                binding=codex_binding(cli_path=Path(sys.executable),cwd=Path.cwd(),
                    runner_ref='approved-host',model_id=model,effort='high',prompt='inspect')
                self.assertNotIn('--ignore-user-config',binding.argv)
                self.assertEqual(binding.argv,(sys.executable,'exec','--model',model,
                    '-c','model_reasoning_effort="high"','--sandbox',sandbox,
                    '--cd',str(Path.cwd()),'--json','--','inspect'))
                overrides=[binding.argv[i+1] for i,arg in enumerate(binding.argv[:-1]) if arg=='-c']
                self.assertEqual(overrides,['model_reasoning_effort="high"'])
                self.assertNotIn('--profile',binding.argv)
                self.assertNotIn('--oss',binding.argv)
                self.assertNotIn('--local-provider',binding.argv)

    def test_codex_preserves_host_config_location_selectors_by_default(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{'HOME':str(Path.cwd()),'CODEX_HOME':str(Path.cwd()),
                                    'P2_SECRET':'not-copied'}):
            binding=codex_binding(cli_path=Path(sys.executable),cwd=Path.cwd(),
                runner_ref='approved-host',model_id='gpt-6-luna',effort='high',prompt='inspect')
        self.assertEqual(binding.env().get('HOME'),str(Path.cwd()))
        self.assertEqual(binding.env().get('CODEX_HOME'),str(Path.cwd()))
        self.assertNotIn('P2_SECRET',binding.env())

    def test_luna_acceptance_workspace_preserves_source_outside_write_roots(self):
        with tempfile.TemporaryDirectory(prefix='p2-acceptance-') as tmp:
            workspace=Path(tmp).resolve()
            source=Path.cwd().resolve()
            binding=codex_binding(cli_path=Path(sys.executable),cwd=workspace,
                runner_ref='luna-acceptance',model_id='gpt-6-luna',effort='high',
                prompt='inspect source without edits',acceptance_source=source,
                environment=(('TMPDIR',str(workspace)),))
            self.assertIn('workspace-write',binding.argv)
            self.assertNotIn('--add-dir',binding.argv)
            self.assertIn('sandbox_workspace_write.exclude_slash_tmp=true',binding.argv)
            self.assertIn('sandbox_workspace_write.exclude_tmpdir_env_var=true',binding.argv)
            self.assertNotIn(str(source),binding.argv)
            self.assertEqual(binding.env()['TMPDIR'],str(workspace))
            with self.assertRaises(ValueError):
                codex_binding(cli_path=Path(sys.executable),cwd=source,
                    runner_ref='luna',model_id='gpt-6-luna',effort='high',
                    prompt='x',acceptance_source=source)

    def test_environment_and_codex_argv_cannot_override_binding(self):
        from dataclasses import replace
        with self.assertRaises(ValueError):
            RunnerBinding(runner_ref='s',argv=(sys.executable,'-c','pass'),
                cwd=Path.cwd(),model_id='synthetic',effort='high',
                environment=(('OPENAI_API_KEY','forbidden'),))
        binding=codex_binding(cli_path=Path(sys.executable),cwd=Path.cwd(),
            runner_ref='luna',model_id='gpt-6-luna',effort='high',prompt='x')
        with self.assertRaises(ValueError):
            replace(binding,argv=binding.argv[:2]+('--ignore-user-config',)+binding.argv[2:])
        with self.assertRaises(ValueError):
            replace(binding,argv=binding.argv[:-2]+('--add-dir',str(Path.cwd()))+binding.argv[-2:])

    def test_stdin_closed_env_scrubbed_literal_argv_private_output(self):
        with tempfile.TemporaryDirectory(prefix='p2-runner-') as tmp:
            root=Path(tmp)
            script = "import os,sys,json; print(json.dumps([sys.stdin.read(),os.environ.get('P2_SECRET'),sys.argv[1]]),flush=True)"
            literal='$(touch should-never-exist); $P2_SECRET'
            binding=RunnerBinding(runner_ref='synthetic', argv=(sys.executable,'-c',script,literal),
                cwd=root, model_id='synthetic', effort='high')
            supervisor=Supervisor(root/'receipts',bindings=(binding,))
            os.environ['P2_SECRET']='must-not-be-inherited'
            try:
                process=supervisor.start(Attempt(attempt_id='a',task_id='t',generation=1,state='RESERVED'),binding)
                import time,json
                deadline=time.monotonic()+5
                while True:
                    observation=supervisor.inspect(process)
                    if observation.state=='EXITED': break
                    self.assertLess(time.monotonic(),deadline)
                    time.sleep(.02)
                output=Path(observation.result_refs[0])
                self.assertEqual(json.loads(output.read_text()),['',None,literal])
                self.assertEqual(output.stat().st_mode & 0o777,0o600)
                self.assertFalse((root/'should-never-exist').exists())
            finally: os.environ.pop('P2_SECRET',None)

if __name__=='__main__': unittest.main()

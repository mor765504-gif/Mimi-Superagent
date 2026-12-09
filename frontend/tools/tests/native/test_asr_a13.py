"""Focused CLI/import guards only; no host projection/binding/key is read."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'tools/tests/native'), str(ROOT), str(ROOT/'.local/backend'), str(ROOT/'.local/backend/core')]
from asr_a5_source import load_a5


class ASRGuardTests(unittest.TestCase):
    def cli(self, args, message):
        r = subprocess.run([sys.executable,'-s',str(ROOT/'tools/run-ui26-model.py'),
            '--python',sys.executable,'--backend','/FAKE-backend','--native','/FAKE-native',
            '--state-root','/tmp/FAKE-never-created','--fake-model',*args],capture_output=True,text=True)
        self.assertEqual(r.returncode,2,r.stdout+r.stderr)
        self.assertIn(message,r.stderr)
        self.assertFalse(Path('/tmp/FAKE-never-created').exists())

    def test_real_requires_confirmations_and_token_fd_even_fake_model(self):
        self.cli(['--real-asr'],'both account confirmations')
        args=['--real-asr','--asr-source-root','/FAKE-source','--host-projection','/FAKE-projection',
              '--binding-file','/FAKE-binding','--verified-account-policy','--confirmed-unmanaged-account']
        self.cli(args,'requires UI token output FD')

    def test_real_never_accepts_fake_or_unused_account_inputs(self):
        self.cli(['--real-asr','--fake-asr'],'not allowed with argument')
        self.cli(['--fake-asr','--binding-file','/FAKE-binding'],'account inputs require explicit real-asr')
        self.cli(['--asr-fixture','completed'],'requires fake-asr')

    def test_selected_helpers_do_not_bootstrap_or_override_candidate_modules(self):
        import adapters.multimodal.production as production
        # Import definitions only; do not call either file reader.
        from adapters.multimodal import host
        self.assertTrue(Path(host.__file__).is_relative_to(ROOT/'.local/backend'))
        self.assertTrue(callable(host.load_bailian_binding) and callable(host.controlled_secret_reader))
        before=dict(sys.modules)
        helper=load_a5(ROOT.parent/'U10',i0_root=ROOT,backend_root=ROOT/'.local/backend')
        self.assertEqual(len(helper.hashes),4)
        self.assertIs(sys.modules['adapters.multimodal.production'],production)
        self.assertTrue(Path(production.__file__).is_relative_to(ROOT/'.local/backend'))
        for name in ('bootstrap','live_candidate','account_usage','real_provider'):
            self.assertIs(sys.modules.get(name),before.get(name))
        self.assertNotIn('u10_a5_u09_feature',sys.modules)
        with self.assertRaisesRegex(RuntimeError,'standalone_a5_bootstrap_forbidden'):
            helper.live_candidate.setup(None)
        real=helper.real_provider
        with patch.object(real,'projection',side_effect=AssertionError('no host reads')):
            with self.assertRaisesRegex(ValueError,'policy_review_required'):
                real.provider_factory(host_projection='/FAKE-projection',binding_file='/FAKE-binding',verified_account_policy=False)
            with patch.object(real.os,'geteuid',return_value=501),patch.object(real.pwd,'getpwuid',return_value=SimpleNamespace(pw_name='FAKE-user')):
                with self.assertRaisesRegex(ValueError,'existing_hermes_uid_required'):
                    real.provider_factory(host_projection='/FAKE-projection',binding_file='/FAKE-binding',verified_account_policy=True)


if __name__=='__main__':unittest.main(verbosity=2)

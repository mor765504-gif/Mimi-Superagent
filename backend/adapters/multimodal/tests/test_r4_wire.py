"""Actual R4 shell against synthetic host tools, no deployment."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from deploy.gha.tests import test_mimi_wire_multimodal_filetrans as ft

ROOT=Path(__file__).resolve().parents[3]
SCRIPT=ROOT/'deploy/gha/mimi-wire-multimodal-r4.sh'


class WireTests(unittest.TestCase):
    setUp=ft.FiletransWireTests.setUp

    def run_script(self,**changes):
        import subprocess
        env=dict(self.env)
        for key,value in self.env.items():
            if key.startswith('WIRE_FT_'): env[key.replace('WIRE_FT_','WIRE_R4_')]=value
        result=subprocess.run(['bash',str(SCRIPT)],cwd=ROOT,env=dict(env,**changes),capture_output=True,text=True)
        self.assertNotIn('SYNTHETIC_KEY',result.stdout+result.stderr)
        return result

    def test_happy_timeout_only_and_key_bytes_inode_untouched(self):
        before=json.loads(self.config.read_text()); self.config.chmod(0o600)
        info=self.config.stat(); env_info=self.envfile.stat()
        result=self.run_script()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        after=json.loads(self.config.read_text())
        before['mcp_servers']['multimodal']['timeout']=660
        self.assertEqual(after,before)
        self.assertEqual(self.config.stat().st_uid,info.st_uid)
        self.assertEqual(self.config.stat().st_mode&0o777,0o600)
        expected=self.original.replace(b'"qwen3-asr-flash"]',b'"qwen3-asr-flash","qwen3-asr-flash-filetrans"]')
        self.assertEqual(self.envfile.read_bytes(),expected)
        self.assertEqual(self.envfile.stat().st_ino,env_info.st_ino)
        calls=self.calls.read_text()
        self.assertEqual(calls.count('restart assisthub-school.service'),1)
        self.assertNotIn('assisthub-core',calls)
        self.assertNotIn('hermes-gateway',calls)

    def test_post_restart_failure_rolls_back_config_only(self):
        before=self.config.read_bytes()
        result=self.run_script(FAIL_ACTIVE='1')
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual(self.envfile.read_bytes(),self.original)
        self.assertEqual(self.calls.read_text().count('restart assisthub-school.service'),2)

    def test_candidate_failure_rolls_back_before_restart(self):
        before=self.config.read_bytes()
        result=self.run_script(FAIL_VERIFY='1')
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_bytes(),before)
        self.assertNotIn('restart',self.calls.read_text())

    def test_patch_rejects_drift_and_uses_existing_host_wait(self):
        from adapters.multimodal.r4_wire import patch_timeout
        backup=self.root/'original-config'; backup.write_bytes(self.config.read_bytes())
        cfg=json.loads(self.config.read_text())
        cfg['mcp_servers']['multimodal']['env']['ASSISTHUB_MM_WAIT_SECONDS']='120'
        self.config.write_text(json.dumps(cfg)); backup.write_bytes(self.config.read_bytes())
        patch_timeout(str(self.config),wait_seconds=120,backup=str(backup))
        self.assertEqual(json.loads(self.config.read_text())['mcp_servers']['multimodal']['timeout'],180)
        self.config.write_text('{"new":"rewrite"}')
        with self.assertRaisesRegex(ValueError,'config_changed'):
            patch_timeout(str(self.config),wait_seconds=120,backup=str(backup))

    def test_real_tools_and_host_check_without_provider_or_key(self):
        from adapters.multimodal.r4_wire import verify
        from adapters.multimodal.production import BUDGET_REF,CREDENTIAL_REF,MODELS,CATEGORIES
        from adapters.multimodal.wire import entry
        from types import SimpleNamespace
        state=self.root/'state'; state.mkdir(mode=0o700)
        projection=self.root/'multimodal-host.json'; projection.write_text(json.dumps({
            'owner':'synthetic','chat':'synthetic','blob_root':str(state),'free_quota_only_confirmed':False})); projection.chmod(0o640)
        values=dict(region='cn-beijing',allowed_model_ids=json.dumps(list(MODELS)),data_policy=json.dumps(list(CATEGORIES)),
                    budget_ref=BUDGET_REF,credential_ref=CREDENTIAL_REF)
        self.envfile.write_bytes(self.key+''.join(k+'='+v+'\n' for k,v in values.items()).encode())
        spec=entry(SimpleNamespace(env=str(self.envfile),state=str(state),source=str(ROOT),python=sys.executable))
        spec['timeout']=660
        self.config.write_text(json.dumps({'mcp_servers':{'multimodal':spec}}))
        with patch.dict('sys.modules',{'pypdfium2':SimpleNamespace(), 'PIL':SimpleNamespace()}), \
             patch('adapters.multimodal.providers.bailian.BailianClient._credential',side_effect=AssertionError('key read')):
            verify(str(self.config),str(self.envfile),str(ROOT),sys.executable,600)
        self.assertFalse((state/'budget.json').exists())

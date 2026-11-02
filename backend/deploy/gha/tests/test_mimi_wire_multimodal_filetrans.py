"""Actual deployment shell + helper with synthetic env and fake host tools."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[3]
SCRIPT=ROOT/'deploy/gha/mimi-wire-multimodal-filetrans.sh'

class FiletransWireTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'deploy/gha/tests'); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve(); self.bin=self.root/'bin'; self.bin.mkdir()
        self.envfile=self.root/'bailian.env'
        self.key=b'DASHSCOPE_API_KEY=  "SYNTHETIC_KEY_NEVER_READ_OR_PRINT"  \r\n'
        self.original=self.key+b'region=cn-beijing\nallowed_model_ids=["qwen3-vl-flash","qwen3-asr-flash"]\r\nother=untouched\n'
        self.envfile.write_bytes(self.original); self.envfile.chmod(0o640)
        self.home=self.root/'home'; self.home.mkdir(); self.config=self.home/'config.yaml'
        from types import SimpleNamespace
        from adapters.multimodal.wire import entry
        spec=entry(SimpleNamespace(env=str(self.envfile),state=str(self.root/'state'),source=str(ROOT),python=sys.executable))
        self.config.write_text(json.dumps({'other':'preserve','mcp_servers':{'multimodal':spec}})); self.calls=self.root/'calls'
        for name,code in {
            'id':'echo 0',
            'systemctl':'echo "systemctl $*" >> "$CALLS"\nif [ "$1" = show ]; then printf "User=assisthub-school\\nEnvironment=HERMES_HOME=%s\\n" "$SYNTHETIC_HOME"; fi\nif [ "$1" = is-active ] && [ "${FAIL_ACTIVE:-}" = 1 ]; then exit 1; fi',
            'runuser':'echo "runuser $*" >> "$CALLS"\nshift 3\nexec "$@"',
            'chown':'echo "chown $*" >> "$CALLS"',
        }.items():
            path=self.bin/name; path.write_text('#!/bin/sh\n'+code+'\n'); path.chmod(0o755)
        # Provider-free verify is mocked in the shell harness; helper verify tested separately.
        verify=self.bin/'verify'; verify.write_text('#!/bin/sh\necho verify >> "$CALLS"\n[ "${FAIL_VERIFY:-}" != 1 ]\n'); verify.chmod(0o755)
        self.env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],CALLS=str(self.calls),
            SYNTHETIC_HOME=str(self.home),WIRE_FT_SOURCE=str(ROOT),WIRE_FT_PYTHON=sys.executable,
            WIRE_FT_ENV=str(self.envfile),WIRE_FT_BACKUPS=str(self.root/'backups'),
            WIRE_FT_VERIFY_COMMAND=str(verify),SRC_REV='a'*40,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='core:.')

    def run_script(self,**changes):
        result=subprocess.run(['bash',str(SCRIPT)],cwd=ROOT,env=dict(self.env,**changes),capture_output=True,text=True)
        self.assertNotIn('SYNTHETIC_KEY',result.stdout+result.stderr)
        return result

    def test_changes_only_json_field_and_keeps_key_bytes_and_inode(self):
        inode=self.envfile.stat().st_ino
        for _ in range(2):
            result=self.run_script(); self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        new=self.envfile.read_bytes()
        self.assertEqual(new.splitlines(keepends=True)[0],self.key)
        self.assertEqual(new.replace(b',"qwen3-asr-flash-filetrans"',b''),self.original)
        self.assertEqual(self.envfile.stat().st_ino,inode)
        self.assertEqual(self.envfile.stat().st_mode&0o777,0o640)
        calls=self.calls.read_text(); self.assertIn('chown root:assisthub-school',calls)
        self.assertEqual(calls.count('restart assisthub-school.service'),2)
        self.assertNotIn('assisthub-core',calls); self.assertNotIn('hermes-gateway',calls)
        self.assertIn('runuser -u assisthub-school',calls)
        self.assertEqual(len(list((self.root/'backups').glob('*/bailian.env'))),2)

    def test_post_restart_failure_rolls_back_without_rewriting_key(self):
        inode=self.envfile.stat().st_ino
        result=self.run_script(FAIL_ACTIVE='1'); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),self.original); self.assertEqual(self.envfile.stat().st_ino,inode)
        self.assertEqual(self.calls.read_text().count('restart assisthub-school.service'),2)
        self.assertIn('ROLLBACK',result.stdout)

    def test_candidate_failure_rolls_back_before_restart(self):
        result=self.run_script(FAIL_VERIFY='1'); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),self.original)
        self.assertNotIn('restart',self.calls.read_text())

    def test_missing_duplicate_or_unexpected_allowlist_aborts(self):
        for data in (self.key+b'region=cn-beijing\n',self.original+b'allowed_model_ids=[]\n',
                     self.original.replace(b'qwen3-asr-flash',b'unapproved'),
                     self.original.replace(b'region=cn-beijing',b'region=us-east-1')):
            with self.subTest(data=data[-50:]):
                self.envfile.write_bytes(data)
                result=self.run_script(); self.assertNotEqual(result.returncode,0)
                self.assertEqual(self.envfile.read_bytes(),data)

    def test_interrupted_splice_rolls_back_key_range_untouched(self):
        from adapters.multimodal.filetrans_wire import patch_allowlist,restore_allowlist
        from unittest.mock import patch
        backup=self.root/'backup'; backup.write_bytes(self.original)
        real_pwrite=os.pwrite
        writes=[]
        def fail(fd,raw,offset):
            writes.append(offset)
            if len(writes)==2: raise OSError('synthetic partial splice')
            return real_pwrite(fd,raw,offset)
        with patch('adapters.multimodal.filetrans_wire.os.pwrite',side_effect=fail):
            with self.assertRaises(OSError): patch_allowlist(str(self.envfile))
        self.assertEqual(self.envfile.read_bytes()[:len(self.key)],self.key)
        restore_allowlist(str(self.envfile),str(backup))
        self.assertEqual(self.envfile.read_bytes(),self.original)
        self.assertTrue(all(offset>=len(self.key) for offset in writes))

    def test_key_below_allowlist_is_rejected_without_touch(self):
        original=self.original[len(self.key):]+self.key
        self.envfile.write_bytes(original)
        result=self.run_script(); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),original)

    def test_concurrent_config_rewrite_is_preserved(self):
        from adapters.multimodal.filetrans_wire import patch_source
        backup=self.root/'backup-config'; backup.write_bytes(self.config.read_bytes())
        self.config.write_text('{"concurrent":"rewrite"}')
        with self.assertRaises(ValueError):
            patch_source(str(self.config),str(ROOT),sys.executable,str(backup))
        self.assertEqual(self.config.read_text(),'{"concurrent":"rewrite"}')
        self.assertFalse((self.root/'config-patched').exists())

    def test_helper_verifies_tools_and_metadata_without_secret_reader(self):
        from adapters.multimodal.filetrans_wire import verify
        from adapters.multimodal.production import BUDGET_REF,CREDENTIAL_REF,MODELS,CATEGORIES
        from types import SimpleNamespace
        from unittest.mock import patch
        state=self.root/'state'; state.mkdir(mode=0o700)
        projection=self.root/'multimodal-host.json'; projection.write_text(json.dumps({
            'owner':'synthetic','chat':'synthetic','blob_root':str(state),'free_quota_only_confirmed':False})); projection.chmod(0o640)
        env=dict(region='cn-beijing',allowed_model_ids=json.dumps(list(MODELS)),data_policy=json.dumps(list(CATEGORIES)),
                 budget_ref=BUDGET_REF,credential_ref=CREDENTIAL_REF)
        self.envfile.write_bytes(self.key+''.join(k+'='+v+'\n' for k,v in env.items()).encode())
        from adapters.multimodal.wire import entry
        args=SimpleNamespace(env=str(self.envfile),state=str(state),source=str(ROOT),python=sys.executable)
        spec=entry(args); self.config.write_text(json.dumps({'mcp_servers':{'multimodal':spec}}))
        with patch('adapters.multimodal.providers.bailian.BailianClient._credential',side_effect=AssertionError('secret read')):
            verify(str(self.config),str(self.envfile),str(ROOT),sys.executable)

if __name__=='__main__': unittest.main()

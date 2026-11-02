"""Run actual shell/helper from checkout with fake host commands, synthetic files."""
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'deploy/gha/mimi-wire-multimodal.sh'


class WireFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / 'home'; self.home.mkdir()
        self.config = self.home / 'config.yaml'
        self.original = json.dumps({'other':{'preserve':[1,2]}, 'mcp_servers':{'existing':{'enabled':True}}})
        self.config.write_text(self.original); self.config.chmod(0o640)
        self.envfile = self.root / 'providers' / 'bailian.env'; self.envfile.parent.mkdir(mode=0o700)
        self.secret = 'SYNTHETIC_KEY_NEVER_OUTPUT'
        self.envfile.write_text('DASHSCOPE_API_'+'KEY='+self.secret+'\n'); self.envfile.chmod(0o600)
        self.runtime = self.root / 'runtime.json'
        self.runtime.write_text(json.dumps({'owner':'synthetic-owner','chat':'synthetic-chat','secret':'DO_NOT_EXPORT'}))
        self.calls = self.root / 'calls'
        self.bin = self.root / 'bin'; self.bin.mkdir()
        scripts = {
            'systemctl': 'echo "systemctl $*" >> "$CALLS"\nif [ "$1" = show ]; then printf "%s\\n" "$UNIT_SHOW"; exit 0; fi\nif [ "$1" = is-active ] && [ "${FAIL_VERIFY:-}" = 1 ]; then exit 1; fi\n',
            'runuser': r"""echo "runuser $*" >> "$CALLS"
if [ "$2" = hermes ] && [ "$4" = test ]; then [ "${HERMES_CAN_READ:-}" != 1 ]; exit $?; fi
shift 3
if [ "${FAIL_IMPORT:-}" = 1 ]; then
  case "$*" in *" -c "*) exit 9;; esac
fi
if [ "${FAIL_HOST_VERIFY:-}" = 1 ]; then
  case "$*" in *"wire verify"*)
    n=$(awk '/wire verify/ {n++} END {print n+0}' "$CALLS")
    if [ "$n" -ge 2 ]; then exit 9; fi;;
  esac
fi
exec "$@"
""",
            'install': 'echo "install $*" >> "$CALLS"\nexec "$REAL_PYTHON" -c \'import pathlib,sys,os; p=pathlib.Path(sys.argv[-1]); p.mkdir(parents=True,exist_ok=True); p.chmod(int(sys.argv[sys.argv.index("-m")+1],8))\' "$@"\n',
            'chown': 'echo "chown $*" >> "$CALLS"\n',
            'id': 'echo 0\n',
        }
        for name, code in scripts.items():
            path = self.bin / name; path.write_text('#!/bin/sh\n'+code); path.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin)+':'+os.environ['PATH'], CALLS=str(self.calls),
            UNIT_SHOW='User=assisthub-school\nEnvironment=HERMES_HOME=/var/lib/assisthub-school/.hermes/profiles/school',
            REAL_PYTHON=sys.executable, WIRE_MM_PYTHON=sys.executable, WIRE_MM_SOURCE=str(ROOT),
            WIRE_MM_HOME=str(self.home), WIRE_MM_USER=pwd.getpwuid(os.getuid()).pw_name,
            WIRE_MM_ENV=str(self.envfile), WIRE_MM_RUNTIME=str(self.runtime),
            WIRE_MM_STATE=str(self.root / 'state'), WIRE_MM_BACKUPS=str(self.root / 'backups'),
            WIRE_MM_PREFLIGHT_FAKE='PASS existing\nMISSING historical\n', SRC_REV='a'*40,
            PYTHONPATH='core:.', PYTHONDONTWRITEBYTECODE='1')

    def run_script(self, **overrides):
        # Fake only external school preflight; wire/patch/import/tools-list are real.
        preflight = self.bin / 'school-preflight'
        preflight.write_text('#!/bin/sh\nprintf "%s" "$WIRE_MM_PREFLIGHT_FAKE"\n'); preflight.chmod(0o755)
        env = dict(self.env, WIRE_MM_PREFLIGHT_COMMAND=str(preflight)); env.update(overrides)
        result = subprocess.run(['bash',str(SCRIPT)],env=env,cwd=ROOT,text=True,capture_output=True)
        self.assertNotIn(self.secret,result.stdout+result.stderr)
        if self.calls.exists():self.assertNotIn('hermes-gateway',self.calls.read_text())
        return result


class WireTests(WireFixture, unittest.TestCase):
    def test_happy_path_preserves_other_fields_and_permissions(self):
        result = self.run_script(); self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        cfg = json.loads(self.config.read_text()); entry = cfg['mcp_servers']['multimodal']
        self.assertTrue(entry['enabled']); self.assertEqual(cfg['other'],{'preserve':[1,2]})
        self.assertEqual(cfg['mcp_servers']['existing'],{'enabled':True})
        self.assertNotIn('__',json.dumps(entry)); self.assertEqual(self.config.stat().st_mode & 0o777,0o640)
        host = json.loads((self.envfile.parent/'multimodal-host.json').read_text())
        self.assertEqual(host['owner'],'synthetic-owner'); self.assertEqual(host['chat'],'synthetic-chat')
        self.assertNotIn('DO_NOT_EXPORT',json.dumps(host))
        text = self.envfile.read_text(); self.assertNotIn('workspace_id=',text)
        self.assertEqual(self.envfile.stat().st_mode & 0o777,0o640)
        self.assertEqual(self.envfile.parent.stat().st_mode & 0o777,0o750)
        backups = list((self.root/'backups').glob('*/bailian.env'))
        self.assertEqual(len(backups),1); self.assertEqual(backups[0].stat().st_mode & 0o777,0o600)
        calls = self.calls.read_text(); self.assertIn('restart assisthub-school.service',calls)
        self.assertNotIn('assisthub-core.service',calls)
        self.assertNotIn('hermes-gateway',calls)
        self.assertIn('runuser -u hermes -- test ! -r '+str(self.envfile),calls)
        user=self.env['WIRE_MM_USER']
        self.assertIn('chown root:'+user+' '+str(self.envfile),calls)
        self.assertIn('chown root:'+user+' '+str(self.envfile.parent/'multimodal-host.json'),calls)
        self.assertIn('install -d -o '+user+' -g '+user+' -m 0700',calls)
        self.assertEqual((self.root/'state').stat().st_mode&0o777,0o700)
        self.assertEqual((self.envfile.parent/'multimodal-host.json').stat().st_mode&0o777,0o640)
        self.assertIn('runuser -u '+user+' -- env',calls)

    def test_rerun_is_idempotent_and_preserves_key_bytes(self):
        for _ in range(2):
            result = self.run_script(); self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        lines = self.envfile.read_text().splitlines()
        for name in ('region','allowed_model_ids','data_policy','budget_ref','credential_ref','DASHSCOPE_API_KEY'):
            self.assertEqual(sum(s.startswith(name+'=') for s in lines),1)
        self.assertEqual(lines[0],'DASHSCOPE_API_'+'KEY='+self.secret)

    def test_invalid_key_aborts_without_mutations(self):
        for contents in ('region=cn-beijing\n','DASHSCOPE_API_KEY=\n','DASHSCOPE_API_KEY=  \n','DASHSCOPE_API_KEY=\"\"\n',
                         'DASHSCOPE_API_KEY=a\nDASHSCOPE_API_KEY=b\n'):
            self.envfile.write_text(contents)
            result = self.run_script(); self.assertNotEqual(result.returncode,0)
            self.assertEqual(self.config.read_text(),self.original); self.assertEqual(self.envfile.read_text(),contents)
            self.assertEqual(self.envfile.stat().st_mode & 0o777,0o600)
            self.assertFalse((self.root/'state').exists()); self.assertFalse((self.root/'backups').exists())

    def test_verify_failure_restores_both_files_and_permissions(self):
        original_env = self.envfile.read_bytes()
        result = self.run_script(FAIL_VERIFY='1'); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original); self.assertEqual(self.envfile.read_bytes(),original_env)
        self.assertEqual(self.envfile.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.envfile.parent.stat().st_mode & 0o777,0o700)
        self.assertEqual(self.calls.read_text().count('systemctl restart assisthub-school.service'),2)
        self.assertIn('ROLLBACK',result.stdout)

    def test_existing_binding_conflict_aborts_before_changes(self):
        self.envfile.write_text('DASHSCOPE_API_'+'KEY='+self.secret+'\nregion=us-east-1\n')
        old = self.envfile.read_bytes()
        result = self.run_script(); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original); self.assertEqual(self.envfile.read_bytes(),old)


class ExtraWireTests(WireFixture, unittest.TestCase):
    def test_blank_config_owner_or_symlink_aborts_without_key_change(self):
        old=self.envfile.read_bytes()
        target=self.home/'target'; self.config.rename(target); self.config.symlink_to(target)
        result=self.run_script(); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),old)
        self.assertFalse((self.root/'state').exists())

    def test_regression_gate_rejects_new_and_worsened_or_missing_checks(self):
        from adapters.multimodal.wire import regression
        from types import SimpleNamespace
        backup=self.root/'gate'; backup.mkdir()
        (backup/'preflight-before').write_text('PASS mcp.tool_allowlist\nFAIL historical\n')
        for text in ('FAIL mcp.tool_allowlist\nFAIL historical\n',
                     'PASS mcp.tool_allowlist\nFAIL historical\nMISSING new_check\n',
                     'FAIL historical\n',''):
            (backup/'preflight-after').write_text(text)
            with self.assertRaises(ValueError): regression(SimpleNamespace(backup=str(backup)))

    def test_key_without_terminal_newline_is_preserved_on_append(self):
        self.envfile.write_text('DASHSCOPE_API_'+'KEY='+self.secret)
        result=self.run_script(); self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertTrue(self.envfile.read_bytes().startswith(('DASHSCOPE_API_'+'KEY='+self.secret+'\n').encode()))

class ServiceIdentityTests(WireFixture, unittest.TestCase):
    def test_import_failure_aborts_before_backup_and_mutations(self):
        old=self.envfile.read_bytes()
        result=self.run_script(FAIL_IMPORT='1'); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),old); self.assertEqual(self.config.read_text(),self.original)
        self.assertFalse((self.root/'backups').exists()); self.assertFalse((self.root/'state').exists())

    def test_post_restart_host_verify_failure_rolls_back(self):
        old=self.envfile.read_bytes()
        result=self.run_script(FAIL_HOST_VERIFY='1'); self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),old); self.assertEqual(self.config.read_text(),self.original)
        self.assertEqual(self.calls.read_text().count('systemctl restart assisthub-school.service'),2)

    def test_main_hermes_read_access_fails_and_rolls_back(self):
        old=self.envfile.read_bytes()
        result=self.run_script(HERMES_CAN_READ='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.envfile.read_bytes(),old);self.assertEqual(self.config.read_text(),self.original)
        self.assertNotIn('systemctl restart',self.calls.read_text())

    def test_missing_or_ambiguous_unit_target_aborts_without_changes(self):
        for show in ('Environment=HERMES_HOME=/school', 'User=assisthub-school',
                     'User=\nEnvironment=HERMES_HOME=/school',
                     'User=assisthub-school\nEnvironment=HERMES_HOME=',
                     'User=assisthub-school\nUser=other\nEnvironment=HERMES_HOME=/school',
                     'User=assisthub-school\nEnvironment=HERMES_HOME=/school HERMES_HOME=/other',
                     'User=assisthub-school\nEnvironment=HERMES_HOME=/school \"HERMES_HOME=/school\"',
                     'User=assisthub-school\nEnvironment=HERMES_HOME=relative',
                     'User=assisthub-school\nEnvironment=HERMES_HOME=/school\nEnvironment=HERMES_HOME=/other'):
            with self.subTest(show=show):
                old=self.envfile.read_bytes()
                result=self.run_script(UNIT_SHOW=show);self.assertNotEqual(result.returncode,0)
                self.assertEqual(self.envfile.read_bytes(),old);self.assertEqual(self.config.read_text(),self.original)
                self.assertFalse((self.root/'backups').exists());self.assertFalse((self.root/'state').exists())
                self.assertNotIn('systemctl restart',self.calls.read_text())
                self.assertNotIn('hermes-gateway',self.calls.read_text())

    def test_multimodal_first_passes_the_actual_school_allowlist_gate(self):
        from adapters.secretary_school.preflight import RESEARCH_TOOLSETS, school_mcp_allowlist
        sample=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        cfg=json.loads(self.original)
        cfg['mcp_servers']={name:sample['mcp_servers'][name]
                            for name in ('secretary-school','scholar-raw','research-export')}
        cfg['platform_toolsets']={surface:list(RESEARCH_TOOLSETS) for surface in ('feishu','cli')}
        self.assertTrue(school_mcp_allowlist(cfg))
        self.config.write_text(json.dumps(cfg))
        preflight=self.bin/'real-allowlist-preflight'
        preflight.write_text('#!'+sys.executable+'\n'+
            "import json, os, pathlib\nfrom adapters.secretary_school.preflight import school_mcp_allowlist\n"+
            "cfg=json.loads((pathlib.Path(os.environ['WIRE_MM_HOME'])/'config.yaml').read_text())\n"+
            "print(('PASS' if school_mcp_allowlist(cfg) else 'FAIL')+' mcp.tool_allowlist')\n")
        preflight.chmod(0o755)
        result=self.run_script(WIRE_MM_PREFLIGHT_COMMAND=str(preflight))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        after=json.loads(self.config.read_text());self.assertTrue(school_mcp_allowlist(after))
        self.assertEqual(after['platform_toolsets'],
                         {surface:RESEARCH_TOOLSETS+['mcp-multimodal'] for surface in ('feishu','cli')})
        self.assertEqual({name:after['mcp_servers'][name] for name in cfg['mcp_servers']},cfg['mcp_servers'])

    def test_resolved_school_identity_owns_the_isolated_candidate(self):
        # Only the synthetic passwd lookup is mapped to the local fixture uid;
        # all helper/module/import/tools-list code executes from this checkout.
        shim=self.bin/'school-python'
        shim.write_text('#!'+sys.executable+'\n'+"import os, pwd, runpy, sys\nfrom unittest.mock import patch\nreal_getpwnam = pwd.getpwnam\ndef synthetic_user(name):\n    return pwd.getpwuid(os.getuid()) if name == 'assisthub-school' else real_getpwnam(name)\nwith patch('pwd.getpwnam', side_effect=synthetic_user):\n    if sys.argv[1] == '-':\n        sys.argv = sys.argv[1:]\n        exec(compile(sys.stdin.read(), '<synthetic-stdin>', 'exec'), {'__name__':'__main__'})\n    elif sys.argv[1] == '-m':\n        module = sys.argv[2]; sys.argv = sys.argv[2:]\n        runpy.run_module(module, run_name='__main__', alter_sys=True)\n    elif sys.argv[1] == '-c':\n        code = sys.argv[2]; sys.argv = ['-c', *sys.argv[3:]]\n        exec(compile(code, '<synthetic-command>', 'exec'), {'__name__':'__main__'})\n    else:\n        raise SystemExit('unsupported fixture invocation')\n")
        shim.chmod(0o755)
        self.env.pop('WIRE_MM_USER')
        self.config.chmod(0o600)
        result=self.run_script(WIRE_MM_PYTHON=str(shim))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=self.calls.read_text()
        self.assertIn('chown root:assisthub-school '+str(self.envfile),calls)
        self.assertIn('chown root:assisthub-school '+str(self.envfile.parent/'multimodal-host.json'),calls)
        self.assertIn('install -d -o assisthub-school -g assisthub-school -m 0700',calls)
        self.assertEqual(sum('runuser -u assisthub-school --' in row and 'wire verify' in row
                             for row in calls.splitlines()),2)
        self.assertIn('runuser -u hermes -- test ! -r',calls)

    def test_unit_resolution_uses_real_isolated_paths_without_overrides(self):
        probe=self.bin/'python-probe'
        probe.write_text('#!/bin/sh\nif [ "$#" = 2 ]; then exec "$REAL_PYTHON" "$@"; fi\nprintf "%s\\n" "$*" >> "$CALLS"\nexit 9\n')
        probe.chmod(0o755)
        self.env.pop('WIRE_MM_HOME');self.env.pop('WIRE_MM_USER')
        result=self.run_script(WIRE_MM_PYTHON=str(probe));self.assertNotEqual(result.returncode,0)
        calls=self.calls.read_text()
        self.assertIn('show assisthub-school.service -p User -p Environment',calls)
        self.assertIn('/var/lib/assisthub-school/.hermes/profiles/school/config.yaml',calls)
        self.assertIn('assisthub-school',calls);self.assertNotIn('hermes-gateway',calls)
        self.assertFalse((self.root/'backups').exists());self.assertFalse((self.root/'state').exists())

if __name__=='__main__': unittest.main()

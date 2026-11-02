"""Actual checkout Bash/helper with synthetic profile and fake host services."""
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
SCRIPT=ROOT/'deploy/gha/mimi-wire-school-mcp.sh'

class DeployTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.home=self.root/'home';self.home.mkdir()
        (self.home/'plugins/school_ingress').mkdir(parents=True)
        (self.home/'plugins/school_ingress/old').write_text('synthetic old plugin')
        self.config=self.home/'config.yaml'
        self.original=json.dumps({'other':{'keep':[1,2]},'mcp_servers':{},'platform_toolsets':{'feishu':['mcp-secretary-school','web','mcp-scholar-raw','mcp-research-export','delegation'],'cli':['mcp-secretary-school','web','mcp-scholar-raw','mcp-research-export','delegation']}})
        self.config.write_text(self.original);self.config.chmod(0o640)
        self.bin=self.root/'bin';self.bin.mkdir();self.calls=self.root/'calls'
        scripts={
            'id':'echo 0\n',
            'systemctl':'echo "$*" >> "$CALLS"\nif [ "$1" = show ]; then printf "%s\\n" "$UNIT_SHOW"; exit 0; fi\nif [ "$1" = is-active ] && [ "${FAIL_ACTIVE:-}" = 1 ]; then exit 1; fi\n',
            'runuser':'echo "runuser $*" >> "$CALLS"\nshift 3\nif [ "${FAIL_IMPORT:-}" = 1 ]; then exit 9; fi\nexec "$@"\n',
            'chown':'echo "chown $*" >> "$CALLS"\n',
            'install':'exec "$REAL_PYTHON" -c \'import pathlib,sys; p=pathlib.Path(sys.argv[-1]); p.mkdir(parents=True,exist_ok=True); p.chmod(int(sys.argv[sys.argv.index("-m")+1],8))\' "$@"\n',
            'preflight':'''if [ "$WIRE_SCHOOL_PHASE" = after ] && [ "${FAIL_REGRESSION:-}" = 1 ]; then
 echo 'FAIL mcp.tool_allowlist'
else
 echo 'PASS mcp.tool_allowlist'
fi
echo 'PASS plugins.school_ingress_mount'
echo 'MISSING historical'
''',
            'verify':'''echo verify >> "$CALLS"
if [ "${FAIL_VERIFY:-}" = 1 ]; then
 n=$(awk '/^verify$/ {n++} END {print n+0}' "$CALLS")
 if [ "$n" -ge 2 ]; then exit 1; fi
fi
''',
        }
        for name,code in scripts.items():
            path=self.bin/name;path.write_text('#!/bin/sh\n'+code);path.chmod(0o755)
        self.env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],CALLS=str(self.calls),REAL_PYTHON=sys.executable,
            UNIT_SHOW='User=assisthub-school\nEnvironment=HERMES_HOME=/var/lib/assisthub-school/.hermes/profiles/school',WIRE_SCHOOL_PYTHON=sys.executable,WIRE_SCHOOL_SOURCE=str(ROOT),WIRE_SCHOOL_HOME=str(self.home),
            WIRE_SCHOOL_USER=pwd.getpwuid(os.getuid()).pw_name,WIRE_SCHOOL_BACKUPS=str(self.root/'backups'),
            WIRE_SCHOOL_PREFLIGHT_COMMAND=str(self.bin/'preflight'),WIRE_SCHOOL_VERIFY_COMMAND=str(self.bin/'verify'),
            SRC_REV='a'*40,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='core:.')

    def run_script(self,**extra):
        result=subprocess.run(['bash',str(SCRIPT)],env=dict(self.env,**extra),cwd=ROOT,text=True,capture_output=True)
        if self.calls.exists():self.assertNotIn('hermes-gateway',self.calls.read_text())
        return result

    def test_patch_idempotent_exact_entry_owner_mode_and_other_fields(self):
        owner=self.config.stat().st_uid
        for _ in range(2):
            result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        cfg=json.loads(self.config.read_text())
        self.assertNotIn('moodle-core',cfg['mcp_servers']);self.assertEqual(cfg['other'],{'keep':[1,2]})
        self.assertNotIn('multimodal',cfg['mcp_servers'])
        self.assertEqual(self.config.stat().st_mode&0o777,0o640);self.assertEqual(self.config.stat().st_uid,owner)
        self.assertEqual(cfg['platform_toolsets']['cli'],json.loads(self.original)['platform_toolsets']['cli'])
        self.assertTrue((self.home/'plugins/school_ingress/__init__.py').exists())
        self.assertNotIn('assisthub-core',self.calls.read_text())
        self.assertNotIn('hermes-gateway',self.calls.read_text())

    def test_atomic_write_truncates_shorter_serialization_and_preserves_xattrs(self):
        self.config.write_text(' '*10000+self.original)
        attribute='com.assisthub.i0' if sys.platform=='darwin' else 'user.assisthub_i0'
        if hasattr(os,'setxattr'): os.setxattr(self.config,attribute,b'synthetic-acl-metadata')
        else: subprocess.run(['/usr/bin/xattr','-w',attribute,'synthetic-acl-metadata',str(self.config)],check=True,capture_output=True)
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertNotIn('moodle-core',json.loads(self.config.read_text())['mcp_servers'])
        value=os.getxattr(self.config,attribute) if hasattr(os,'getxattr') else subprocess.check_output(['/usr/bin/xattr','-p',attribute,str(self.config)]).rstrip(b'\n')
        self.assertEqual(value,b'synthetic-acl-metadata')

    def test_yaml_profile_preserves_values_and_updates_only_owned_fields(self):
        import yaml
        cfg=json.loads(self.original);cfg['other']['literal']='synthetic: value\nsecond line'
        self.config.write_text(yaml.safe_dump(cfg))
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        after=yaml.safe_load(self.config.read_text())
        self.assertEqual(after['other'],cfg['other'])
        self.assertNotIn('moodle-core',after['mcp_servers'])

    def test_verify_failure_rolls_back_config_and_plugin(self):
        result=self.run_script(FAIL_VERIFY='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)
        self.assertEqual((self.home/'plugins/school_ingress/old').read_text(),'synthetic old plugin')
        self.assertEqual(self.calls.read_text().count('restart assisthub-school.service'),2)

    def test_regression_rejects_without_restart_and_restores(self):
        result=self.run_script(FAIL_REGRESSION='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)
        self.assertNotIn('restart',self.calls.read_text())

    def test_unreadable_candidate_fails_before_mutation(self):
        result=self.run_script(FAIL_IMPORT='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)
        self.assertTrue((self.home/'plugins/school_ingress/old').exists())
        self.assertNotIn('restart',self.calls.read_text())

    def test_symlink_config_rejected(self):
        target=self.home/'real';self.config.rename(target);self.config.symlink_to(target)
        result=self.run_script();self.assertNotEqual(result.returncode,0)
        self.assertEqual(target.read_text(),self.original);self.assertNotIn('restart',self.calls.read_text())

    def test_arbitrary_toolset_and_conflicting_entry_rejected(self):
        for change in ('toolset','legacy_toolset'):
            cfg=json.loads(self.original)
            if change=='toolset':cfg['platform_toolsets']['cli'].append('terminal')
            else:cfg['platform_toolsets']['cli'].append('mcp-moodle-core')
            self.config.write_text(json.dumps(cfg));old=self.config.read_bytes()
            result=self.run_script();self.assertNotEqual(result.returncode,0)
            self.assertEqual(self.config.read_bytes(),old);self.assertNotIn('restart',self.calls.read_text())

    def test_config_rewrite_after_backup_is_preserved(self):
        script=self.bin/'preflight'
        script.write_text('#!/bin/sh\nif [ "$WIRE_SCHOOL_PHASE" = before ]; then echo \'{"rewritten":true}\' > "$WIRE_SCHOOL_HOME/config.yaml"; fi\necho "PASS mcp.tool_allowlist"\necho "PASS plugins.school_ingress_mount"\n')
        result=self.run_script();self.assertNotEqual(result.returncode,0)
        self.assertEqual(json.loads(self.config.read_text()),{'rewritten':True})
        self.assertTrue((self.home/'plugins/school_ingress/old').exists())

    def test_missing_regression_result_rejected(self):
        script=self.bin/'preflight'
        script.write_text('#!/bin/sh\necho "PASS mcp.tool_allowlist"\nif [ "$WIRE_SCHOOL_PHASE" = before ]; then echo "PASS plugins.school_ingress_mount"; fi\n')
        result=self.run_script();self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)

    def test_enabled_multimodal_only_gets_matching_toolset_no_duplicate_entry(self):
        cfg=json.loads(self.original)
        sample=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())['mcp_servers']['multimodal']
        cfg['mcp_servers']['multimodal']=dict(sample,enabled=True)
        self.config.write_text(json.dumps(cfg))
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        after=json.loads(self.config.read_text());self.assertEqual(after['mcp_servers']['multimodal'],cfg['mcp_servers']['multimodal'])
        self.assertEqual(after['platform_toolsets']['cli'],json.loads(self.original)['platform_toolsets']['cli']+['mcp-multimodal'])

    def test_legacy_moodle_entry_is_removed_without_running_it(self):
        cfg=json.loads(self.original);cfg['mcp_servers']['moodle-core']={'command':'/never-run'}
        self.config.write_text(json.dumps(cfg))
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertNotIn('moodle-core',json.loads(self.config.read_text())['mcp_servers'])

    def test_disabled_multimodal_does_not_gain_toolset(self):
        cfg=json.loads(self.original);cfg['mcp_servers']['multimodal']={'enabled':False}
        for surface in ('feishu','cli'):cfg['platform_toolsets'][surface].append('mcp-multimodal')
        self.config.write_text(json.dumps(cfg))
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        after=json.loads(self.config.read_text())
        self.assertEqual(after['mcp_servers']['multimodal'],{'enabled':False})
        self.assertEqual(after['platform_toolsets'],json.loads(self.original)['platform_toolsets'])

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
                result=self.run_script(UNIT_SHOW=show);self.assertNotEqual(result.returncode,0)
                self.assertEqual(self.config.read_text(),self.original)
                self.assertTrue((self.home/'plugins/school_ingress/old').exists())
                self.assertFalse((self.root/'backups').exists())
                self.assertNotIn('restart',self.calls.read_text())
                self.assertNotIn('hermes-gateway',self.calls.read_text())

    def test_resolved_school_identity_owns_the_isolated_candidate(self):
        # Only the synthetic passwd lookup is mapped to the local fixture uid;
        # all helper/module/import/tools-list code executes from this checkout.
        shim=self.bin/'school-python'
        shim.write_text('#!'+sys.executable+'\n'+"import os, pwd, runpy, sys\nfrom unittest.mock import patch\nreal_getpwnam = pwd.getpwnam\ndef synthetic_user(name):\n    return pwd.getpwuid(os.getuid()) if name == 'assisthub-school' else real_getpwnam(name)\nwith patch('pwd.getpwnam', side_effect=synthetic_user):\n    if sys.argv[1] == '-':\n        sys.argv = sys.argv[1:]\n        exec(compile(sys.stdin.read(), '<synthetic-stdin>', 'exec'), {'__name__':'__main__'})\n    elif sys.argv[1] == '-m':\n        module = sys.argv[2]; sys.argv = sys.argv[2:]\n        runpy.run_module(module, run_name='__main__', alter_sys=True)\n    elif sys.argv[1] == '-c':\n        code = sys.argv[2]; sys.argv = ['-c', *sys.argv[3:]]\n        exec(compile(code, '<synthetic-command>', 'exec'), {'__name__':'__main__'})\n    else:\n        raise SystemExit('unsupported fixture invocation')\n")
        shim.chmod(0o755)
        self.env.pop('WIRE_SCHOOL_USER')
        self.config.chmod(0o600)
        result=self.run_script(WIRE_SCHOOL_PYTHON=str(shim))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=self.calls.read_text()
        self.assertIn('chown -R assisthub-school:assisthub-school ',calls)
        self.assertIn('runuser -u assisthub-school --',calls)
        self.assertEqual(self.config.stat().st_mode&0o777,0o600)

    def test_unit_resolution_uses_real_isolated_paths_without_overrides(self):
        # Execute the actual resolver, intercept the later helper before it can
        # read a production path. The fixture contains no implementation copy.
        probe=self.bin/'python-probe'
        probe.write_text('#!/bin/sh\nif [ "$#" = 2 ]; then exec "$REAL_PYTHON" "$@"; fi\nprintf "%s\\n" "$*" >> "$CALLS"\nexit 9\n')
        probe.chmod(0o755)
        self.env.pop('WIRE_SCHOOL_HOME');self.env.pop('WIRE_SCHOOL_USER')
        result=self.run_script(WIRE_SCHOOL_PYTHON=str(probe));self.assertNotEqual(result.returncode,0)
        calls=self.calls.read_text()
        self.assertIn('show assisthub-school.service -p User -p Environment',calls)
        self.assertIn('/var/lib/assisthub-school/.hermes/profiles/school',calls)
        self.assertIn('assisthub-school',calls);self.assertNotIn('hermes-gateway',calls)
        self.assertFalse((self.root/'backups').exists())


class HelperTests(DeployTests):
    def helper_code(self,phase):
        # Execute the reviewed checkout's embedded helper in memory, never copy
        # implementation to a temporary directory or bypass its imports.
        from unittest.mock import patch
        code=SCRIPT.read_text().split("<<'PY'\n",1)[1].split('\nPY\n',1)[0]
        with patch.object(sys,'argv',['-',phase,str(self.home),str(self.root/'backups'),pwd.getpwuid(os.getuid()).pw_name]):
            exec(compile(code,str(SCRIPT)+'::helper','exec'),{'__name__':'__main__'})

    def test_verify_checks_toolset_without_any_core_proxy(self):
        from unittest.mock import patch
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        with patch('subprocess.run') as run:
            self.helper_code('verify')
            run.assert_not_called()
        cfg=json.loads(self.config.read_text());cfg['platform_toolsets']['cli'].append('mcp-moodle-core')
        self.config.write_text(json.dumps(cfg))
        with self.assertRaises(SystemExit):self.helper_code('verify')

    def test_deploy_order_and_downtime_are_documented(self):
        doc=(ROOT/'adapters/moodle_gateway/WIRE-MG.md').read_text()
        section=doc.split('## WIRE-I0 deployment order',1)
        self.assertEqual(len(section),2)
        order=section[1]
        scripts=['mimi-wire-moodle-session.sh','mimi-wire-moodle-core.sh','mimi-wire-multimodal.sh','mimi-wire-school-mcp.sh']
        positions=[order.index(s) for s in scripts]
        self.assertEqual(positions,sorted(positions))
        self.assertIn('5–30',order);self.assertIn('30–90',order);self.assertIn('10–60',order)

# Only run new helper assertions, not inherited shell tests twice.
for _name in dir(DeployTests):
    if _name.startswith('test_'):setattr(HelperTests,_name,None)

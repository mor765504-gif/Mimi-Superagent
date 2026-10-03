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
            'systemctl':'echo "$*" >> "$CALLS"\nif [ "$1" = is-active ] && [ "${FAIL_ACTIVE:-}" = 1 ]; then exit 1; fi\n',
            'runuser':'shift 3\nif [ "${FAIL_IMPORT:-}" = 1 ]; then exit 9; fi\nexec "$@"\n',
            'chown':'exit 0\n',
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
            WIRE_SCHOOL_PYTHON=sys.executable,WIRE_SCHOOL_SOURCE=str(ROOT),WIRE_SCHOOL_HOME=str(self.home),
            WIRE_SCHOOL_USER=pwd.getpwuid(os.getuid()).pw_name,WIRE_SCHOOL_BACKUPS=str(self.root/'backups'),
            WIRE_SCHOOL_PREFLIGHT_COMMAND=str(self.bin/'preflight'),WIRE_SCHOOL_VERIFY_COMMAND=str(self.bin/'verify'),
            SRC_REV='a'*40,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='core:.')

    def run_script(self,**extra):
        return subprocess.run(['bash',str(SCRIPT)],env=dict(self.env,**extra),cwd=ROOT,text=True,capture_output=True)

    def test_patch_idempotent_exact_entry_owner_mode_and_other_fields(self):
        owner=self.config.stat().st_uid
        for _ in range(2):
            result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        cfg=json.loads(self.config.read_text());entry=cfg['mcp_servers']['moodle-core']
        sample=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())['mcp_servers']['moodle-core']
        self.assertEqual(entry,dict(sample,enabled=True));self.assertEqual(cfg['other'],{'keep':[1,2]})
        self.assertNotIn('multimodal',cfg['mcp_servers'])
        self.assertEqual(self.config.stat().st_mode&0o777,0o640);self.assertEqual(self.config.stat().st_uid,owner)
        self.assertEqual(cfg['platform_toolsets']['cli'].count('mcp-moodle-core'),1)
        self.assertEqual(cfg['platform_toolsets']['cli'][-2:],['mcp-multimodal','mcp-moodle-core'])
        self.assertTrue((self.home/'plugins/school_ingress/__init__.py').exists())
        self.assertNotIn('assisthub-core',self.calls.read_text())

    def test_atomic_write_truncates_shorter_serialization_and_preserves_xattrs(self):
        self.config.write_text(' '*10000+self.original)
        attribute='com.assisthub.i0' if sys.platform=='darwin' else 'user.assisthub_i0'
        if hasattr(os,'setxattr'): os.setxattr(self.config,attribute,b'synthetic-acl-metadata')
        else: subprocess.run(['/usr/bin/xattr','-w',attribute,'synthetic-acl-metadata',str(self.config)],check=True,capture_output=True)
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertTrue(json.loads(self.config.read_text())['mcp_servers']['moodle-core']['enabled'])
        value=os.getxattr(self.config,attribute) if hasattr(os,'getxattr') else subprocess.check_output(['/usr/bin/xattr','-p',attribute,str(self.config)]).rstrip(b'\n')
        self.assertEqual(value,b'synthetic-acl-metadata')

    def test_yaml_profile_preserves_values_and_updates_only_owned_fields(self):
        import yaml
        cfg=json.loads(self.original);cfg['other']['literal']='synthetic: value\nsecond line'
        self.config.write_text(yaml.safe_dump(cfg))
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        after=yaml.safe_load(self.config.read_text())
        self.assertEqual(after['other'],cfg['other'])
        self.assertTrue(after['mcp_servers']['moodle-core']['enabled'])

    def test_verify_failure_rolls_back_config_and_plugin(self):
        result=self.run_script(FAIL_VERIFY='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)
        self.assertEqual((self.home/'plugins/school_ingress/old').read_text(),'synthetic old plugin')
        self.assertEqual(self.calls.read_text().count('restart hermes-gateway-7944f2ae.service'),2)

    def test_regression_rejects_without_restart_and_restores(self):
        result=self.run_script(FAIL_REGRESSION='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)
        self.assertFalse(self.calls.exists())

    def test_unreadable_candidate_fails_before_mutation(self):
        result=self.run_script(FAIL_IMPORT='1');self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_text(),self.original)
        self.assertTrue((self.home/'plugins/school_ingress/old').exists())
        self.assertFalse(self.calls.exists())

    def test_symlink_config_rejected(self):
        target=self.home/'real';self.config.rename(target);self.config.symlink_to(target)
        result=self.run_script();self.assertNotEqual(result.returncode,0)
        self.assertEqual(target.read_text(),self.original);self.assertFalse(self.calls.exists())

    def test_arbitrary_toolset_and_conflicting_entry_rejected(self):
        for change in ('toolset','entry'):
            cfg=json.loads(self.original)
            if change=='toolset':cfg['platform_toolsets']['cli'].append('terminal')
            else:cfg['mcp_servers']['moodle-core']={'enabled':False,'command':'/evil'}
            self.config.write_text(json.dumps(cfg));old=self.config.read_bytes()
            result=self.run_script();self.assertNotEqual(result.returncode,0)
            self.assertEqual(self.config.read_bytes(),old);self.assertFalse(self.calls.exists())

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
        self.assertEqual(after['platform_toolsets']['cli'][-2:],['mcp-multimodal','mcp-moodle-core'])

class HelperTests(DeployTests):
    def helper_code(self,phase):
        # Execute the reviewed checkout's embedded helper in memory, never copy
        # implementation to a temporary directory or bypass its imports.
        from unittest.mock import patch
        code=SCRIPT.read_text().split("<<'PY'\n",1)[1].split('\nPY\n',1)[0]
        with patch.object(sys,'argv',['-',phase,str(self.home),str(self.root/'backups'),pwd.getpwuid(os.getuid()).pw_name]):
            exec(compile(code,str(SCRIPT)+'::helper','exec'),{'__name__':'__main__'})

    def test_verify_checks_real_proxy_command_and_configured_core_listing(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from assisthub_core.tools.mcp_server import TOOL_SPECS
        result=self.run_script();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        replies=[{'id':1,'result':{}},{'id':2,'result':{'tools':TOOL_SPECS}}]
        proc=SimpleNamespace(returncode=0,stdout='\n'.join(json.dumps(r) for r in replies))
        with patch('subprocess.run',return_value=proc) as run:
            self.helper_code('verify')
            args,kwargs=run.call_args
            self.assertEqual(args[0],['/opt/assisthub-school/venv/bin/python','-B','-m','adapters.moodle_gateway.core_mcp'])
            self.assertEqual(kwargs['env']['ASSISTHUB_CORE_SOCKET'],'/run/assisthub-core/core.sock')
            self.assertEqual(kwargs['timeout'],180)
        proc.stdout=json.dumps({'id':2,'result':{'tools':[]}})
        with patch('subprocess.run',return_value=proc),self.assertRaises(SystemExit):self.helper_code('verify')

    def test_deploy_order_and_downtime_are_documented(self):
        doc=(ROOT/'adapters/moodle_gateway/WIRE-MG.md').read_text()
        section=doc.split('## WIRE-I0 deployment order',1)
        self.assertEqual(len(section),2)
        order=section[1]
        scripts=['mimi-wire-moodle-session.sh','mimi-wire-moodle-core.sh','mimi-wire-school-mcp.sh','mimi-wire-multimodal.sh']
        positions=[order.index(s) for s in scripts]
        self.assertEqual(positions,sorted(positions))
        self.assertIn('5–30',order);self.assertIn('30–90',order);self.assertIn('10–60',order)

# Only run new helper assertions, not inherited shell tests twice.
for _name in dir(DeployTests):
    if _name.startswith('test_'):setattr(HelperTests,_name,None)

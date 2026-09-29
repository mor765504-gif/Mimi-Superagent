import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[3]


class ProfileTests(unittest.TestCase):
    def test_native_slash_policy_from_final_sample(self):
        source=os.environ.get('HERMES_SOURCE_ROOT')
        if not source: self.skipTest('HERMES_SOURCE_ROOT not provided; native slash policy not checked')
        spec=importlib.util.spec_from_file_location('p5_native_slash_access',Path(source)/'gateway/slash_access.py')
        native=importlib.util.module_from_spec(spec);sys.modules[spec.name]=native;spec.loader.exec_module(native)
        # JSON is a strict YAML subset; no dependency download needed to load sample.
        config=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        extra=config['platforms']['feishu']['extra']
        for scope in ('dm','group'):
            policy=native.policy_from_extra(extra,scope)
            self.assertTrue(policy.enabled)
            self.assertFalse(policy.is_admin('real-school-owner'))
            for command in ('learn','refine','skills','reload-skills','terminal','curator'):
                self.assertFalse(policy.can_run('real-school-owner',command),command)
            for command in ('help','whoami','new','stop'):
                self.assertTrue(policy.can_run('real-school-owner',command),command)

    def test_cli_fails_closed_without_worker_socket(self):
        import subprocess
        env = dict(os.environ)
        env.pop('ASSISTHUB_CORE_SOCKET', None)
        result=subprocess.run([sys.executable,'-m','adapters.secretary_school.mcp_server'],capture_output=True,text=True,env=env)
        self.assertEqual(result.returncode,78)
        self.assertEqual(result.stdout,'')
        self.assertIn('ASSISTHUB_CORE_SOCKET is required',result.stderr)

if __name__=='__main__': unittest.main()

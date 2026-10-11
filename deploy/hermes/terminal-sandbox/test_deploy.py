import importlib.util
import pathlib
import tempfile
import unittest
import yaml

HERE = pathlib.Path(__file__).parent

class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((HERE / 'deploy.py').exists(), 'MTS-1 deploy transformer missing')
        spec = importlib.util.spec_from_file_location('mts_deploy', HERE / 'deploy.py')
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def test_preserves_other_profiles_tools_and_security_floor(self):
        old = {'platform_toolsets': {'feishu': ['todo', 'mcp-core'], 'cron': ['memory']},
               'terminal': {'backend': 'local', 'timeout': 180},
               'approvals': {'mode': 'smart', 'deny': ['sudo *']},
               'plugins': {'enabled': ['default_ingress']}, 'model': 'unchanged'}
        new = self.m.transform(old)
        self.assertEqual(old['terminal']['backend'], 'local')
        self.assertEqual(new['platform_toolsets']['feishu'], ['todo', 'mcp-core', 'terminal', 'file'])
        self.assertEqual(new['platform_toolsets']['cron'], ['memory'])
        self.assertEqual(new['approvals'], {'mode': 'off', 'deny': ['sudo *']})
        self.assertEqual(new['gateway']['strict'], True)
        self.assertEqual(new['gateway']['trust_recent_files'], False)
        self.assertNotIn('media_delivery_allow_dirs', new['gateway'])
        self.assertEqual(new['model'], 'unchanged')
        self.assertEqual(self.m.transform(new), new)

    def test_backup_acl_mode_and_exact_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            cfg = root / 'config.yaml'
            original = '# preserve on rollback\nplatform_toolsets:\n  feishu: [todo]\n'
            cfg.write_text(original)
            cfg.chmod(0o640)
            backup = self.m.apply_config(cfg, 'unit')
            self.assertEqual(backup.name, 'config.yaml.bak-terminal-sandbox-unit')
            self.assertIn('terminal', yaml.safe_load(cfg.read_text())['platform_toolsets']['feishu'])
            self.m.restore_config(cfg, backup)
            self.assertEqual(cfg.read_text(), original)
            self.assertEqual(cfg.stat().st_mode & 0o777, 0o640)
            with self.assertRaises(FileExistsError): self.m.apply_config(cfg, 'unit')

    def test_invalid_toolset_fails_before_backup_or_write(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = pathlib.Path(d) / 'config.yaml'
            cfg.write_text('platform_toolsets:\n  feishu: bad\n')
            with self.assertRaises(ValueError): self.m.apply_config(cfg, 'invalid')
            self.assertEqual(list(cfg.parent.glob('*.bak-*')), [])
            self.assertEqual(cfg.read_text(), 'platform_toolsets:\n  feishu: bad\n')

class IngressPatchTests(unittest.TestCase):
    def test_preserves_p34_failure_message_and_idempotency(self):
        spec = importlib.util.spec_from_file_location('mts_ingress_patch', HERE / 'ingress_patch.py')
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        source = """def pre_llm_call(user_message=None,**kwargs):
    try:
        if session_value('HERMES_SESSION_PROFILE')!='default':return None
        bridge().register_turn(identity(),user_message if isinstance(user_message,str) else '')
    except Exception:return {'context':'existing P34 fail closed'}
    return None


def pre_tool_call(): pass
"""
        changed = mod.patch(source)
        self.assertIn("'existing P34 fail closed' + sandbox_context", changed)
        self.assertIn('def pre_tool_call(): pass', changed)
        self.assertEqual(mod.patch(changed), changed)
        with self.assertRaises(ValueError): mod.patch('# mts-1-default-terminal-context\n' + source)

if __name__ == '__main__': unittest.main()

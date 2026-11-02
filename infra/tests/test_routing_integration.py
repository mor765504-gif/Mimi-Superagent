"""Verify offline snapshot installation and fail-closed publication."""
import json
import os
from pathlib import Path
import subprocess
import sys
from infra_validation import EXTENSIONS
from test_maintenance import OfflineCase, SCRIPTS, ROOT


class RoutingIntegrationTests(OfflineCase):
    def stage_install(self):
        stage = self.base / 'stage'
        result = subprocess.run(['bash', str(SCRIPTS / 'install.sh'), '--destdir', str(stage)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return stage / 'usr/local/lib/runcaihub'

    def installed_publish(self, lib):
        env = dict(self.env)
        env.pop('PYTHONPATH', None)
        return subprocess.run([sys.executable, str(lib / 'subs.py'), '--credentials', str(self.cred),
                               '--config', str(self.cfg), '--directory', str(self.subs),
                               '--owner', str(os.getuid()), '--group', str(os.getgid())],
                              cwd=self.base, env=env, capture_output=True, text=True)

    def test_staged_installed_generator_uses_bundled_rules_without_repository_imports(self):
        lib = self.stage_install()
        self.assertTrue((lib / 'routing_policy.py').is_file())
        # Installation must keep the author's exact snapshot/provenance/license bytes.
        rules = lib / 'data/rules'
        for filename in ('gfw.list', 'gfw.metadata.json', 'LICENCE-ACL4SSR'):
            self.assertEqual((rules / filename).read_bytes(), (ROOT / 'data' / filename).read_bytes())
        env = dict(self.env)
        env['PYTHONPATH'] = str(lib)
        loaded = subprocess.run([sys.executable, '-c',
            "import hashlib,pathlib,routing_policy,sys; p=pathlib.Path(sys.argv[1]); "
            "rules=routing_policy.load_gfw_snapshot(p); "
            "assert hashlib.sha256(p.read_bytes()).hexdigest()==routing_policy.GFW_SHA256; "
            "print(len(rules))", str(rules / 'gfw.list')],
            cwd=self.base, env=env, capture_output=True, text=True)
        self.assertEqual(loaded.returncode, 0, loaded.stderr)
        self.assertEqual(loaded.stdout.strip(), '6986')
        result = self.installed_publish(lib)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(self.subs.iterdir())), 2 * len(EXTENSIONS))
        config = json.loads((self.subs / 'DUMMY_SUB_TAG_1.yaml').read_text())
        self.assertEqual(len(config['rules']), 7023)
        self.assertIn('DOMAIN-SUFFIX,claude.com,AI', config['rules'])
        self.assertNotIn('rule-providers', config)

    def test_corrupt_or_missing_installed_snapshot_keeps_all_old_files(self):
        lib = self.stage_install()
        path = lib / 'data/rules/gfw.list'
        self.assertTrue(path.is_file(), 'snapshot must be installed')
        self.assertEqual(self.installed_publish(lib).returncode, 0)
        old = {p.name: p.read_bytes() for p in self.subs.iterdir()}
        path.write_bytes(b'DOMAIN,example.invalid\n')
        self.assertNotEqual(self.installed_publish(lib).returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.subs.iterdir()}, old)
        path.unlink()
        self.assertNotEqual(self.installed_publish(lib).returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.subs.iterdir()}, old)

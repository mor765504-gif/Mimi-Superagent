"""Freeze the explicitly tested baseline's policy; never use real credentials.

Ruby/Psych is optional for the one YAML semantic comparison; all other tests
need Python and an OpenSSL with X25519 DER support. A missing parser is reported as a skipped check.
"""
import json
import shutil
import subprocess
import sys
from test_maintenance import OfflineCase, ROOT, dummy_cred, dummy_config
from test_safety import module

BASELINE = '90f359c86d5d24aa287a88447c8795cf3c5b4dc8'


class PolicyTests(OfflineCase):
    def original_outputs(self):
        source = subprocess.check_output(['git', 'show', BASELINE + ':scripts/subs.py'], cwd=ROOT, text=True)
        for old, new in (('/root/.runcaihub-cred.json', str(self.cred)),
                         ('/etc/sing-box/config.json', str(self.cfg)),
                         ('/srv/runcaihub-subscriptions', str(self.subs))):
            source = source.replace(old, new)
        source = source.replace('pwd.getpwnam("caddy")', 'pwd.getpwuid(os.getuid())')
        script = self.base / 'baseline-subs.py'
        script.write_text(source)
        subprocess.run([sys.executable, str(script)], env=self.env, capture_output=True, check=True)
        return {p.name: p.read_text() for p in self.subs.iterdir()}

    def test_shadowrocket_and_uri_output_unchanged(self):
        old = self.original_outputs()
        new = module('subs').render(dummy_cred(), dummy_config())
        for name in new:
            if not name.endswith('.yaml'):
                self.assertEqual(new[name], old[name], name)

    def test_yaml_policy_semantically_unchanged(self):
        ruby = shutil.which('ruby')
        if not ruby:
            self.skipTest('Ruby/Psych absent; native YAML semantic check pending')
        old = self.original_outputs()
        new = module('subs').render(dummy_cred(), dummy_config())
        for name in new:
            if name.endswith('.yaml'):
                parsed = subprocess.run([ruby, '-rjson', '-ryaml', '-e', 'puts JSON.generate(YAML.safe_load(STDIN.read))'],
                                        input=old[name], text=True, capture_output=True, check=True)
                self.assertEqual(json.loads(new[name]), json.loads(parsed.stdout), name)

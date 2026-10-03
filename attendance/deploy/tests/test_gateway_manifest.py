"""Inspect build/copy manifests without Docker, ssh or network."""
from pathlib import Path
import re
import unittest

ROOT=Path(__file__).resolve().parents[3]


class GatewayManifestTests(unittest.TestCase):
    def test_docker_copies_calendar_and_gateway_and_removes_test_files(self):
        source=(ROOT/'attendance/moodle/Dockerfile').read_text()
        self.assertRegex(source,r'COPY[^\n]*calendar\.mjs')
        self.assertRegex(source,r'COPY[^\n]*gateway/[^\n]*/app/gateway/')
        self.assertIn('COPY --from=gateway-runtime /app/gateway/ ./gateway/',source)
        self.assertIn('-type d -exec chmod 0755',source)
        self.assertIn('-type f -exec chmod 0444',source)
        self.assertIn('rm -rf /app/gateway/tests',source)
        self.assertIn("-name '._*'",source)
        self.assertNotIn('fixtures/calendar',source)

    def test_deploy_enumerates_only_runtime_gateway_modules(self):
        source=(ROOT/'attendance/deploy/deploy.sh').read_text()
        loop=re.search(r'for f in ([^;]+); do cp /opt/assisthub/attendance/current/moodle/',source)
        self.assertIsNotNone(loop)
        files=loop[1].split()
        expected=['package.json','entrypoint.sh','assignment_titles.mjs','calendar.mjs']
        expected += [str(p.relative_to(ROOT/'attendance/moodle')) for p in (ROOT/'attendance/moodle/gateway').glob('*.mjs')]
        for name in expected:self.assertIn(name,files)
        self.assertFalse(any('tests/' in f or '._' in f or 'fixtures/' in f for f in files))
        self.assertIn('mkdir -p gateway',source)
        self.assertIn('"',source)

    def test_config_examples_disabled_and_env_names_without_values(self):
        import yaml
        import json
        school=json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        server=school['mcp_servers']['moodle_gateway']
        self.assertIs(server['enabled'],False)
        self.assertEqual(server['args'],['-m','adapters.moodle_gateway.ports'])
        sample=(ROOT/'deploy/systemd/moodle-gateway.env.example').read_text()
        for name in ('MOODLE_GATEWAY_BASE_URL','MOODLE_GATEWAY_AUTH_STATE_REF',
                     'ASSISTHUB_MATERIAL_STAGING_DIR','ASSISTHUB_MATERIAL_MAX_BYTES'):
            self.assertIn('# '+name,sample)
            self.assertNotRegex(sample,rf'(?m)^{name}=.+')
        bailian=(ROOT/'deploy/systemd/bailian.env.example').read_text()
        self.assertIn('DASHSCOPE_API_KEY',bailian);self.assertIn('region',bailian)
        self.assertIn('/etc/assisthub-providers/bailian.env',bailian)
        self.assertNotRegex(bailian,r'(?m)^DASHSCOPE_API_KEY=.+')

"""Finite artifact and actual offline installed lifecycle, with private fixtures."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from deploy.mimi_cli.config import safe_path
from deploy.mimi_cli.payload import CLI_FILES, DISTRIBUTION_FILES, PLUGIN_FILES, payload

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO/'.github/scripts/check_public_extract.py'
spec = importlib.util.spec_from_file_location('public_extract_check', SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
PATHS = tuple(DISTRIBUTION_FILES) + tuple('deploy/mimi_cli/'+n for n in CLI_FILES) + tuple(
    'deploy/hermes/plugins/mimi_memory/'+n for n in PLUGIN_FILES)


class PublicExtractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='public-extract-')
        self.addCleanup(temp.cleanup)
        # Resolve only our newly-created fixture directory (Darwin /var alias).
        self.base = safe_path(Path(temp.name).resolve())
        self.destination = self.base/'artifact'

    def source_fixture(self):
        source = self.base/'source'
        source.mkdir(mode=0o700)
        for name in PATHS:
            target = source/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO/name, target)
        return source

    def test_exact_payload_source_layout_and_generated_plugin_mapping(self):
        expected_lark = (
            'adapters/lark_status/__init__.py',
            'adapters/lark_status/__main__.py',
            'adapters/lark_status/cli.py',
            'adapters/lark_status/state.py',
            'adapters/lark_status/lark.py',
            'adapters/lark_status/brief.py',
            'adapters/lark_status/card.py',
            'adapters/lark_status/views.py',
            'adapters/lark_status/wecom_markdown.py',
        )
        from deploy.mimi_cli.payload import LARK_STATUS_FILES, NOTIFY_FILES, WECOM_CARD_FILES
        self.assertEqual(LARK_STATUS_FILES, expected_lark)
        expected_dependencies = (
            'adapters/notify/__init__.py', 'adapters/notify/factory.py',
            'adapters/notify/lark.py', 'adapters/notify/outbox.py',
            'adapters/notify/receipts.py', 'adapters/notify/webhook.py',
            'deploy/hermes/wecom_cards.py',
        )
        self.assertEqual(NOTIFY_FILES + WECOM_CARD_FILES, expected_dependencies)
        result = check.extract_payload(REPO, self.destination, profile='synthetic')
        self.assertEqual(result['state'], 'extracted', result)
        self.assertEqual(tuple(n for n in result['relative_paths']
                               if n.startswith('adapters/lark_status/')), expected_lark)
        self.assertEqual(set(result['relative_paths']), set(PATHS))
        self.assertEqual({str(p.relative_to(self.destination)) for p in self.destination.rglob('*')
                          if p.is_file()}, set(PATHS))
        for name in PATHS:
            self.assertEqual((self.destination/name).read_bytes(), (REPO/name).read_bytes())
        home = self.base/'origin-home'; home.mkdir(mode=0o700)
        child = subprocess.run([sys.executable, '-B', '-c', '''
import importlib, json, os
from pathlib import PurePosixPath
origins = {}
for name in json.loads(os.environ['EXTRACT_EXPECTED_IMPORTS']):
    parts = PurePosixPath(name).with_suffix('').parts
    module = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
    origins[name] = importlib.import_module(module).__file__
from adapters.moodle_gateway.runtime import publisher_status
assert publisher_status(environ={}) == 'unavailable'
assert publisher_status(environ={'ASSISTHUB_NOTIFY_BACKEND': 'wecom'}) == 'configured'
print(json.dumps(origins, sort_keys=True))
'''], cwd=home, env=dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home),
            TMPDIR=str(self.base), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
            PYTHONPATH=os.pathsep.join((str(self.destination/'core'), str(self.destination))),
            EXTRACT_EXPECTED_IMPORTS=json.dumps(expected_lark + expected_dependencies)),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        supplied = os.environ.get('MIMI_TEST_ARTIFACTS')
        if supplied:
            output = Path(supplied)/self._testMethodName/self.base.name
            output.mkdir(parents=True, exist_ok=True)
            (output/'lark-origins.log').write_text(child.stdout+child.stderr+
                                                 '\nactual_exit_code='+str(child.returncode))
        self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
        origins = json.loads(child.stdout)
        self.assertEqual(set(origins), set(expected_lark + expected_dependencies))
        for name, origin in origins.items():
            self.assertEqual(Path(origin), self.destination/name)
        self.assertEqual(check.scan_extracted(self.destination, PATHS)['state'], 'scanned')
        compiled = payload(self.base/'install', 'synthetic')
        self.assertEqual(len(compiled), len(PATHS)+len(PLUGIN_FILES))
        for name in PLUGIN_FILES:
            self.assertEqual(compiled[self.base/'install/profiles/synthetic/plugins/mimi_memory'/name],
                             (self.destination/'deploy/hermes/plugins/mimi_memory'/name).read_bytes())
        self.assertFalse(result['full_ready']); self.assertFalse(result['runtime_activated'])

    def test_actual_payload_wecom_markdown_bytes_and_isolated_consumer(self):
        root = self.base/'install'
        compiled = payload(root, 'synthetic')
        relative = 'adapters/lark_status/wecom_markdown.py'
        with self.subTest(stage='payload_bytes'):
            self.assertTrue(root/'app'/relative in compiled,
                            'actual payload is missing '+relative)
            self.assertEqual(compiled[root/'app'/relative], (REPO/relative).read_bytes())
        for target, content in compiled.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        home = self.base/'isolated-home'
        home.mkdir(mode=0o700)
        child = subprocess.run([sys.executable, '-I', '-B', '-c', '''
import json, sys
from pathlib import Path
app = Path(sys.argv[1])
sys.path[:0] = [str(app/'core'), str(app)]
from adapters.lark_status import cli
card = {
    'header': {'title': {'tag': 'plain_text', 'content': 'Synthetic brief'}},
    'body': {'elements': [{'tag': 'markdown', 'content':
        "**Schedule**\\n<font color='grey'>10:00</font><br/>Discussion"}]},
}
text = cli._card_markdown(card)
from adapters.lark_status import wecom_markdown
print(json.dumps({'text': text, 'origins': [cli.__file__, wecom_markdown.__file__]}))
''', str(root/'app')], cwd=home,
            env=dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home),
                     TMPDIR=str(self.base)), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=30)
        with self.subTest(stage='isolated_consumer'):
            self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
            result = json.loads(child.stdout)
            self.assertEqual(result['text'],
                             '## Synthetic brief\n\n### Schedule\n\n10:00\nDiscussion')
            self.assertEqual([Path(p) for p in result['origins']],
                             [root/'app/adapters/lark_status/cli.py', root/'app'/relative])

    def test_invalid_traversal_overlap_and_profile_refuse_before_publication(self):
        for source, target, profile in ((Path('relative'), self.destination, 'synthetic'),
                (REPO/'..'/REPO.name, self.destination, 'synthetic'),
                (REPO, REPO/'never-created-extract', 'synthetic'),
                (REPO, self.destination, '../profile')):
            with self.subTest(source=source, target=target, profile=profile):
                result = check.extract_payload(source, target, profile=profile)
                self.assertEqual(result['state'], 'failed', result)
                self.assertFalse(self.destination.exists())

    def test_missing_required_source_dependency_refuses(self):
        source = self.source_fixture()
        (source/'adapters/capability_contracts/models.py').unlink()
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'payload_source_missing')
        self.assertFalse(self.destination.exists())

    def test_source_symlink_leaf_refuses_before_read(self):
        source = self.source_fixture()
        leaf = source/PATHS[0]
        leaf.unlink(); leaf.symlink_to(REPO/PATHS[0])
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'unsafe_path')
        self.assertFalse(self.destination.exists())

    def test_source_symlink_ancestor_refuses_before_read(self):
        source = self.source_fixture()
        shutil.rmtree(source/'core')
        (source/'core').symlink_to(REPO/'core', target_is_directory=True)
        result = check.extract_payload(source, self.destination, profile='synthetic')
        self.assertEqual(result['reason'], 'unsafe_path')
        self.assertFalse(self.destination.exists())

    def test_scan_injected_private_path_and_secret_content(self):
        self.destination.mkdir(mode=0o700)
        leaf = self.destination/'module.py'
        controls = (b'-----BEGIN PRIVATE KEY-----\nfixture\n',
                    b'github_token = "ghp_'+b'a'*36+b'"\n',
                    b'private_root = "/Users/fixture/private-profile"\n')
        for value in controls:
            leaf.write_bytes(value)
            result = check.scan_extracted(self.destination, ('module.py',))
            self.assertEqual(result['state'], 'failed', result)
            self.assertNotIn(value.decode(), json.dumps(result))
        leaf.write_bytes(b'# harmless fixture\n')
        (self.destination/'.env').write_text('private fixture')
        self.assertEqual(check.scan_extracted(self.destination, ('module.py',))['state'], 'failed')

    def test_scan_missing_duplicate_traversal_and_symlink_refuse(self):
        self.destination.mkdir(mode=0o700)
        leaf = self.destination/'module.py'; leaf.write_text('# fixture\n')
        for paths in (('module.py', 'missing.py'), ('module.py', 'module.py'), ('../escape',)):
            self.assertEqual(check.scan_extracted(self.destination, paths)['state'], 'failed')
        leaf.unlink(); leaf.symlink_to(REPO/'deploy/mimi_cli/config.py')
        self.assertEqual(check.scan_extracted(self.destination, ('module.py',))['state'], 'failed')

    def test_existing_destination_and_publication_failure_never_success(self):
        self.destination.mkdir(mode=0o700)
        (self.destination/'keep').write_bytes(b'user-owned')
        result = check.extract_payload(REPO, self.destination, profile='synthetic')
        self.assertEqual(result['state'], 'failed')
        self.assertEqual((self.destination/'keep').read_bytes(), b'user-owned')
        target = self.base/'unpublished'
        with patch.object(check.os, 'rename', side_effect=OSError('synthetic publication failure')):
            result = check.extract_payload(REPO, target, profile='synthetic')
        self.assertEqual(result['state'], 'failed', result)
        self.assertFalse(target.exists())
        self.assertEqual(set(self.base.iterdir()), {self.destination})

    def test_gate_missing_explicit_host_prerequisite_and_scope_inputs(self):
        result = check.extract_payload(REPO, self.destination, profile='synthetic')
        self.assertEqual(result['state'], 'extracted', result)
        work = self.base/'work'
        refused = check.run_cli_gate(self.destination, work,
                                    python_executable=self.base/'absent-python')
        self.assertEqual(refused['state'], 'failed', refused)
        self.assertFalse(work.exists())
        missing = subprocess.run([sys.executable, str(SCRIPT), '--source', str(REPO),
            '--destination', str(self.base/'not-created'), '--profile', 'synthetic', '--cli-gate'],
            cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        self.assertEqual(missing.returncode, 2)
        self.assertFalse((self.base/'not-created').exists())
        self.assertEqual(missing.stdout, '')
        self.assertIn('--work-root', missing.stderr)

    def test_actual_extracted_cli_installed_offline_lifecycle(self):
        command = [sys.executable, str(SCRIPT), '--source', str(REPO),
            '--destination', str(self.destination), '--profile', 'synthetic', '--cli-gate',
            '--work-root', str(self.base/'work'), '--python', sys.executable]
        env = dict(PATH='/usr/bin:/bin', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
        child = subprocess.run(command, env=env, cwd=self.base, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=120)
        (self.base/'script.log').write_text(child.stdout+child.stderr+'\nexit='+str(child.returncode))
        supplied = os.environ.get('MIMI_TEST_ARTIFACTS')
        if supplied:
            output = Path(supplied)/self._testMethodName/self.base.name
            output.mkdir(parents=True, exist_ok=True)
            if (self.base/'work/logs').exists():
                shutil.copytree(self.base/'work/logs', output/'children')
            shutil.copyfile(self.base/'script.log', output/'script.log')
        self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
        result = json.loads(child.stdout)
        self.assertEqual(result['scope'], 'finite_payload_offline_cli')
        self.assertEqual(result['state'], 'passed_offline_cli', result)
        self.assertFalse(result['full_ready']); self.assertFalse(result['runtime_activated'])
        self.assertEqual(result['gate']['doctor']['state'], 'degraded')
        self.assertEqual(result['gate']['status']['state'], 'degraded')
        self.assertEqual(result['gate']['doctor']['checks']['provider']['state'], 'missing')
        self.assertEqual(result['gate']['uninstall']['runtime_stop'], 'not_executed')
        self.assertTrue(result['gate']['data_preserved'])
        if supplied:
            (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    unittest.main()

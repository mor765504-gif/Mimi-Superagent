import csv
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from adapters.research_export import mcp_server as rx


def summary(product, n=2):
    return {'product': product,
            'features': [{'feature_id': f'{product}-{i}', 'feature_name': f'f{i}', 'capability_domain': '通信',
                          'platforms': ['iOS', 'Web']} for i in range(n)],
            'sources': [{'source_id': 's1', 'title': 't', 'url': 'https://x', 'feature_ids': [f'{product}-0']}],
            'unresolved': [{'id': 'u1', 'question': '?', 'why_unresolved': 'n/a'}]}


class ResearchExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / 'profile'
        self.deleg = self.home / 'cache' / 'delegation'
        self.deleg.mkdir(parents=True)
        for name in ('muse', 'grok'):
            (self.deleg / f'subagent-summary-0-{name}.txt').write_text(json.dumps(summary(name)), encoding='utf-8')
        self.env = mock.patch.dict(os.environ, {'RESEARCH_EXPORT_HOME': str(self.home)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_exports_bundle_into_media_root(self):
        result = rx.research_export(refs=['subagent-summary-0-muse.txt', 'subagent-summary-0-grok.txt'], title='ai apps')
        zip_path = Path(result['zip'])
        self.assertEqual(zip_path.parent, self.home / 'cache' / 'documents' / 'research_export')
        self.assertEqual(result['media'], f'MEDIA:{zip_path}')
        self.assertEqual(result['totals'], {'features': 4, 'sources': 2, 'unresolved': 2})
        names = {Path(n).name for n in zipfile.ZipFile(zip_path).namelist()}
        self.assertEqual(names, {'atlas.md', 'atlas.json', 'features.jsonl', 'features.csv', 'sources.csv',
                                 'unresolved.csv'})
        rows = list(csv.DictReader((zip_path.with_suffix('') / 'features.csv').open(encoding='utf-8-sig')))
        self.assertEqual((rows[0]['product'], rows[0]['platforms']), ('muse', 'iOS; Web'))
        self.assertIn('| 通信 | 2 | 2 |', (zip_path.with_suffix('') / 'atlas.md').read_text(encoding='utf-8'))

    def test_default_takes_recent_results(self):
        self.assertEqual(len(rx.research_export()['products']), 2)

    def test_paths_outside_delegation_cache_are_refused(self):
        (self.home / '.env').write_text('SECRET=1')
        for ref in ('../../.env', '/etc/passwd', 'subagent-summary-0-x.txt/../../.env', 'notes.txt'):
            with self.assertRaises(rx.ExportError):
                rx.research_export(refs=[ref])
        (self.deleg / 'subagent-summary-0-link.txt').symlink_to(self.home / '.env')
        with self.assertRaises(rx.ExportError):
            rx.research_export(refs=['subagent-summary-0-link.txt'])

    def test_prose_reports_are_bundled_and_garbage_fails_closed(self):
        (self.deleg / 'subagent-summary-0-report.txt').write_text('# Mimi 报告\n正文', encoding='utf-8')
        result = rx.research_export()
        self.assertEqual(result['reports'], ['subagent-summary-0-report.txt'])
        self.assertIn('reports/subagent-summary-0-report.md', result['files'])
        self.assertEqual(len(result['products']), 2)
        (self.deleg / 'subagent-summary-0-bin.txt').write_bytes(b'\xff\xfe\x00')
        with self.assertRaises(rx.ExportError):
            rx.research_export(refs=['subagent-summary-0-bin.txt'])
        (self.deleg / 'subagent-summary-0-empty.txt').write_text('  ')
        with self.assertRaises(rx.ExportError):
            rx.research_export(refs=['subagent-summary-0-empty.txt'])

if __name__ == '__main__':
    unittest.main()


class ExportBundleMCPTests(unittest.TestCase):
    def test_schemas(self):
        tools = {t['name']: t for t in rx.tools_list()}
        self.assertEqual(set(tools), {'research_export', 'export_bundle'})
        self.assertEqual(tools['research_export'], rx.TOOL)
        self.assertEqual(tools['export_bundle']['inputSchema']['required'], ['format', 'material_refs'])

    def test_unconfigured(self):
        value = rx.call_tool('export_bundle', {'format': 'materials_pack', 'material_refs': ['ref-a']}, host_ctx={})
        self.assertEqual(value['status'], 'unavailable')

    def test_reject_bindings_and_wrong_task(self):
        args = {'format': 'materials_pack', 'material_refs': ['ref-a']}
        for key in ('owner', 'chat', 'budget', 'credential_ref', 'output_root', 'host_ctx'):
            with self.assertRaises(ValueError):
                rx.call_tool('export_bundle', dict(args, **{key: 'evil'}), host_ctx={})
        with self.assertRaises(ValueError):
            rx.call_tool('export_bundle', dict(args, task_ref='evil'), host_ctx={'task_ref': 'task-a'})

    def test_fake_bundle_success(self):
        from adapters.research_export.tests.test_bundle import BundleTests
        fixture = BundleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        value = rx.call_tool('export_bundle', {'format': 'materials_pack', 'material_refs': ['ref-a'],
                                             'task_ref': 'task-a'}, host_ctx=fixture.ctx)
        self.assertEqual(value['status'], 'ok')
        result = value['data']['capability_result']
        with zipfile.ZipFile(result['data']['zip']) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn('manifest.json', archive.namelist())

    def test_legacy_script_launch_without_pythonpath(self):
        import subprocess
        import sys
        requests = [{'id': 1, 'method': 'tools/list'},
                    {'id': 2, 'method': 'tools/call', 'params': {'name': 'export_bundle',
                     'arguments': {'format': 'materials_pack', 'material_refs': ['ref-a']}}}]
        process = subprocess.run([sys.executable, str(Path(rx.__file__).resolve())],
            input='\n'.join(map(json.dumps, requests))+'\n', text=True, capture_output=True,
            env={'PYTHONDONTWRITEBYTECODE': '1'}, cwd=Path(rx.__file__).resolve().parents[2])
        self.assertEqual(process.returncode, 0, process.stderr)
        replies = list(map(json.loads, process.stdout.splitlines()))
        self.assertEqual(replies[0]['result']['tools'][0], rx.TOOL)
        self.assertEqual(json.loads(replies[1]['result']['content'][0]['text'])['status'], 'unavailable')

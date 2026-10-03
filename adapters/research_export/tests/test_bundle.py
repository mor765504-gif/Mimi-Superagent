import csv
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
import zipfile

from adapters.capability_contracts import CapabilityResult, EvidenceItem, EvidencePack
from adapters.research_export.tests import test_refs


class BundleTests(unittest.TestCase):
    def setUp(self):
        global export_bundle, BundleRefError
        from adapters.research_export.bundle import export_bundle
        from adapters.research_export.refs import BundleRefError
        fixture = test_refs.RefTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.ctx = fixture.ctx
        self.material = fixture.material
        self.item = EvidenceItem('ev-a', self.material, {'kind': 'page', 'page': 1},
                                 'Synthetic requirement | keep unknown', 'original',
                                 'en', 'fixture scope', None, None,
                                 '2026-10-03T00:00:00Z', ())
        self.pack = EvidencePack('task-a', (self.item,), (), (),
                                 {'status': 'complete', 'scope': 'selected fixture'}, None)
        self.ctx['evidence_pack'] = self.pack

    def export(self, refs=None):
        return export_bundle('task-a', 'materials_pack', refs or ['ref-a'], host_ctx=self.ctx)

    def read_bundle(self, result):
        self.assertIsInstance(result, CapabilityResult)
        self.assertEqual(result.data['artifact_state'], 'generated_local')
        self.assertNotIn('delivered', result.to_dict()['data'])
        archive = Path(result.data['zip'])
        self.assertTrue(archive.is_relative_to(self.ctx['output_root']))
        with zipfile.ZipFile(archive) as zf:
            self.assertIsNone(zf.testzip())
            return {name: zf.read(name) for name in zf.namelist()}

    def test_shared_recent_cache_does_not_mix_tasks(self):
        other = self.fixture.blobs / 'subagent-summary-task-b.txt'
        other.write_bytes(b'OTHER TASK MUST NOT LEAK')
        self.fixture.records['ref-b'] = dict(self.fixture.records['ref-a'],
                                             task_ref='task-b', blob_path=other)
        files = self.read_bundle(self.export())
        self.assertFalse(any(b'OTHER TASK MUST NOT LEAK' in value for value in files.values()))
        self.assertEqual(self.fixture.calls, ['ref-a'])
        with self.assertRaises(BundleRefError):
            self.export(['ref-a', 'ref-b'])

    def test_original_hash_and_manifest_match_actual_bytes(self):
        result = self.export()
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.gaps, ())
        archive_bytes = Path(result.data['zip']).read_bytes()
        self.assertEqual(result.data['sha256'], hashlib.sha256(archive_bytes).hexdigest())
        self.assertEqual(result.data['size'], len(archive_bytes))
        files = self.read_bundle(result)
        manifest = json.loads(files['manifest.json'])
        self.assertEqual(set(files) - {'manifest.json'}, {e['path'] for e in manifest['files']})
        for entry in manifest['files']:
            payload = files[entry['path']]
            self.assertEqual(entry['sha256'], hashlib.sha256(payload).hexdigest())
            self.assertEqual(entry['size'], len(payload))
            self.assertIn('source_ref', entry)
            self.assertIn('coverage', entry)
        original = next(e for e in manifest['files'] if e['kind'] == 'original')
        self.assertEqual(files[original['path']], self.fixture.path.read_bytes())
        self.assertEqual(original['sha256'], self.material.sha256)
        self.assertEqual(original['source_ref'], self.material.to_dict()['source_ref'])

    def assert_material_filename(self, material, expected_name):
        self.fixture.records['ref-a']['material_ref'] = material
        self.ctx['evidence_pack'] = replace(self.pack, items=(replace(
            self.item, material_ref=material, evidence_kind=material.kind),))
        result = self.export()
        self.assertEqual(result.status, 'ok')
        files = self.read_bundle(result)
        manifest = json.loads(files['manifest.json'])
        original = next(e for e in manifest['files'] if e['path'].startswith('originals/')
                        and e['blob_ref'] == material.blob_ref)
        expected_path = 'originals/0001-' + expected_name
        self.assertEqual(original['path'], expected_path)
        self.assertEqual({name for name in files if name.startswith('originals/')},
                         {expected_path})
        self.assertEqual(set(files) - {'manifest.json'}, {e['path'] for e in manifest['files']})
        self.assertEqual(original['original_name'], material.original_name)
        self.assertEqual(files[expected_path], self.fixture.path.read_bytes())
        self.assertEqual(original['sha256'], material.sha256)
        self.assertEqual(hashlib.sha256(files[expected_path]).hexdigest(), material.sha256)

    def test_unnamed_html_snapshot_uses_html_extension(self):
        self.fixture.path.write_bytes(b'<!doctype html><p>Synthetic snapshot</p>')
        material = replace(self.material, original_name=None, mime='text/html',
                           kind='web_snapshot',
                           sha256=hashlib.sha256(self.fixture.path.read_bytes()).hexdigest())
        self.assert_material_filename(material, 'material.html')

    def test_unnamed_materials_use_mime_extensions(self):
        for mime, extension in (('text/plain', '.txt'), ('application/pdf', '.pdf'),
                                ('application/json', '.json'), ('image/png', '.png'),
                                ('image/jpeg', '.jpg')):
            with self.subTest(mime=mime):
                self.assert_material_filename(
                    replace(self.material, original_name=None, mime=mime), 'material' + extension)

    def test_named_pdf_keeps_original_name(self):
        self.assert_material_filename(
            replace(self.material, original_name='Synthetic-A2.PDF', mime='application/pdf'),
            'Synthetic-A2.PDF')

    def test_unnamed_unknown_mime_uses_bin_extension(self):
        self.assert_material_filename(
            replace(self.material, original_name=None, mime='application/x-synthetic-unknown'),
            'material.bin')

    def test_markdown_csv_and_jsonl_have_same_evidence_and_locator(self):
        files = self.read_bundle(self.export())
        report = files['report.md'].decode()
        rows = [json.loads(line) for line in files['evidence.jsonl'].splitlines()]
        csv_rows = list(csv.DictReader(files['derived/evidence.csv'].decode('utf-8-sig').splitlines()))
        self.assertEqual(rows, [self.item.to_dict()])
        self.assertIn('ev-a', report)
        self.assertIn('page', report)
        self.assertIn('Synthetic requirement', report)
        self.assertIn('originals/', report)
        self.assertIn('evidence.jsonl', report)
        for key in ('evidence_id', 'excerpt', 'evidence_kind'):
            self.assertEqual(csv_rows[0][key], rows[0][key])
        self.assertEqual(json.loads(csv_rows[0]['locator']), rows[0]['locator'])
        self.assertEqual(json.loads(files['derived/evidence.jsonl'].splitlines()[0]), rows[0])

    def test_unknown_is_not_absent_and_gaps_remain_partial(self):
        self.ctx['evidence_pack'] = replace(self.pack, items=(replace(self.item, locator=None,
            excerpt=None),), missing_items=('rubric not checked',),
            coverage={'status': 'unknown', 'scope': 'fixture scope'})
        result = self.export()
        self.assertEqual(result.status, 'partial')
        self.assertTrue(result.gaps)
        files = self.read_bundle(result)
        self.assertIn('未知', files['report.md'].decode())
        self.assertNotIn('不存在', files['report.md'].decode())
        row = json.loads(files['evidence.jsonl'].splitlines()[0])
        self.assertIsNone(row['locator'])
        self.assertIsNone(row['excerpt'])
        self.assertEqual(json.loads(files['manifest.json'])['coverage']['status'], 'unknown')

    def test_duplicate_names_and_repeated_refs_are_traceable_and_safe_to_extract(self):
        second_path = self.fixture.blobs / 'second'
        second_path.write_bytes(b'second synthetic original')
        second = replace(self.material, blob_ref='blob-b', original_name='../../A.BIN',
                         sha256=hashlib.sha256(second_path.read_bytes()).hexdigest(),
                         source_ref={'source_id': 'fixture-b'})
        self.fixture.records['ref-c'] = dict(self.fixture.records['ref-a'],
                                            material_ref=second, blob_path=second_path)
        self.ctx['evidence_pack'] = replace(self.pack, items=(self.item,
            replace(self.item, evidence_id='ev-b', material_ref=second)))
        result = self.export(['ref-a', 'ref-c', 'ref-a'])
        with zipfile.ZipFile(result.data['zip']) as zf, tempfile.TemporaryDirectory() as target:
            names = zf.namelist()
            self.assertEqual(len(names), len(set(n.casefold() for n in names)))
            for name in names:
                path = PurePosixPath(name)
                self.assertFalse(path.is_absolute())
                self.assertNotIn('..', path.parts)
                self.assertNotIn('\\', name)
            zf.extractall(target)
            self.assertTrue((Path(target) / 'report.md').is_file())
            manifest = json.loads((Path(target) / 'manifest.json').read_text())
            originals = [e for e in manifest['files'] if e['kind'] == 'original']
            self.assertEqual(len(originals), 2)
            self.assertEqual({e['blob_ref'] for e in originals}, {'blob-a', 'blob-b'})
            self.assertIn('../../A.BIN', {e['original_name'] for e in originals})

    def test_rejects_bad_profiles_task_and_evidence_bindings(self):
        for fmt in ('../escape', 'other', 'competitive_atlas'):
            with self.subTest(fmt=fmt), self.assertRaises(BundleRefError):
                export_bundle('task-a', fmt, ['ref-a'], host_ctx=self.ctx)
        with self.assertRaises(BundleRefError):
            export_bundle('task-b', 'materials_pack', ['ref-a'], host_ctx=self.ctx)
        self.ctx['evidence_pack'] = replace(self.pack, task_ref='task-b')
        with self.assertRaises(BundleRefError):
            self.export()
        self.assertFalse(self.ctx['output_root'].exists())

    def test_hash_mismatch_fails_without_artifacts(self):
        self.fixture.path.write_bytes(b'changed bytes')
        with self.assertRaises(BundleRefError):
            self.export()
        self.assertFalse(self.ctx['output_root'].exists())

    def test_missing_evidence_and_unselected_items_are_not_claimed_complete(self):
        self.ctx['evidence_pack'] = replace(self.pack, items=())
        result = self.export()
        self.assertEqual(result.status, 'partial')
        self.assertTrue(result.gaps)
        files = self.read_bundle(result)
        self.assertEqual(files['evidence.jsonl'], b'')
        self.assertIn('未知', files['report.md'].decode())

    def test_unselected_pack_evidence_is_omitted_with_explicit_partial_coverage(self):
        unselected = replace(self.material, blob_ref='unselected-blob',
                             source_ref={'source_id': 'unselected'})
        self.ctx['evidence_pack'] = replace(self.pack, items=(self.item,
            replace(self.item, evidence_id='unselected-evidence', material_ref=unselected,
                    excerpt='UNSELECTED CONTENT')))
        result = self.export()
        self.assertEqual(result.status, 'partial')
        files = self.read_bundle(result)
        self.assertNotIn(b'UNSELECTED CONTENT', files['report.md'])
        self.assertNotIn(b'unselected-evidence', files['evidence.jsonl'])
        self.assertEqual(result.evidence_refs, ('ev-a',))
        self.assertEqual(result.data['coverage']['status'], 'partial')

    def test_web_snapshot_and_derived_kinds_preserve_provenance(self):
        snapshot = replace(self.material, kind='web_snapshot')
        self.fixture.records['ref-a']['material_ref'] = snapshot
        self.ctx['evidence_pack'] = replace(self.pack, items=(
            replace(self.item, material_ref=snapshot, evidence_kind='web_snapshot'),
            replace(self.item, evidence_id='translation-a', material_ref=snapshot,
                    evidence_kind='translation', excerpt='合成翻译', derivation_refs=('ev-a',))))
        files = self.read_bundle(self.export())
        rows = [json.loads(line) for line in files['evidence.jsonl'].splitlines()]
        self.assertEqual([row['evidence_kind'] for row in rows], ['web_snapshot', 'translation'])
        manifest = json.loads(files['manifest.json'])
        original = next(e for e in manifest['files'] if e['path'].startswith('originals/'))
        self.assertEqual(original['kind'], 'web_snapshot')
        self.assertEqual(files[original['path']], self.fixture.path.read_bytes())

    def test_conflict_is_preserved_without_reinterpreting_it_as_absence(self):
        self.ctx['evidence_pack'] = replace(self.pack,
            conflicts=({'evidence_refs': ['ev-a'], 'reason': 'synthetic conflicting statement'},),
            coverage={'status': 'partial', 'scope': 'fixture scope'})
        result = self.export()
        self.assertEqual(result.status, 'partial')
        files = self.read_bundle(result)
        self.assertEqual(json.loads(files['manifest.json'])['conflicts'],
                         self.ctx['evidence_pack'].to_dict()['conflicts'])
        self.assertIn('synthetic conflicting statement', files['report.md'].decode())

    def test_same_cache_can_export_two_separate_host_bound_tasks(self):
        path = self.fixture.blobs / 'task-b-original'
        path.write_bytes(b'TASK B SYNTHETIC')
        material = replace(self.material, blob_ref='task-b-blob',
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(), source_ref={'source_id': 'task-b'})
        self.fixture.records['ref-b'] = dict(self.fixture.records['ref-a'],
            task_ref='task-b', material_ref=material, blob_path=path)
        second_ctx = dict(self.ctx, task_ref='task-b', evidence_pack=replace(self.pack,
            task_ref='task-b', items=(replace(self.item, material_ref=material, evidence_id='ev-task-b'),)))
        first = self.read_bundle(self.export())
        second = self.read_bundle(export_bundle('task-b', 'materials_pack', ['ref-b'], host_ctx=second_ctx))
        self.assertFalse(any(b'TASK B SYNTHETIC' in data for data in first.values()))
        self.assertFalse(any(self.fixture.path.read_bytes() in data for data in second.values()))

    def test_output_symlink_and_relative_output_are_rejected(self):
        real = self.fixture.root / 'real-output'
        real.mkdir()
        link = self.fixture.root / 'output-link'
        link.symlink_to(real, target_is_directory=True)
        for path in (link, Path('relative-output')):
            self.ctx['output_root'] = path
            with self.subTest(path=path), self.assertRaises(BundleRefError):
                self.export()
        self.assertEqual(list(real.iterdir()), [])

    def test_duplicate_evidence_ids_are_rejected(self):
        self.ctx['evidence_pack'] = replace(self.pack, items=(self.item, self.item))
        with self.assertRaises(BundleRefError):
            self.export()

    def test_failure_cleans_partial_output_and_runs_use_unique_directories(self):
        with patch('adapters.research_export.bundle.zipfile.ZipFile', side_effect=OSError('fixture failure')):
            with self.assertRaises(OSError):
                self.export()
        self.assertEqual(list(self.ctx['output_root'].iterdir()), [])
        first, second = self.export(), self.export()
        self.assertNotEqual(first.data['zip'], second.data['zip'])

    def large_original(self, mib=9, *, sparse=False):
        chunk = b'\0' * (1024 * 1024) if sparse else b'synthetic' * 131072
        digest = hashlib.sha256()
        with self.fixture.path.open('wb') as stream:
            for _ in range(mib):
                if sparse:
                    stream.seek(len(chunk), 1)
                else:
                    stream.write(chunk)
                digest.update(chunk)
            if sparse:
                stream.truncate()
        self.material = replace(self.material, sha256=digest.hexdigest())
        self.fixture.records['ref-a']['material_ref'] = self.material
        self.item = replace(self.item, material_ref=self.material)
        self.pack = replace(self.pack, items=(self.item,))
        self.ctx['evidence_pack'] = self.pack
        return len(chunk) * mib

    def test_large_original_copy_and_all_hash_readbacks_are_bounded(self):
        size = self.large_original()
        self.assertGreater(size, 8 * 1024 * 1024)
        read_sizes = []

        class BoundedReader:
            def __init__(self, stream):
                self.stream = stream

            def __getattr__(self, name):
                return getattr(self.stream, name)

            def __enter__(self):
                self.stream.__enter__()
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

            def read(inner, size=-1):
                self.assertGreater(size, 0, 'whole-file read is forbidden')
                self.assertLessEqual(size, 1024 * 1024)
                read_sizes.append(size)
                return inner.stream.read(size)

        fdopen, path_open, zip_open = os.fdopen, Path.open, zipfile.ZipFile.open

        def open_fd(*args, **kwargs):
            return BoundedReader(fdopen(*args, **kwargs))

        def open_path(path, mode='r', *args, **kwargs):
            stream = path_open(path, mode, *args, **kwargs)
            return BoundedReader(stream) if mode == 'rb' else stream

        zip_writes = []

        def open_zip(zf, name, mode='r', *args, **kwargs):
            stream = zip_open(zf, name, mode, *args, **kwargs)
            if mode == 'w':
                zip_writes.append((name, kwargs.get('force_zip64')))
            return BoundedReader(stream) if mode == 'r' else stream

        with patch.object(os, 'fdopen', side_effect=open_fd), \
                patch.object(Path, 'open', open_path), \
                patch.object(Path, 'read_bytes', side_effect=AssertionError('read_bytes forbidden')), \
                patch.object(zipfile.ZipFile, 'open', open_zip), \
                patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('ZipFile.read forbidden')):
            result = self.export()
        self.assertEqual(result.status, 'ok')
        self.assertGreater(len(read_sizes), size // (1024 * 1024))
        self.assertTrue(any(str(name).startswith('originals/') and zip64
                            for name, zip64 in zip_writes))
        files = self.read_bundle(result)
        original = next(e for e in json.loads(files['manifest.json'])['files']
                        if e['kind'] == 'original')
        self.assertEqual(original['size'], size)
        self.assertEqual(hashlib.sha256(files[original['path']]).hexdigest(), self.material.sha256)
        self.assertEqual((Path(result.data['directory']) / original['path']).stat().st_size, size)

    def assert_budget_receipt(self, result, limit):
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.data['artifact_state'], 'budget_exceeded')
        self.assertNotIn('zip', result.data)
        manifest = json.loads(Path(result.data['manifest']).read_text())
        self.assertEqual(manifest['budget']['status'], 'budget_exceeded')
        self.assertEqual(manifest['budget']['max_bundle_bytes'], limit)
        self.assertGreater(manifest['budget']['requested_bytes'], limit)
        self.assertEqual(manifest['coverage']['status'], 'partial')
        self.assertTrue(any('budget_exceeded' in gap for gap in result.gaps))
        self.assertEqual(manifest['files'], [])
        self.assertTrue(manifest['excluded_files'])
        self.assertFalse(list(Path(result.data['manifest']).parent.rglob('*.zip')))
        self.assertFalse(list(Path(result.data['manifest']).parent.rglob('originals')))
        return manifest

    def test_compressible_large_original_cannot_bypass_host_budget(self):
        size = self.large_original()
        limit = 8 * 1024 * 1024
        self.ctx['max_bundle_bytes'] = limit
        manifest = self.assert_budget_receipt(self.export(), limit)
        original = next(e for e in manifest['excluded_files'] if e['kind'] == 'original')
        self.assertEqual(original['size'], size)
        self.assertEqual(original['sha256'], self.material.sha256)
        self.assertEqual(original['blob_ref'], self.material.blob_ref)

    def test_budget_counts_multiple_originals_and_derived_payloads(self):
        size = self.large_original()
        second = replace(self.material, blob_ref='blob-second')
        self.fixture.records['ref-second'] = dict(self.fixture.records['ref-a'], material_ref=second)
        self.ctx['max_bundle_bytes'] = size + 1024 * 1024
        manifest = self.assert_budget_receipt(self.export(['ref-a', 'ref-second']),
                                             self.ctx['max_bundle_bytes'])
        self.assertEqual(len([e for e in manifest['excluded_files'] if e['kind'] == 'original']), 2)
        self.ctx['max_bundle_bytes'] = size
        self.assert_budget_receipt(self.export(), size)

    def test_default_512_mib_budget_rejects_sparse_original_without_copying(self):
        self.large_original(513, sparse=True)
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('read_bytes forbidden')):
            self.assert_budget_receipt(self.export(), 512 * 1024 * 1024)

    def test_invalid_host_budgets_are_rejected_before_output(self):
        for limit in (0, -1, True, '512', 1.5, None):
            with self.subTest(limit=limit):
                self.ctx['max_bundle_bytes'] = limit
                with self.assertRaises(BundleRefError):
                    self.export()
        self.assertFalse(self.ctx['output_root'].exists())

    def test_blob_change_between_preflight_and_copy_cleans_run(self):
        mkdir = Path.mkdir
        mutated = False

        def mutate_on_output(path, *args, **kwargs):
            nonlocal mutated
            if path == self.ctx['output_root'] and not mutated:
                self.fixture.path.write_bytes(b'X' * self.fixture.path.stat().st_size)
                mutated = True
            return mkdir(path, *args, **kwargs)

        with patch.object(Path, 'mkdir', mutate_on_output), self.assertRaises(BundleRefError):
            self.export()
        self.assertTrue(mutated)
        self.assertEqual(list(self.ctx['output_root'].iterdir()), [])

    def test_zip_overhead_exceeding_budget_removes_package_and_leaves_receipt(self):
        self.ctx['max_bundle_bytes'] = 65536
        zip_class = zipfile.ZipFile

        def zip_with_overhead(*args, **kwargs):
            zf = zip_class(*args, **kwargs)
            if zf.mode == 'w':
                zf.comment = b's' * 65535
            return zf

        with patch('adapters.research_export.bundle.zipfile.ZipFile', side_effect=zip_with_overhead):
            result = self.export()
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.data['artifact_state'], 'budget_exceeded')
        manifest_path = Path(result.data['manifest'])
        manifest = json.loads(manifest_path.read_text())
        self.assertLessEqual(manifest['budget']['requested_bytes'], 65536)
        self.assertGreater(manifest['budget']['archive_bytes'], 65536)
        self.assertEqual(list(manifest_path.parent.iterdir()), [manifest_path])

    def test_zip_stream_readback_detects_wrong_original_even_with_valid_crc(self):
        zip_open = zipfile.ZipFile.open

        class CorruptWriter:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                self.stream.__enter__()
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

            def write(self, data):
                return self.stream.write(b'X' * len(data))

        def corrupt_original(zf, name, mode='r', *args, **kwargs):
            stream = zip_open(zf, name, mode, *args, **kwargs)
            if mode == 'w' and str(name).startswith('originals/'):
                return CorruptWriter(stream)
            return stream

        with patch.object(zipfile.ZipFile, 'open', corrupt_original), \
                self.assertRaisesRegex(BundleRefError, 'archive readback mismatch'):
            self.export()
        self.assertEqual(list(self.ctx['output_root'].iterdir()), [])

    def test_budget_receipt_write_failure_cleans_run(self):
        self.ctx['max_bundle_bytes'] = 1
        with patch.object(Path, 'write_text', side_effect=OSError('synthetic full disk')), \
                self.assertRaises(OSError):
            self.export()
        self.assertEqual(list(self.ctx['output_root'].iterdir()), [])

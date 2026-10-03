import hashlib
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace

from adapters.capability_contracts import MaterialRef


class RefTests(unittest.TestCase):
    def setUp(self):
        global resolve_bundle_refs, BundleRefError
        from adapters.research_export.refs import resolve_bundle_refs, BundleRefError
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.blobs = self.root / 'blobs'
        self.blobs.mkdir()
        self.path = self.blobs / 'a.bin'
        self.path.write_bytes(b'synthetic original\x00\xff')
        self.material = MaterialRef(
            source_ref={'source_id': 'fixture-a'}, revision='r1',
            sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
            mime='application/octet-stream', original_name='a.bin', blob_ref='blob-a',
            fetched_at='2026-10-03T00:00:00Z', locators=({'kind': 'page', 'page': 1},),
            kind='original')
        self.records = {'ref-a': {'owner_ref': 'owner-a', 'task_ref': 'task-a',
                                 'material_ref': self.material, 'blob_path': self.path}}
        self.calls = []

        def resolve(ref):
            self.calls.append(ref)
            return self.records[ref if isinstance(ref, str) else 'ref-a']

        self.ctx = {'owner_ref': 'owner-a', 'task_ref': 'task-a',
                    'allowed_blob_roots': (self.blobs,), 'resolve_material': resolve,
                    'output_root': self.root / 'output'}

    def test_explicit_refs_only_no_recent_cache_default(self):
        for refs in (None, [], (), 'ref-a'):
            with self.subTest(refs=refs), self.assertRaises(BundleRefError):
                resolve_bundle_refs(refs, host_ctx=self.ctx)
        self.assertEqual(self.calls, [])

    def test_host_bound_resolution_consumes_material_contract(self):
        resolved = resolve_bundle_refs(['ref-a'], host_ctx=self.ctx)
        self.assertEqual(resolved[0]['material_ref'], self.material)
        self.assertEqual(resolved[0]['blob_path'], self.path)

    def test_cross_owner_and_task_fail_closed(self):
        for key in ('owner_ref', 'task_ref'):
            with self.subTest(key=key):
                old = self.records['ref-a'][key]
                self.records['ref-a'][key] = 'other'
                with self.assertRaises(BundleRefError):
                    resolve_bundle_refs(['ref-a'], host_ctx=self.ctx)
                self.records['ref-a'][key] = old

    def test_unresolved_and_model_binding_dict_are_rejected(self):
        for refs in (['missing'], [{'owner_ref': 'owner-a', 'task_ref': 'task-a'}]):
            with self.assertRaises(BundleRefError):
                resolve_bundle_refs(refs, host_ctx=self.ctx)

    def test_supplied_material_cannot_replace_host_revision(self):
        with self.assertRaises(BundleRefError):
            resolve_bundle_refs([replace(self.material, revision='forged')], host_ctx=self.ctx)

    def test_outside_blob_root_and_symlink_are_rejected(self):
        outside = self.root / 'outside.bin'
        outside.write_bytes(b'synthetic outside')
        link = self.blobs / 'link'
        link.symlink_to(outside)
        for path in (outside, link, self.blobs / '..' / 'outside.bin'):
            self.records['ref-a']['blob_path'] = path
            with self.subTest(path=path), self.assertRaises(BundleRefError):
                resolve_bundle_refs(['ref-a'], host_ctx=self.ctx)

    def test_symlink_parent_and_relative_root_are_rejected(self):
        link = self.blobs / 'directory-link'
        link.symlink_to(self.blobs, target_is_directory=True)
        self.records['ref-a']['blob_path'] = link / 'a.bin'
        with self.assertRaises(BundleRefError):
            resolve_bundle_refs(['ref-a'], host_ctx=self.ctx)
        self.ctx['allowed_blob_roots'] = ('relative',)
        with self.assertRaises(BundleRefError):
            resolve_bundle_refs(['ref-a'], host_ctx=self.ctx)

    def test_revocation_and_missing_host_bindings_are_rejected(self):
        self.records.clear()
        with self.assertRaises(BundleRefError):
            resolve_bundle_refs(['ref-a'], host_ctx=self.ctx)
        for key in ('owner_ref', 'task_ref', 'resolve_material', 'allowed_blob_roots'):
            ctx = dict(self.ctx)
            del ctx[key]
            with self.subTest(key=key), self.assertRaises(BundleRefError):
                resolve_bundle_refs(['ref-a'], host_ctx=ctx)

"""Local reconciliation, real read-only Git history, and publication diagnostics."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
import zlib
from contextlib import redirect_stdout
import io
from unittest.mock import patch

import test_export as fixtures

ex, sync, publish = fixtures.ex, fixtures.sync, fixtures.publish
POLICY = fixtures.POLICY


def history(target, snapshots):
    """Write actual loose Git objects, without running any Git mutation commands."""
    git = target/'.git'
    (git/'objects').mkdir(parents=True)
    (git/'refs/heads').mkdir(parents=True)
    (git/'HEAD').write_text('ref: refs/heads/main\n')
    (git/'config').write_text('[core]\n\trepositoryformatversion = 0\n\tbare = false\n')

    def obj(kind, data):
        raw = kind.encode() + b' ' + str(len(data)).encode() + b'\0' + data
        oid = hashlib.sha1(raw).hexdigest()
        path = git/'objects'/oid[:2]/oid[2:]
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(zlib.compress(raw))
        return oid

    def tree(items):
        nested = {}
        for path, data in items.items():
            head, sep, tail = path.partition('/')
            if sep:
                nested.setdefault(head, {})[tail] = data
            else:
                nested[head] = data
        entries = []
        for name, data in sorted(nested.items(), key=lambda pair: pair[0] + ('/' if isinstance(pair[1], dict) else '')):
            mode, oid = ('40000', tree(data)) if isinstance(data, dict) else ('100644', obj('blob', data))
            entries.append(mode.encode() + b' ' + name.encode() + b'\0' + bytes.fromhex(oid))
        return obj('tree', b''.join(entries))

    parent = None
    for snapshot in snapshots:
        header = f'tree {tree(snapshot)}\n' + (f'parent {parent}\n' if parent else '')
        parent = obj('commit', (header + 'author Fixture <fixture@example.invalid> 1700000000 +0000\n'
                     'committer Fixture <fixture@example.invalid> 1700000000 +0000\n\nfixture\n').encode())
    (git/'refs/heads/main').write_text(parent + '\n')


class ReconcileTests(fixtures.FixtureCase):
    def setup_pair(self, name='README.md', base='first\n\nmiddle\n\nlast\n', target_text=None,
                   incoming=None, with_history=True):
        # README comes from the neutral template; vary that template only in synthetic exports.
        self.name, self.base = name, base
        self.put('core/code.py', 'version = 1\n')
        if name != 'README.md':
            self.put(name, base)
        self.run_export('old')
        self.replace_export('old', name, base.encode())
        target = self.root/'target'
        shutil.copytree(self.root/'old', target)
        target_text = base if target_text is None else target_text
        if with_history:
            history(target, [{name: base.encode()}, {name: target_text.encode()}])
            # Real Git traversal must be exercised, not a fake resolver.
            self.assertEqual(len(subprocess.check_output(['git', '-C', str(target), 'log', '--format=%H']).splitlines()), 2)
        (target/name).write_text(target_text)
        (self.src/'core/code.py').write_text('version = 2\n')
        self.run_export('new')
        self.replace_export('new', name, (base if incoming is None else incoming).encode())
        return target

    def replace_export(self, output, name, data):
        root = self.root/output
        (root/name).parent.mkdir(parents=True, exist_ok=True)
        (root/name).write_bytes(data)
        manifest = json.loads((root/ex.MANIFEST).read_text())
        manifest['files'][name] = {'sha256': ex.digest(data), 'mode': '644'}
        (root/ex.MANIFEST).write_bytes(ex.canonical_json(manifest))

    def run_sync(self, target, output='new'):
        return sync.synchronize(self.root/output, target, POLICY)

    def state(self, target):
        return json.loads((target/ex.MANIFEST).read_text())

    def test_readme_addition_and_unrelated_update_repeat_and_later_source(self):
        target = self.setup_pair(target_text='first\n\nmiddle\n\nlast\n\nOrganization overview\n')
        result = self.run_sync(target)
        self.assertEqual(result['warnings'], [])
        self.assertIn('Organization overview', (target/self.name).read_text())
        self.assertEqual((target/'core/code.py').read_text(), 'version = 2\n')
        self.assertEqual(self.state(target)['bases'], {self.name: self.base})
        before = self.snapshot(target)
        self.assertEqual(self.run_sync(target)['changed'], 0)
        self.assertEqual(self.snapshot(target), before)
        # Prove persisted sanitized base is enough after history is gone.
        shutil.rmtree(target/'.git')
        self.replace_export('new', self.name, self.base.replace('first', 'upstream').encode())
        self.run_sync(target)
        self.assertEqual((target/self.name).read_text(), 'upstream\n\nmiddle\n\nlast\n\nOrganization overview\n')
        self.assertEqual(self.state(target)['bases'][self.name], self.base.replace('first', 'upstream'))

    def test_disjoint_simultaneous_edits_recover_real_history(self):
        target = self.setup_pair(target_text='organization\n\nmiddle\n\nlast\n',
                                 incoming='first\n\nmiddle\n\nupstream\n')
        self.assertEqual(self.run_sync(target)['warnings'], [])
        self.assertEqual((target/self.name).read_text(), 'organization\n\nmiddle\n\nupstream\n')

    def test_overlap_keeps_target_and_old_baseline_repeat_and_later_source(self):
        target = self.setup_pair(target_text='organization\n\nmiddle\n\nlast\n', incoming='upstream\n\nmiddle\n\nlast\n')
        old_entry = self.state(target)['files'][self.name]
        result = self.run_sync(target)
        self.assertEqual(result['warnings'], [{'path': self.name, 'reason': 'overlapping text edits'}])
        self.assertEqual((target/self.name).read_text(), 'organization\n\nmiddle\n\nlast\n')
        self.assertEqual((target/'core/code.py').read_text(), 'version = 2\n')
        self.assertEqual(self.state(target)['files'][self.name], old_entry)
        before = self.snapshot(target)
        self.run_sync(target)
        self.assertEqual(before, self.snapshot(target))
        self.replace_export('new', self.name, self.base.replace('last', 'upstream').encode())
        self.assertEqual(self.run_sync(target)['warnings'], [])
        self.assertIn('organization', (target/self.name).read_text())
        self.assertIn('upstream', (target/self.name).read_text())
        self.assertEqual(self.state(target)['conflicts'], {})

    def test_source_deletion_vs_target_edit_remains_pending(self):
        target = self.setup_pair(target_text='organization\n')
        manifest = json.loads((self.root/'new'/ex.MANIFEST).read_text())
        del manifest['files'][self.name]
        (self.root/'new'/ex.MANIFEST).write_bytes(ex.canonical_json(manifest))
        (self.root/'new'/self.name).unlink()
        result = self.run_sync(target)
        self.assertEqual(result['warnings'], [{'path': self.name, 'reason': 'source deletion conflicts with target edit'}])
        self.assertTrue((target/self.name).exists())
        self.assertIn(self.name, self.state(target)['files'])
        before = self.snapshot(target)
        self.run_sync(target)
        self.assertEqual(before, self.snapshot(target))

    def test_missing_target_is_preserved_as_deletion_conflict(self):
        target = self.setup_pair()
        (target/self.name).unlink()
        self.assertEqual(self.run_sync(target)['warnings'], [{'path': self.name, 'reason': 'target deleted managed file'}])
        self.assertFalse((target/self.name).exists())
        self.assertEqual((target/'core/code.py').read_text(), 'version = 2\n')

    def test_no_base_and_binary_keep_target(self):
        for binary in (False, True):
            with self.subTest(binary=binary):
                if binary:
                    self.tearDown()
                    self.setUp()
                target = self.setup_pair(target_text='organization\n', incoming='upstream\n', with_history=False)
                if binary:
                    (target/self.name).write_bytes(b'\x00target')
                reason = 'binary target or source' if binary else 'no recoverable source base'
                self.assertEqual(self.run_sync(target)['warnings'], [{'path': self.name, 'reason': reason}])

    def test_merged_privacy_syntax_and_markers_refuse_before_mutation(self):
        for target_text in ('first\n\nmiddle\n\nlast\n\nAlice Private\n',
                            'first\n\nmiddle\n\nlast\n\n' + 'gh' + 'p_' + 'a1B2'*10 + '\n',
                            'first\n\nmiddle\n\nlast\n\n>>>>>>>malformed\n',
                            'first\n\nmiddle\n\nlast\n\n<<<<<<< unfinished\n'):
            target = self.setup_pair(target_text=target_text)
            before = self.snapshot(target)
            with self.assertRaises(ex.Refusal):
                self.run_sync(target)
            self.assertEqual(before, self.snapshot(target))
            self.tearDown()
            self.setUp()
        target = self.setup_pair('core/merge.py', 'x = 1\n\ny = 1\n', 'x = 1\n\nif\n', 'x = 2\n\ny = 1\n')
        before = self.snapshot(target)
        with self.assertRaises(ex.Refusal):
            self.run_sync(target)
        self.assertEqual(before, self.snapshot(target))

    def test_inventory_base_tampering_and_path_traversal_refused(self):
        target = self.setup_pair(target_text='organization\n\nmiddle\n\nlast\n')
        self.run_sync(target)
        state = self.state(target)
        for bases in ({self.name: 'tampered\n'}, {'../outside': self.base}):
            state['bases'] = bases
            (target/ex.MANIFEST).write_bytes(ex.canonical_json(state))
            with self.assertRaises(ex.Refusal):
                self.run_sync(target)

    def test_private_history_base_is_never_persisted(self):
        base = 'Alice Private\n\nmiddle\n\nlast\n'
        target = self.setup_pair(base=base, target_text='organization\n\nmiddle\n\nlast\n', incoming='public\n\nmiddle\n\nlast\n')
        result = self.run_sync(target)
        self.assertEqual(result['warnings'][0]['reason'], 'no recoverable source base')
        self.assertNotIn('Alice Private', (target/ex.MANIFEST).read_text())

    def test_collision_never_adopted_even_if_identical_and_later_changed(self):
        target = self.setup_pair()
        name = 'core/addition.py'
        self.replace_export('new', name, b'owned = 1\n')
        (target/name).write_bytes(b'owned = 1\n')
        self.assertEqual(self.run_sync(target)['warnings'][0]['path'], name)
        self.assertNotIn(name, self.state(target)['files'])
        before = self.snapshot(target)
        self.run_sync(target)
        self.assertEqual(before, self.snapshot(target))
        self.replace_export('new', name, b'owned = 2\n')
        self.run_sync(target)
        self.assertEqual((target/name).read_bytes(), b'owned = 1\n')
        self.assertEqual(self.state(target)['conflicts'][name]['incoming']['sha256'], ex.digest(b'owned = 2\n'))

    def test_modes_preserved_and_overlay_disappears_on_convergence(self):
        target = self.setup_pair()
        (target/self.name).chmod(0o755)
        self.replace_export('new', self.name, self.base.replace('first', 'upstream').encode())
        self.run_sync(target)
        self.assertEqual((target/self.name).stat().st_mode & 0o777, 0o755)
        self.assertIn(self.name, self.state(target)['bases'])
        (target/self.name).chmod(0o644)
        self.run_sync(target)
        self.assertNotIn(self.name, self.state(target)['bases'])

    def test_staging_race_and_symlink_parent_refused_before_mutation(self):
        target = self.setup_pair()
        original = sync.validate_tree

        def racing_validate(root):
            original(root)
            if root != self.root/'new':
                (target/self.name).write_text('race\n')
        with patch.object(sync, 'validate_tree', side_effect=racing_validate):
            with self.assertRaisesRegex(ex.Refusal, 'changed during staging'):
                self.run_sync(target)
        self.assertEqual((target/'core/code.py').read_text(), 'version = 1\n')
        shutil.rmtree(target/'core')
        (target/'core').symlink_to(self.src/'core', target_is_directory=True)
        with self.assertRaisesRegex(ex.Refusal, 'unsafe target parent'):
            self.run_sync(target)

    def test_v2_bases_cannot_contain_new_secret_or_target_owned_path(self):
        target = self.setup_pair(target_text='organization\n\nmiddle\n\nlast\n')
        self.run_sync(target)
        state = self.state(target)
        secret = 'gh' + 'p_' + 'a1B2'*10
        state['bases'][self.name] = secret
        state['files'][self.name]['sha256'] = ex.digest(secret.encode())
        (target/ex.MANIFEST).write_bytes(ex.canonical_json(state))
        with self.assertRaises(ex.Refusal):
            self.run_sync(target)
        state['bases'] = {}
        state['files']['.github/workflows/inject.yml'] = state['files'][self.name]
        (target/ex.MANIFEST).write_bytes(ex.canonical_json(state))
        with self.assertRaises(ex.Refusal):
            self.run_sync(target)


class DiagnosticsTests(unittest.TestCase):
    fake_publisher = fixtures.PublisherTests.fake_publisher

    def test_warnings_in_pr_and_log_and_actions_summary(self):
        with fixtures.tempfile.TemporaryDirectory() as d:
            summary = Path(d)/'summary.md'
            output = io.StringIO()
            result = {'changed': 1, 'removed': 0, 'managed': 2,
                      'warnings': [{'path': 'README.md', 'reason': 'overlapping text edits'}]}
            # fake_publisher patches synchronize itself; configure its return value there.
            with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(summary)}), redirect_stdout(output):
                calls = self.fake_publisher(sync_result=result)
            body = next(c[c.index('--body')+1] for c in calls if c[:3] == ['gh', 'pr', 'edit'])
            for text in (body, output.getvalue(), summary.read_text()):
                self.assertIn('README.md', text)
                self.assertIn('overlapping text edits', text)
                self.assertIn('not fully synchronized', text)
            self.assertTrue(any(c[0] == 'gitleaks' for c in calls))

    def test_noop_publisher_does_not_commit(self):
        calls = self.fake_publisher(noop=True, sync_result={'warnings': []})
        self.assertFalse(any(c[:2] == ['git', 'commit'] for c in calls))
        self.assertFalse(any(c[0] == 'gh' for c in calls))

    def test_retained_tree_gitleaks_failure_blocks_publication(self):
        calls = self.fake_publisher(scan_failure=True)
        self.assertTrue(any(c[0] == 'gitleaks' for c in calls))
        self.assertFalse(any(c[:2] in (['git', 'add'], ['git', 'commit'], ['git', 'push']) or c[0] == 'gh' for c in calls))

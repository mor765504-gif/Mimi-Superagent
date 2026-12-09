import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from adapters.research_export import mcp_server as rx


class LegacyBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base / 'profile'
        self.deleg = self.home / 'cache/delegation'
        self.deleg.mkdir(parents=True)
        self.ref = 'subagent-summary-fixture.txt'
        (self.deleg / self.ref).write_text('fixture report')
        self.outside = self.base / 'outside'
        self.outside.mkdir()
        self.env = mock.patch.dict(os.environ, RESEARCH_EXPORT_HOME=str(self.home))
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_input_symlink_ancestor(self):
        self.deleg.rename(self.outside / 'delegation')
        self.deleg.symlink_to(self.outside / 'delegation', target_is_directory=True)
        with self.assertRaises((rx.ExportError, OSError)):
            rx.research_export(refs=[self.ref])

    def test_output_symlink_ancestor(self):
        (self.home / 'cache/documents').symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises((rx.ExportError, OSError)):
            rx.research_export(refs=[self.ref])
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_leaf_swap_before_read(self):
        secret = self.outside / 'secret'
        secret.write_text('outside fixture')
        original = os.open
        original_read = Path.read_text
        swapped = False
        def swap():
            nonlocal swapped
            if not swapped:
                swapped = True
                (self.deleg / self.ref).unlink()
                (self.deleg / self.ref).symlink_to(secret)
        def opening(path, *args, **kwargs):
            if str(path) == self.ref:
                swap()
            return original(path, *args, **kwargs)
        def reading(path, *args, **kwargs):
            if path.name == self.ref:
                swap()
            return original_read(path, *args, **kwargs)
        with mock.patch.object(os, 'open', side_effect=opening), \
                mock.patch.object(Path, 'read_text', reading):
            with self.assertRaises((rx.ExportError, OSError)):
                rx.research_export(refs=[self.ref])

    def test_existing_zip_symlink_is_not_overwritten(self):
        target = self.outside / 'archive'
        target.write_bytes(b'preserve')
        root = self.home / 'cache/documents/research_export'
        root.mkdir(parents=True)
        (root / 'fixed_competitive_atlas.zip').symlink_to(target)
        with mock.patch.object(rx.time, 'strftime', return_value='fixed'):
            with self.assertRaises((rx.ExportError, OSError)):
                rx.research_export(refs=[self.ref])
        self.assertEqual(target.read_bytes(), b'preserve')

    def test_generated_zip_matches_files(self):
        result = rx.research_export(refs=[self.ref])
        with zipfile.ZipFile(result['zip']) as archive:
            self.assertIsNone(archive.testzip())
            for name in result['files']:
                self.assertEqual(archive.read(Path(result['zip']).stem + '/' + name),
                                 (Path(result['zip']).with_suffix('') / name).read_bytes())

    def test_input_parent_swap_uses_open_directory(self):
        original = os.open
        swapped = False
        def opening(path, *args, **kwargs):
            nonlocal swapped
            if str(path) == self.ref and not swapped:
                swapped = True
                self.deleg.rename(self.home / 'cache/old-delegation')
                self.deleg.symlink_to(self.outside, target_is_directory=True)
                (self.outside / self.ref).write_text('outside fixture')
            return original(path, *args, **kwargs)
        with mock.patch.object(os, 'open', side_effect=opening):
            result = rx.research_export(refs=[self.ref])
        with zipfile.ZipFile(result['zip']) as archive:
            report = next(name for name in archive.namelist() if '/reports/' in name)
            self.assertEqual(archive.read(report), b'fixture report')

    def test_output_parent_swap_rejects_media_path(self):
        original = os.open
        swapped = False
        def opening(path, *args, **kwargs):
            nonlocal swapped
            if str(path) == 'atlas.json' and not swapped:
                swapped = True
                root = self.home / 'cache/documents/research_export'
                root.rename(self.home / 'cache/documents/old-export')
                root.symlink_to(self.outside, target_is_directory=True)
            return original(path, *args, **kwargs)
        with mock.patch.object(os, 'open', side_effect=opening):
            with self.assertRaises((rx.ExportError, OSError)):
                rx.research_export(refs=[self.ref])
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_fifo_and_large_input_rejected(self):
        (self.deleg / self.ref).unlink()
        os.mkfifo(self.deleg / self.ref)
        with self.assertRaises(rx.ExportError):
            rx.research_export(refs=[self.ref])
        (self.deleg / self.ref).unlink()
        (self.deleg / self.ref).write_bytes(b'fixture')
        with mock.patch.object(rx, 'MAX_INPUT_BYTES', 3):
            with self.assertRaises(rx.ExportError):
                rx.research_export(refs=[self.ref])


class TrustedRootAliasTests(LegacyBoundaries):
    def setUp(self):
        super().setUp()
        self.alias = self.base / 'alias'
        self.alias.symlink_to(self.home, target_is_directory=True)
        os.environ['RESEARCH_EXPORT_HOME'] = str(self.alias)

    def test_trusted_root_alias_exports(self):
        result = rx.research_export(refs=[self.ref])
        self.assertTrue(Path(result['zip']).is_file())
        self.assertTrue(str(result['zip']).startswith(str(self.alias) + '/'))
        self.assertEqual(result['media'], 'MEDIA:' + result['zip'])
        with zipfile.ZipFile(result['zip']) as archive:
            self.assertIsNone(archive.testzip())
            report = next(name for name in archive.namelist() if '/reports/' in name)
            self.assertEqual(archive.read(report), b'fixture report')

    def test_trusted_prefix_alias_exports(self):
        prefix = self.base / 'prefix-alias'
        prefix.symlink_to(self.base, target_is_directory=True)
        os.environ['RESEARCH_EXPORT_HOME'] = str(prefix / 'profile')
        result = rx.research_export(refs=[self.ref])
        self.assertTrue(Path(result['zip']).is_file())

    def test_alias_retarget_keeps_writes_on_selected_root_and_rejects_media(self):
        other_deleg = self.outside / 'cache/delegation'
        other_deleg.mkdir(parents=True)
        (other_deleg / self.ref).write_text('outside fixture')
        original = os.open
        switched = False
        def opening(path, *args, **kwargs):
            nonlocal switched
            if str(path) == self.ref and not switched:
                switched = True
                self.alias.unlink()
                self.alias.symlink_to(self.outside, target_is_directory=True)
            return original(path, *args, **kwargs)
        with mock.patch.object(os, 'open', side_effect=opening):
            with self.assertRaises((rx.ExportError, OSError)):
                rx.research_export(refs=[self.ref])
        self.assertFalse((self.outside / 'cache/documents').exists())

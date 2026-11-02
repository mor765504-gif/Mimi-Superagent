"""Real descriptor/readback tests; mocks only select mutation windows."""
from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('mts_input_fd', HERE / 'plugin/__init__.py')
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
LIMIT = 64 * 1024 * 1024


class InputFDTests(unittest.TestCase):
    def setUp(self):
        # macOS /var is a symlink: fixtures use its physical path, while the
        # configured cache path under test must reject every symlink component.
        self.temp = tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve())
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.cache = self.base / 'documents'; self.cache.mkdir()
        self.inbox = self.base / 'inbox'; self.inbox.mkdir()
        self.outside = self.base / 'outside'; self.outside.mkdir()

    def source(self, name='input.txt', content=b'original fixture text'):
        path = self.cache / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def contents(self, imported):
        return [(self.inbox / Path(name).name).read_bytes() for name in imported]

    @contextmanager
    def at_open(self, path, mutate, *, after=False, legacy_path=None):
        """Intercept an open boundary, then delegate to the real OS operation.

        Path.open covers the vulnerable implementation for RED reproduction;
        os.open covers the descriptor implementation, without fake FDs/reads.
        """
        real_open, real_path_open = os.open, Path.open
        fired = []

        def matches(value, kwargs):
            return (os.fspath(value) == str(legacy_path or path) or
                    (kwargs.get('dir_fd') is not None and os.fspath(value) == path.name))

        def invoke(real, value, args, kwargs):
            trigger = not fired and matches(value, kwargs)
            if trigger and not after:
                fired.append(True); mutate()
            result = real(value, *args, **kwargs)
            if trigger and after:
                fired.append(True)
                try: mutate()
                except BaseException:
                    if isinstance(result, int): os.close(result)
                    else: result.close()
                    raise
            return result

        def open_fd(value, *args, **kwargs):
            return invoke(real_open, value, args, kwargs)

        def open_path(value, *args, **kwargs):
            return invoke(real_path_open, value, args, kwargs)

        with patch.object(plugin.os, 'open', side_effect=open_fd), patch.object(Path, 'open', open_path):
            yield
        self.assertTrue(fired, 'fixture mutation window was not exercised')

    def test_leaf_replaced_with_symlink_before_open_is_rejected(self):
        source = self.source()
        outside = self.outside / 'input.txt'; outside.write_bytes(b'outside fixture text')
        def replace():
            source.unlink(); source.symlink_to(outside)
        with self.at_open(source, replace):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(imported, [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_parent_replaced_with_symlink_before_open_cannot_escape(self):
        source = self.source('parent/input.txt')
        (self.outside / 'input.txt').write_bytes(b'outside fixture text')
        def replace():
            source.parent.rename(self.cache / 'held-parent')
            source.parent.symlink_to(self.outside, target_is_directory=True)
        # The old path open reaches the leaf through the replacement parent;
        # the descriptor implementation must reject the parent at its open.
        with self.at_open(source.parent, replace, legacy_path=source):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(imported, [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_open_parent_fd_survives_parent_path_replacement(self):
        source = self.source('parent/input.txt')
        (self.outside / 'input.txt').write_bytes(b'outside fixture text')
        def replace():
            source.parent.rename(self.cache / 'held-parent')
            source.parent.symlink_to(self.outside, target_is_directory=True)
        with self.at_open(source.parent, replace, after=True):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(self.contents(imported), [b'original fixture text'])

    def test_open_leaf_fd_survives_source_path_replacement(self):
        source = self.source()
        replacement = self.outside / 'replacement'; replacement.write_bytes(b'replacement fixture text')
        def replace(): os.replace(replacement, source)
        with self.at_open(source, replace, after=True):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(self.contents(imported), [b'original fixture text'])
        self.assertEqual(source.read_bytes(), b'replacement fixture text')

    def test_cache_root_symlink_and_symlink_ancestor_are_rejected(self):
        source = self.source()
        alias = self.base / 'alias'; alias.symlink_to(self.cache, target_is_directory=True)
        parent_alias = self.base / 'parent-alias'; parent_alias.symlink_to(self.base, target_is_directory=True)
        for root in (alias, parent_alias / 'documents'):
            with self.subTest(root=root):
                self.assertEqual(plugin.stage_documents(str(root / source.name), root, self.inbox), [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_open_cache_fd_survives_cache_path_replacement(self):
        source = self.source()
        (self.outside / source.name).write_bytes(b'outside fixture text')
        def replace():
            self.cache.rename(self.base / 'held-cache')
            self.cache.symlink_to(self.outside, target_is_directory=True)
        with self.at_open(self.cache, replace, after=True):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(self.contents(imported), [b'original fixture text'])

    def test_cache_root_replaced_with_symlink_before_open_is_rejected(self):
        source = self.source()
        (self.outside / source.name).write_bytes(b'outside fixture text')
        def replace():
            self.cache.rename(self.base / 'held-cache')
            self.cache.symlink_to(self.outside, target_is_directory=True)
        with self.at_open(self.cache, replace):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(imported, [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_configured_root_with_parent_traversal_is_rejected(self):
        source = self.source()
        root = self.cache / '..' / 'documents'
        self.assertEqual(plugin.stage_documents(str(root / source.name), root, self.inbox), [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_dotdot_and_sandbox_paths_are_rejected(self):
        source = self.source()
        self.source('sandbox/artifact.txt')
        messages = [f'{self.cache}/../documents/{source.name}',
                    f'{self.cache}/nested/../{source.name}',
                    f'{self.cache}/sandbox/../{source.name}',
                    f'{self.cache}/sandbox/artifact.txt']
        (self.cache / 'nested').mkdir()
        for message in messages:
            with self.subTest(message=message):
                self.assertEqual(plugin.stage_documents(message, self.cache, self.inbox), [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_fifo_and_directory_rejected_without_hanging(self):
        # A subprocess timeout bounds the regression even if a future open
        # drops O_NONBLOCK; no writer is attached to this real FIFO.
        fifo = self.cache / 'pipe'; os.mkfifo(fifo)
        directory = self.cache / 'folder'; directory.mkdir()
        script = ('import importlib.util, sys; from pathlib import Path; '
                  's=importlib.util.spec_from_file_location("fixture", sys.argv[1]); '
                  'p=importlib.util.module_from_spec(s); s.loader.exec_module(p); '
                  'print(p.stage_documents(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])))')
        result = subprocess.run([sys.executable, '-B', '-c', script, str(HERE / 'plugin/__init__.py'),
                                 f'{fifo} {directory}', str(self.cache), str(self.inbox)],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '[]')
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_growth_after_fstat_is_rejected_and_temp_removed(self):
        source = self.source()
        real_fstat = os.fstat
        identity = source.stat()
        grown = []
        def grow(fd):
            info = real_fstat(fd)
            if not grown and (info.st_dev, info.st_ino) == (identity.st_dev, identity.st_ino):
                grown.append(True)
                with source.open('ab') as stream:
                    for _ in range(64): stream.write(b'x' * (1024 * 1024))
            return info
        with patch.object(plugin.os, 'fstat', side_effect=grow):
            imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertTrue(grown)
        self.assertGreater(source.stat().st_size, LIMIT)
        self.assertEqual(imported, [])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_exact_limit_is_accepted_but_oversize_is_rejected(self):
        source = self.source()
        with source.open('wb') as stream:
            for _ in range(64): stream.write(b'x' * (1024 * 1024))
        imported = plugin.stage_documents(str(source), self.cache, self.inbox)
        self.assertEqual(imported, ['/inbox/input.txt'])
        with (self.inbox / 'input.txt').open('rb') as stream:
            for _ in range(64): self.assertEqual(stream.read(1024 * 1024), b'x' * (1024 * 1024))
            self.assertEqual(stream.read(1), b'')
        with source.open('ab') as stream: stream.write(b'x')
        self.assertEqual(plugin.stage_documents(str(source), self.cache, self.inbox), [])
        self.assertEqual([p.name for p in self.inbox.iterdir()], ['input.txt'])


if __name__ == '__main__': unittest.main()

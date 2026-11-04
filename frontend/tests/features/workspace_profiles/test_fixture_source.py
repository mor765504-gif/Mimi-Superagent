import tempfile
import unittest
from pathlib import Path
from fixture_source import runtime_source

class FixtureSourceTests(unittest.TestCase):
    def test_default_is_ui_paired_repository(self):
        self.assertEqual(runtime_source('/tmp/project/frontend', {}), (Path('/tmp/project').resolve(), 'paired-repository'))
    def test_override_is_explicit_and_absolute(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(runtime_source('/tmp/project/frontend', {'UI26_PROFILE_RUNTIME_ROOT':tmp}), (Path(tmp).resolve(), 'explicit-override'))
        with self.assertRaisesRegex(ValueError, 'absolute'):
            runtime_source('/tmp/project/frontend', {'UI26_PROFILE_RUNTIME_ROOT':'../sibling'})

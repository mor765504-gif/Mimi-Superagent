import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import tools

class ToolTests(unittest.TestCase):
    def test_changed_tool_removed_from_path_without_hiding_other_tools(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);home=root/'home';home.mkdir(mode=0o700)
            node=root/'node';node.write_text('#!/bin/sh\necho v1\n');node.chmod(0o700)
            ff=root/'ffmpeg';ff.write_text('#!/bin/sh\necho ffmpeg-1\n');ff.chmod(0o700)
            tools.register(home,{'node':str(node),'ffmpeg':str(ff)})
            before=tools.status(home);self.assertEqual(before['required_missing'],[])
            node.write_text('#!/bin/sh\necho changed\n');node.chmod(0o700)
            after=tools.status(home);self.assertEqual(after['required_missing'],['node'])
            self.assertIn('node',after['invalid']);self.assertNotIn('/paths/node',after['path'])
            self.assertIn('/paths/ffmpeg',after['path'])
    def test_discovery_keeps_explicit_selection(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);home=root/'home';home.mkdir(mode=0o700)
            chosen=root/'chosen';chosen.write_text('#!/bin/sh\necho chosen\n');chosen.chmod(0o700)
            candidate=root/'.local/opt/node/bin/node';candidate.parent.mkdir(parents=True);candidate.write_text('#!/bin/sh\necho candidate\n');candidate.chmod(0o700)
            tools.register(home,{'node':str(chosen)})
            with patch.object(Path,'home',return_value=root):
                result=tools.discover(home)
            self.assertEqual(result['tools']['node']['path'],str(chosen.resolve()))

    def test_private_config_and_foreign_slot_are_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);home=root/'home';home.mkdir(mode=0o700)
            node=root/'node';node.write_text('#!/bin/sh\necho v1\n');node.chmod(0o700)
            tools.register(home,{'node':str(node)})
            slot=home/'tools/paths/node';(slot/'unverified').write_text('x')
            self.assertIn('node',tools.status(home)['invalid'])
            (home/'tools/config.json').chmod(0o644)
            with self.assertRaisesRegex(ValueError,'private_tool_config_required'):tools.status(home)

    def test_cua_driver_discovery_prefers_mimi_private_runtime_bin(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);home=root/'home';home.mkdir(mode=0o700)
            rt_bin=home/'runtime/bin';rt_bin.mkdir(parents=True,mode=0o700)
            cua=rt_bin/'cua-driver'
            cua.write_text('#!/bin/sh\necho "cua-driver 0.62.1"\n')
            cua.chmod(0o700)
            with patch.object(Path,'home',return_value=root):
                result=tools.discover(home)
            self.assertIn('cua-driver',result['tools'])
            self.assertEqual(result['tools']['cua-driver']['path'],str(cua.resolve()))
            self.assertEqual(result['hermes_cua_driver_cmd'],str(cua.resolve()))
            self.assertTrue(result['cua_driver']['installed'])
            self.assertTrue(result['cua_driver']['registered'])
            self.assertIn('/paths/cua-driver',result['path'])

    def test_limactl_discovered_and_legacy_browser_tools_retired(self):
        self.assertNotIn('agent-browser',tools.ALLOWED)
        self.assertNotIn('browser-use',tools.ALLOWED)
        self.assertIn('limactl',tools.ALLOWED)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);home=root/'home';home.mkdir(mode=0o700)
            self.assertIn('limactl',tools.status(home)['optional_missing'])
            fake_bin=root/'.local/bin';fake_bin.mkdir(parents=True)
            lima=fake_bin/'limactl';lima.write_text('#!/bin/sh\necho "limactl version 1.0.0"\n');lima.chmod(0o700)
            ab=fake_bin/'agent-browser';ab.write_text('#!/bin/sh\necho 1.0\n');ab.chmod(0o700)
            with self.assertRaisesRegex(ValueError,'unknown_tool'):
                tools.register(home,{'agent-browser':str(ab)})
            with patch.object(Path,'home',return_value=root):
                result=tools.discover(home)
            self.assertIn('limactl',result['tools'])
            self.assertEqual(result['tools']['limactl']['path'],str(lima.resolve()))
            self.assertNotIn('limactl',result['optional_missing'])
if __name__=='__main__':unittest.main()

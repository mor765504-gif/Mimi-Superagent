import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os

ROOT=Path(__file__).resolve().parent

def load(name):
    spec=importlib.util.spec_from_file_location('mimi_'+name,ROOT/(name+'.py'))
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

installer=load('install'); release=load('release')

class PackageTests(unittest.TestCase):
    def test_installer_accepts_retained_previous_and_keeps_current(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); apps=root/'apps';apps.mkdir()
            old=root/'Mimi.previous-test.app';(old/'Contents/MacOS').mkdir(parents=True)
            (old/'Contents/MacOS/Mimi').write_text('old');(old/'Contents/Info.plist').write_text('plist')
            current=apps/'Mimi.app';current.mkdir();(current/'marker').write_text('current')
            state=root/'state';state.write_text('keep')
            target,previous=installer.install(old,apps)
            self.assertEqual((target/'Contents/MacOS/Mimi').read_text(),'old')
            self.assertEqual((previous/'marker').read_text(),'current')
            self.assertEqual(state.read_text(),'keep')
    def test_readonly_signed_tree_failed_install_cleans_staging(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);apps=root/'apps';apps.mkdir();app=root/'Mimi.app'
            (app/'Contents/MacOS').mkdir(parents=True)
            (app/'Contents/MacOS/Mimi').write_text('new');(app/'Contents/Info.plist').write_text('plist')
            locked=app/'Contents/Resources/source/locked';locked.mkdir(parents=True);(locked/'file').write_text('content');locked.chmod(0o500)
            old=apps/'Mimi.app';old.mkdir();(old/'marker').write_text('old')
            rename=os.rename
            def fail(src,dst):
                if Path(src).name=='Mimi.app' and '.mimi-install-' in str(src):raise OSError('injected')
                return rename(src,dst)
            try:
                with patch.object(installer.os,'rename',side_effect=fail):
                    with self.assertRaisesRegex(OSError,'injected'):installer.install(app,apps)
                self.assertEqual((old/'marker').read_text(),'old')
                self.assertEqual(list(apps.glob('.mimi-install-*')),[])
            finally:locked.chmod(0o700)

    def test_mismatched_kernel_blocks_upgrade_without_changing_state(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);(root/'runtime/bin').mkdir(parents=True);(root/'state/kernel').mkdir(parents=True)
            py=root/'runtime/bin/python3';py.write_text('fixture');py.chmod(0o700)
            (root/'state/kernel/run_agent.py').write_text('kernel')
            (root/'state/mimi-setup.json').write_text(json.dumps({'kernel_commit':'old'}))
            (root/'config.json').write_text('keep')
            with self.assertRaisesRegex(ValueError,'kernel_pin_mismatch'):
                release.check_runtime_compatibility(root,{'kernel_commit':'new','requirements':''})
            self.assertEqual((root/'config.json').read_text(),'keep')

    def test_shell_only_package_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);(root/'release-manifest.json').write_text(json.dumps({'kind':'paired-source-runtime-setup-required'}))
            with self.assertRaisesRegex(ValueError,'complete_paired_source_required'):release.check_package(root)
    def test_source_digest_tracks_content_and_paths(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/'a';p.write_text('one');before=release.digest_tree(root)
            p.write_text('two');self.assertNotEqual(before,release.digest_tree(root))
            p.rename(root/'b');self.assertNotEqual(before,release.digest_tree(root))

    def test_dependency_report_includes_cua_driver_pin_and_diagnostics(self):
        report=release.dependency_report(None)
        self.assertIn('cua-driver',report['tools'])
        self.assertIsInstance(report['cua_driver'],dict)
        self.assertEqual(report['cua_driver']['pinned_version'],'0.62.1')
        self.assertEqual(report['cua_driver']['license'],'MIT')
        self.assertIn(report['cua_driver']['state'],('missing','degraded','healthy','unverified','unsupported','incompatible'))
if __name__=='__main__':unittest.main()

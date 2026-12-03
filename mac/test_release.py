import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os
import subprocess
import sys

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

    def test_export_filters_only_pinned_host_aliases_and_verifies_derivation(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); source=root/'source'; source.mkdir()
            (source/'keep').write_bytes(b'preserve bytes')
            (source/'relative').symlink_to('keep')
            for rel,target in release.HOST_ALIASES.items():
                link=source/rel;link.parent.mkdir(parents=True,exist_ok=True);link.symlink_to(target)
            before=release.digest_tree(source)
            output=root/'export'
            derivation=release.export_source(source,output)
            self.assertEqual(before,release.digest_tree(source))
            self.assertEqual(len(derivation['omitted_symlinks']),2)
            self.assertEqual(derivation['input_entries'],release.digest_tree(output)[1]+2)
            self.assertEqual((output/'keep').read_bytes(),b'preserve bytes')
            self.assertEqual(os.readlink(output/'relative'),'keep')
            for rel in release.HOST_ALIASES:self.assertFalse((output/rel).is_symlink())
            release.verify_derivation(output,derivation)
            (output/'keep').write_text('tampered')
            with self.assertRaisesRegex(ValueError,'source_derivation_mismatch'):
                release.verify_derivation(output,derivation)

    def test_export_rejects_unexpected_unsafe_links_before_writing(self):
        cases=[('other','/etc/hosts'),('other','../outside'),('other','missing'),
               ('other','other'),(next(iter(release.HOST_ALIASES)),'/unexpected')]
        for rel,target in cases:
            with self.subTest(rel=rel,target=target),tempfile.TemporaryDirectory() as t:
                root=Path(t);source=root/'source';source.mkdir();(root/'outside').write_text('keep')
                link=source/rel;link.parent.mkdir(parents=True,exist_ok=True);link.symlink_to(target)
                with self.assertRaisesRegex(ValueError,'unsafe_source_link|unexpected_host_alias'):
                    release.export_source(source,root/'export')
                self.assertFalse((root/'export').exists())
                self.assertEqual((root/'outside').read_text(),'keep')

    def test_export_rejects_git_metadata_and_preserves_unrelated_files(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir()
            (source/'.git').write_text('gitdir: elsewhere')
            with self.assertRaisesRegex(ValueError,'git_metadata_in_source'):
                release.export_source(source,root/'export')
            (source/'.git').unlink()
            (source/'unrelated').write_text('retain');(source/'empty').mkdir()
            derivation=release.export_source(source,root/'export')
            self.assertEqual(derivation['omitted_symlinks'],[])
            self.assertEqual(release.digest_tree(source),release.digest_tree(root/'export'))
            release.verify_derivation(root/'export',derivation)

    def test_export_rejects_unreadable_directories_without_dropping_contents(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir();hidden=source/'hidden';hidden.mkdir()
            (hidden/'keep').write_text('keep');hidden.chmod(0)
            try:
                if os.access(hidden,os.R_OK):self.skipTest('directory permissions bypassed by host')
                with self.assertRaises(PermissionError):release.export_source(source,root/'export')
                self.assertFalse((root/'export').exists())
            finally:hidden.chmod(0o700)

    def test_export_detects_input_changes_during_copy(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir();(source/'keep').write_text('before')
            copy=release.shutil.copyfile
            def mutate(src,dst):
                result=copy(src,dst);Path(src).write_text('after');return result
            with patch.object(release.shutil,'copyfile',side_effect=mutate):
                with self.assertRaisesRegex(ValueError,'source_changed_during_export'):
                    release.export_source(source,root/'export')

    @unittest.skipUnless(sys.platform=='darwin','macOS resource-fork regression')
    def test_export_copies_bytes_and_modes_without_resource_fork(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir();file=source/'executable'
            file.write_text('source bytes');file.chmod(0o755)
            subprocess.run(['/usr/bin/xattr','-w','com.apple.ResourceFork','host metadata',str(file)],check=True)
            derivation=release.export_source(source,root/'export')
            copied=root/'export/executable'
            self.assertEqual(copied.read_bytes(),file.read_bytes())
            self.assertEqual(copied.stat().st_mode & 0o777,0o755)
            self.assertNotIn('com.apple.ResourceFork',subprocess.check_output(['/usr/bin/xattr',str(copied)],text=True))
            self.assertEqual(subprocess.check_output(['/usr/bin/xattr','-p','com.apple.ResourceFork',str(file)],text=True).strip(),'host metadata')
            release.verify_derivation(root/'export',derivation)

    def test_derivation_rejects_unapproved_or_duplicate_exclusions(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir()
            derivation=release.export_source(source,root/'export')
            alias,target=next(iter(release.HOST_ALIASES.items()))
            for removed in [[['anything','link','/absolute']],
                            [[alias,'link',target],[alias,'link',target]]]:
                with self.subTest(removed=removed),self.assertRaisesRegex(ValueError,'source_derivation_mismatch'):
                    release.verify_derivation(root/'export',dict(derivation,omitted_symlinks=removed))

    def test_dependency_report_includes_cua_driver_pin_and_diagnostics(self):
        report=release.dependency_report(None)
        self.assertIn('cua-driver',report['tools'])
        self.assertIn('limactl',report['tools'])
        self.assertNotIn('agent-browser',report['tools'])
        self.assertNotIn('browser-use',report['tools'])
        self.assertNotIn('browser_apps',report)
        self.assertIsInstance(report['cua_driver'],dict)
        self.assertEqual(report['cua_driver']['pinned_version'],'0.62.1')
        self.assertEqual(report['cua_driver']['license'],'MIT')
        self.assertIn(report['cua_driver']['state'],('missing','degraded','healthy','unverified','unsupported','incompatible'))

    def test_stop_managed_cua_before_swap_supports_paired_layouts(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            mimi_home=root/'mimi_home'
            (mimi_home/'runtime/cua-driver/daemons').mkdir(parents=True)
            app=root/'Mimi.app'
            bundle=app/'Contents/Resources/source/backend/deploy/mimi_cli/cua_driver_bundle.py'
            bundle.parent.mkdir(parents=True)
            bundle.write_text('called=[]\ndef stop_managed_daemons(rt):\n    called.append(str(rt))\n    return {"stopped": 0, "runtime": str(rt)}\n')
            result=installer.stop_managed_cua_before_swap(mimi_home,source=app)
            self.assertEqual(result,{'stopped':0,'runtime':str((mimi_home/'runtime').resolve())})

    def test_dependency_report_resolves_cua_driver_in_paired_and_packaged_release_layouts(self):
        import importlib.util
        import shutil
        src_mac=Path(__file__).resolve().parent
        src_cua=src_mac.parent/'deploy/mimi_cli/cua_driver_bundle.py'
        for layout_name, cua_rel in (
            ('paired_repo', Path('backend/deploy/mimi_cli/cua_driver_bundle.py')),
            ('packaged_app', Path('Mimi.app/Contents/Resources/source/backend/deploy/mimi_cli/cua_driver_bundle.py')),
        ):
            with self.subTest(layout=layout_name), tempfile.TemporaryDirectory() as t:
                root=Path(t)
                mac_dir=root/'mac'; mac_dir.mkdir(parents=True)
                shutil.copy2(src_mac/'release.py', mac_dir/'release.py')
                shutil.copy2(src_mac/'tools.py', mac_dir/'tools.py')
                shutil.copy2(src_mac/'install.py', mac_dir/'install.py')
                dst_cua=root/cua_rel
                dst_cua.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_cua, dst_cua)
                # Ensure no legacy top-level deploy/ exists in this simulated release layout
                self.assertFalse((root/'deploy').exists())

                spec=importlib.util.spec_from_file_location(f'mimi_release_{layout_name}', mac_dir/'release.py')
                mod=importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                report=mod.dependency_report(None)
                self.assertIsInstance(report['cua_driver'], dict, f'cua_driver diagnostic missing in {layout_name} layout')
                self.assertEqual(report['cua_driver']['pinned_version'], '0.62.1')
                self.assertEqual(report['cua_driver']['license'], 'MIT')
                self.assertIn(report['cua_driver']['state'], ('missing','degraded','healthy','unverified','unsupported','incompatible'))

    def test_export_omits_historical_deliveries_for_notarization(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir()
            (source/'keep').write_text('runtime')
            hist=source/'deliveries/rc4-old';hist.mkdir(parents=True)
            (hist/'Mimi-Mac-old.tar.gz').write_bytes(b'nested-unsigned-binary')
            derivation=release.export_source(source,root/'export')
            self.assertEqual(derivation['policy'],'mac-host-aliases-v2')
            self.assertFalse((root/'export/deliveries').exists())
            self.assertEqual((root/'export/keep').read_text(),'runtime')
            self.assertTrue(any(e[0]=='deliveries/rc4-old/Mimi-Mac-old.tar.gz' for e in derivation['omitted_paths']))
            release.verify_derivation(root/'export',derivation)
            # Tampering an omitted_paths entry outside deliveries/ must fail closed
            bad=dict(derivation,omitted_paths=[['other/file','file','0'*64]])
            with self.assertRaisesRegex(ValueError,'source_derivation_mismatch'):
                release.verify_derivation(root/'export',bad)

    def test_mimi_swift_typechecks_for_macos_12_deployment_target(self):
        if sys.platform!='darwin': self.skipTest('macOS only')
        swift=Path(__file__).resolve().parent/'Mimi.swift'
        p=subprocess.run(['xcrun','swiftc','-target','arm64-apple-macos12.0','-typecheck',str(swift)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr)
if __name__=='__main__':unittest.main()

import importlib.util
import os
import json
import subprocess
import sys
from pathlib import Path
import struct
import zlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend' if (ROOT / 'backend').is_dir() else ROOT
def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result

installer = module('mimi_install', ROOT/'mac/install.py')
exporter = module('mimi_export', ROOT/'tools/public_release/export_candidate.py')

class ReleaseMacTests(unittest.TestCase):
    def test_update_failure_restores_old_app_and_preserves_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root/'source/Mimi.app'; dest = root/'apps'; dest.mkdir()
            (source/'Contents/MacOS').mkdir(parents=True)
            (source/'Contents/MacOS/Mimi').write_text('new')
            (source/'Contents/Info.plist').write_text('info')
            old = dest/'Mimi.app'; old.mkdir(); (old/'marker').write_text('old')
            state = root/'state'; state.mkdir(); (state/'data').write_text('keep')
            rename = os.rename
            def fail_install(src, target):
                if Path(src).name == 'Mimi.app' and '.mimi-install-' in str(src):
                    raise OSError('synthetic install failure')
                return rename(src, target)
            with patch.object(installer.os, 'rename', side_effect=fail_install):
                with self.assertRaises(OSError): installer.install(source, dest)
            self.assertEqual((old/'marker').read_text(), 'old')
            self.assertEqual((state/'data').read_text(), 'keep')

    def test_first_run_validation_and_recovery_preserve_old_values(self):
        onboarding = module('mimi_onboarding_test', BACKEND/'deploy/mimi_cli/mimi_onboarding.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); root.chmod(0o700)
            (root/'mimi-setup.json').write_text('{}')
            (root/'authority').mkdir(mode=0o700)
            config = root/'config.json'; config.write_text(json.dumps({'version': 1, 'provider': 'partial'})); config.chmod(0o600)
            workspace = root/'workspace'; workspace.mkdir()
            service = onboarding.Onboarding(root, config)
            invalid = dict(provider='test', model='model', credential='secret', workspace=str(root/'missing'))
            with self.assertRaises((ValueError, OSError)): service.configure(invalid)
            self.assertEqual(json.loads(config.read_text())['provider'], 'partial')
            invalid['workspace'] = str(workspace)
            service.configure(invalid)
            self.assertTrue(service.status()['configured'])
            self.assertEqual(len(list(root.glob('config.json.recovery-*'))), 1)
            self.assertEqual((Path(json.loads(config.read_text())['provider_key_file']).stat().st_mode & 0o777), 0o600)
            with self.assertRaisesRegex(ValueError, 'configuration_already_started'): service.configure(invalid)

    def test_notification_bridge_uses_main_frame_and_native_permission(self):
        source = (ROOT/'mac/Mimi.swift').read_text()
        self.assertIn('forMainFrameOnly: true', source)
        self.assertIn('guard message.frameInfo.isMainFrame', source)
        self.assertIn('message.frameInfo.securityOrigin.port == 18260', source)
        self.assertIn('requestAuthorization(options: [.alert, .sound])', source)
        self.assertIn('settings.authorizationStatus == .authorized', source)
        self.assertIn('NSSavePanel()', source)
        self.assertIn('NSOpenPanel()', source)

    def test_brand_png_preserves_image_data_and_strips_metadata(self):
        def chunks(data):
            i=8; out=[]
            while i < len(data):
                size=struct.unpack('>I',data[i:i+4])[0]; kind=data[i+4:i+8]
                out.append((kind,data[i+8:i+8+size])); i += size+12
            return out
        raw=(ROOT/'frontend/web/assets/mimi/pixel-idle.png').read_bytes()
        # Exercise metadata stripping with a synthetic CRC-valid chunk, independent of retired artwork.
        kind=b'iTXt'; payload=b'Comment\x00\x00\x00\x00\x00test metadata'
        chunk=struct.pack('>I',len(payload))+kind+payload+struct.pack('>I',zlib.crc32(kind+payload)&0xffffffff)
        raw=raw[:33]+chunk+raw[33:]
        before=chunks(raw); after=chunks(exporter.strip_png_metadata(raw))
        self.assertEqual([x for x in before if x[0] == b'IDAT'], [x for x in after if x[0] == b'IDAT'])
        self.assertTrue(any(x[0] in (b'eXIf', b'iTXt') for x in before))
        self.assertFalse(any(x[0] in (b'eXIf', b'iTXt') for x in after))
        corrupted = bytearray(raw); corrupted[-1] ^= 1
        with self.assertRaises(exporter.Blocked): exporter.strip_png_metadata(corrupted)

if __name__ == '__main__': unittest.main()

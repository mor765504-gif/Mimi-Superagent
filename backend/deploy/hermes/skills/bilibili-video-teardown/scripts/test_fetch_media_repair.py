"""F11: real isolated files and subprocess mux fixture; no network/cookies."""
import importlib.util
import json
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('bili_fetch_repair', Path(__file__).with_name('fetch.py'))
fetch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fetch)
VIDEO = b'\x00\x00\x00\x18ftypisomfixture-video-track'
AUDIO = b'fixture-audio-track'


class FetchMediaRepairTests(unittest.TestCase):
    def run_fetch(self, mode):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        base = Path(tmp.name); out = base / 'output files'
        # A real executable fixture reads both actual input files; it never uses
        # ffmpeg discovery, downloads, credentials or a provider connection.
        muxer = base / 'mux-fixture.py'
        muxer.write_text('import pathlib, sys\n'
            'args=sys.argv[1:]\n'
            'v=pathlib.Path(args[args.index("-i")+1]).read_bytes()\n'
            'a=pathlib.Path(args[args.index("-i", args.index("-i")+1)+1]).read_bytes()\n'
            'assert v == ' + repr(VIDEO) + '\nassert a == ' + repr(AUDIO) + '\n'
            'pathlib.Path(args[-1]).write_bytes(' + (repr(VIDEO + AUDIO) if mode == 'success' else "b'partial'") + ')\n'
            'sys.exit(' + ('0' if mode in ('success', 'invalid') else '9') + ')\n')
        exe = base / 'ffmpeg-fixture'
        exe.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' ' + shlex.quote(str(muxer)) + ' "$@"\n')
        exe.chmod(0o755)
        def download(url, path, cookie):
            Path(path).write_bytes(VIDEO if url == 'fixture-video' else AUDIO)
            if mode == 'download-failure' and url == 'fixture-video': raise OSError('fixture download failure')
            return Path(path).stat().st_size
        play = dict(data=dict(quality=80, dash=dict(video=[dict(baseUrl='fixture-video', id=80, codecs='avc1', width=10, height=10)],
                                                  audio=[dict(baseUrl='fixture-audio', id=1, codecs='mp4a')])) )
        logs = []
        with patch.object(fetch, 'resolve_cookie', return_value=('', 'fixture')), \
             patch.object(fetch, 'normalize', return_value=('BVfixture', 1)), \
             patch.object(fetch, 'api', return_value=dict(code=0, data=dict(aid=1, cid=2, duration=10, pages=[dict(cid=2)]))), \
             patch.object(fetch, 'http', side_effect=AssertionError('network prohibited')), \
             patch.object(fetch, 'get_streams', return_value=(play, dict(mode='dash'))), \
             patch.object(fetch, 'download', side_effect=download), \
             patch.object(fetch, 'ffmpeg', return_value=None if mode == 'missing' else str(exe)), \
             patch.object(fetch, 'log', side_effect=logs.append), \
             patch.object(sys, 'argv', ['fetch.py', 'fixture', '--out', str(out), '--no-danmaku', '--no-subtitle']):
            if mode == 'download-failure':
                with self.assertRaisesRegex(OSError, 'fixture download failure'): fetch.main()
                code = None
            else: code = fetch.main()
        return out, code, '\n'.join(logs)

    def test_failed_missing_and_invalid_mux_retain_actual_video_and_failure(self):
        for mode in ('failed', 'missing', 'invalid'):
            with self.subTest(mode=mode):
                out, code, log = self.run_fetch(mode)
                self.assertEqual(code, 4)
                fallback = out / 'video_noaudio.mp4'
                self.assertEqual(fallback.read_bytes(), VIDEO)
                self.assertTrue(fetch.is_mp4(str(fallback)))
                self.assertIn(str(fallback), log)
                command = next(line for line in log.splitlines() if line.startswith('抽帧：'))
                args = shlex.split(command.removeprefix('抽帧：'))
                self.assertEqual(Path(args[2]), fallback)
                self.assertTrue(Path(args[2]).is_file())
                self.assertFalse((out / '.v.m4s').exists())
                self.assertFalse((out / '.a.m4s').exists())
                self.assertFalse((out / 'meta.json').exists())

    def test_success_keeps_mux_output_and_cleans_tracks(self):
        out, code, log = self.run_fetch('success')
        self.assertEqual(code, 0)
        self.assertEqual((out / 'video.mp4').read_bytes(), VIDEO + AUDIO)
        self.assertFalse((out / 'video_noaudio.mp4').exists())
        self.assertFalse((out / '.v.m4s').exists())
        self.assertFalse((out / '.a.m4s').exists())
        self.assertEqual(json.loads((out / 'meta.json').read_text())['bvid'], 'BVfixture')
        command = next(line for line in log.splitlines() if line.startswith('下一步：'))
        args = shlex.split(command.removeprefix('下一步：'))
        self.assertEqual(Path(args[2]), out / 'video.mp4')
        self.assertTrue(Path(args[2]).is_file())

    def test_partial_download_is_not_advertised_as_fallback(self):
        out, _, log = self.run_fetch('download-failure')
        self.assertFalse((out / 'video_noaudio.mp4').exists())
        self.assertFalse((out / '.v.m4s').exists())
        self.assertNotIn('抽帧：', log)

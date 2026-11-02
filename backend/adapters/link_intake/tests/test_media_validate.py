"""Actual bytes and nullable completeness; generated media are test-only."""
import importlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

FFMPEG = os.environ.get('MEDIA_TEST_FFMPEG') or shutil.which('ffmpeg')
FFPROBE = os.environ.get('MEDIA_TEST_FFPROBE') or shutil.which('ffprobe')


class ValidationTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.media_validate'),
                             'actual media validation module is missing')
        return importlib.import_module('adapters.link_intake.media_validate')

    @unittest.skipUnless(FFMPEG and FFPROBE, 'ffmpeg/ffprobe integration tools required')
    def test_actual_av_decode_hash_and_required_audio(self):
        media = self.module()
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw)/'video.mp4'
            subprocess.run([FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=c=blue:s=32x32:r=10:d=0.4', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=0.4', '-c:v', 'libx264', '-c:a', 'aac',
                            '-movflags', '+faststart', str(path)], check=True)
            result = media.validate_media(path, kind='video', audio_expected=True,
                         deadline=time.monotonic()+10, ffmpeg=FFMPEG, ffprobe=FFPROBE)
            self.assertEqual(result['decode_status'], 'ok')
            self.assertTrue(result['audio_observed'])
            self.assertEqual(result['bytes'], path.stat().st_size)
            self.assertEqual(len(result['sha256']), 64)
            self.assertGreater(result['duration'], 0)
            with self.assertRaisesRegex(media.MediaValidationError,'duration_mismatch'):
                media.validate_media(path,kind='video',audio_expected=True,expected_duration=20,
                    deadline=time.monotonic()+10,ffmpeg=FFMPEG,ffprobe=FFPROBE)

    @unittest.skipUnless(FFMPEG and FFPROBE, 'ffmpeg/ffprobe integration tools required')
    def test_real_silent_video_keeps_unknown_separate_from_silent(self):
        media = self.module()
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'silent.mp4'
            subprocess.run([FFMPEG,'-nostdin','-v','error','-f','lavfi','-i',
                            'color=c=black:s=32x32:r=10:d=0.4','-c:v','libx264',str(path)],check=True)
            for expected in (False,None):
                result=media.validate_media(path,kind='video',audio_expected=expected,
                    deadline=time.monotonic()+10,ffmpeg=FFMPEG,ffprobe=FFPROBE)
                self.assertEqual(result['audio_expected'], expected)
                self.assertFalse(result['audio_observed'])
            with self.assertRaisesRegex(media.MediaValidationError,'audio_missing'):
                media.validate_media(path,kind='video',audio_expected=True,
                    deadline=time.monotonic()+10,ffmpeg=FFMPEG,ffprobe=FFPROBE)

    def test_image_actual_decode_rejects_html_and_corrupt_bytes(self):
        media=self.module()
        from PIL import Image
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'image'
            Image.new('RGB',(16,12),'red').save(path,format='PNG')
            result=media.validate_media(path,kind='image',deadline=time.monotonic()+10)
            self.assertEqual((result['mime'],result['width'],result['height']),('image/png',16,12))
            path.write_bytes(b'<html>not an image</html>')
            with self.assertRaises(media.MediaValidationError):
                media.validate_media(path,kind='image',deadline=time.monotonic()+10)

    def test_deadline_is_checked_before_opening_tools(self):
        media=self.module()
        with self.assertRaisesRegex(media.MediaValidationError,'timeout'):
            media.validate_media(Path('/does/not/exist'),kind='video',deadline=time.monotonic()-1)

    def test_cover_cannot_satisfy_required_video_and_unknown_count_is_nullable(self):
        media=self.module()
        manifest={'expected':{'text':None,'media':1,'attachments':None},
                  'artifacts':[{'axis':'media','role':'cover','decode_status':'ok',
                                'bytes':100,'sha256':'a'*64}]}
        receipt=media.completeness(manifest)
        self.assertEqual(receipt['media']['status'],'partial')
        self.assertEqual(receipt['media']['observed'],0)
        self.assertIsNone(receipt['text']['expected'])
        self.assertEqual(receipt['text']['status'],'unknown')

    def test_required_audio_unknown_and_missing_image_are_explicit(self):
        media=self.module()
        base={'expected':{'media':1},'audio_expected':None,'audio_observed':False,
              'artifacts':[{'axis':'media','role':'original','kind':'video',
                  'decode_status':'ok','bytes':100,'sha256':'a'*64}]}
        self.assertEqual(media.completeness(base)['media']['status'],'unknown')
        base['audio_expected']=False
        self.assertEqual(media.completeness(base)['media']['status'],'complete')
        base['expected']['media']=2
        self.assertEqual(media.completeness(base)['media']['status'],'partial')


class ProcessGroupTests(unittest.TestCase):
    def test_decoder_inherits_worker_group_so_outer_deadline_can_kill_it(self):
        import sys
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.media_validate'))
        media=importlib.import_module('adapters.link_intake.media_validate')
        value=media._run([sys.executable,'-c','import os;print(os.getpgrp())'],time.monotonic()+30)
        self.assertEqual(int(value),os.getpgrp())

if __name__=='__main__':unittest.main()

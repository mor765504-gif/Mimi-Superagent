import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from adapters.notify import Notifier, WecomOutboxNotifier


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.spool = self.root / 'spool'
        self.notifier = WecomOutboxNotifier(self.spool, source='test-service')

    def test_atomic_publish_and_contract(self):
        real_replace = os.replace
        observed = []
        def replace(src, dst):
            src, dst = Path(src), Path(dst)
            if dst.parent.name == 'new':
                observed.append(json.loads(src.read_text()))
                self.assertEqual(src.parent.name, 'tmp')
                self.assertFalse(dst.exists())
                self.assertEqual(list(dst.parent.iterdir()), [])
            return real_replace(src, dst)
        with patch('os.replace', side_effect=replace):
            mid = self.notifier.send_markdown('hello', dedupe_key='tick')
        msg = json.loads((self.spool / 'new' / f'{mid}.json').read_text())
        self.assertEqual(observed, [msg])
        self.assertEqual(set(msg), {'v','id','created_at','kind','to','dedupe_key','body','source'})
        self.assertEqual(msg['body'], {'content': 'hello'})
        self.assertEqual(msg['to'], 'owner')
        self.assertEqual(msg['source'], 'test-service')
        self.assertIsInstance(self.notifier, Notifier)
        self.assertEqual(list((self.spool / 'tmp').iterdir()), [])

    def test_all_kinds_and_explicit_chat(self):
        media = self.root / 'report.pdf'
        media.write_bytes(b'data')
        mids = [self.notifier.send_card({'card_type':'text_notice'}, to='chat:abc'),
                self.notifier.send_file(media), self.notifier.send_image(media)]
        messages = [json.loads((self.spool/'new'/f'{mid}.json').read_text()) for mid in mids]
        self.assertEqual([m['kind'] for m in messages], ['template_card','file','image'])
        self.assertEqual(messages[0]['body'], {'template_card': {'card_type':'text_notice'}})
        self.assertEqual(messages[0]['to'], 'chat:abc')
        self.assertEqual(messages[1]['body'], {'path':str(media), 'filename':'report.pdf'})

    def test_after_is_published_for_every_kind(self):
        predecessor = self.notifier.send_markdown('first')
        media = self.root/'file.bin'
        media.write_bytes(b'data')
        for method, value in [(self.notifier.send_markdown, 'second'),
                              (self.notifier.send_card, {'card_type':'text_notice'}),
                              (self.notifier.send_file, media), (self.notifier.send_image, media)]:
            with self.subTest(method=method.__name__):
                mid = method(value, after=predecessor)
                message = json.loads((self.spool/'new'/f'{mid}.json').read_text())
                self.assertEqual(message['after'], predecessor)

    def test_invalid_after_is_rejected_without_publishing(self):
        for predecessor in ['', '../outside', 1, [], 'not-a-uuid']:
            with self.subTest(after=predecessor), self.assertRaises(ValueError):
                self.notifier.send_markdown('second', after=predecessor)
        self.assertEqual(list((self.spool/'new').iterdir()), [])

    def test_sensitive_flag_is_optional_and_written_for_all_kinds(self):
        media = self.root/'sensitive.bin'
        media.write_bytes(b'data')
        cases = [(self.notifier.send_markdown, 'approval code 123456'),
                 (self.notifier.send_card, {'card_type':'text_notice'}),
                 (self.notifier.send_file, media), (self.notifier.send_image, media)]
        for method, value in cases:
            with self.subTest(method=method.__name__):
                mid = method(value, sensitive=True)
                message = json.loads((self.spool/'new'/f'{mid}.json').read_text())
                self.assertTrue(message['sensitive'])
        ordinary = self.notifier.send_markdown('ordinary')
        self.assertNotIn('sensitive', json.loads((self.spool/'new'/f'{ordinary}.json').read_text()))

    def test_sensitive_flag_must_be_boolean(self):
        with self.assertRaises(ValueError):
            self.notifier.send_markdown('secret', sensitive='yes')
        self.assertEqual(list((self.spool/'new').iterdir()), [])

    def test_invalid_rejected_before_publish(self):
        for call in [lambda: self.notifier.send_markdown('x'*4001),
                     lambda: self.notifier.send_markdown('x', to='abc'),
                     lambda: self.notifier.send_card([]),
                     lambda: self.notifier.send_file('relative.pdf'),
                     lambda: self.notifier.send_file(self.root/'missing')]:
            with self.subTest(call=call), self.assertRaises((ValueError, OSError)):
                call()
        self.assertFalse(list((self.spool/'new').glob('*.json')))

    def test_media_limits_and_readability(self):
        media = self.root/'big.bin'
        for method, size in [(self.notifier.send_file,20*1024*1024),
                             (self.notifier.send_image,10*1024*1024)]:
            with media.open('wb') as stream:
                stream.truncate(size)
            method(media)
            with media.open('ab') as stream:
                stream.write(b'x')
            with self.assertRaises(ValueError):
                method(media)
        media.chmod(0o600)
        with self.assertRaises(ValueError):
            self.notifier.send_file(media)
        media.chmod(0o000)
        with self.assertRaises((ValueError, OSError)):
            self.notifier.send_file(media)

    def test_rename_failure_never_publishes_partial_json(self):
        with patch('os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.notifier.send_markdown('hello')
        self.assertEqual(list((self.spool/'new').iterdir()), [])
        self.assertEqual(list((self.spool/'tmp').iterdir()), [])

    def test_failed_exclusive_create_preserves_existing_tmp(self):
        from adapters.notify.outbox import atomic_json
        existing = self.spool/'tmp'/'fixed.json'
        existing.write_text('other writer')
        with self.assertRaises(FileExistsError):
            atomic_json(self.spool, self.spool/'new'/'fixed.json', {'x':1})
        self.assertEqual(existing.read_text(), 'other writer')

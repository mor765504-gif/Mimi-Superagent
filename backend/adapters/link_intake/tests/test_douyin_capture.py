"""Explicit host capture handoff; same wire and no external requests."""
import hashlib
import unittest
from adapters.link_intake.tests import test_douyin_backend as fixtures

class CaptureTests(unittest.TestCase):
    backend=fixtures.InvocationTests.backend
    def test_only_selected_validated_wire_is_retained_and_transferred_once(self):
        for mode,expected_mime in (('inline','text/html'),('detail','application/json')):
            backend,calls,holders=self.backend(mode);backend.retain_capture=True
            record=backend.resolve('https://www.douyin.com/video/6961737553342991651')
            self.assertIsNotNone(record.capture)
            raw=(backend.fetcher.root/record.capture.name).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(),record.snapshot_sha256)
            self.assertEqual(record.capture.response_media_type,expected_mime)
            self.assertEqual(len(list(backend.fetcher.root.iterdir())),1)
            self.assertNotIn('synthetic',repr(record));self.assertNotIn('a_bogus',repr(record))
            backend.transfer_capture(record.capture)
            with self.assertRaises(ValueError):backend.transfer_capture(record.capture)
            backend.cancel_captures();backend.fetcher.verify(record.capture)
            backend.fetcher.discard(record.capture)
            self.assertEqual(holders[0].presence(),[])
    def test_failed_validation_and_cancellation_leave_no_owned_capture(self):
        from unittest.mock import patch
        from adapters.link_intake import douyin_backend as module
        for mode in ('inline','refused'):
            backend,_,_=self.backend(mode);backend.retain_capture=True
            with patch.object(module,'inspect_page',side_effect=ValueError('parse refusal')):
                with self.assertRaises(ValueError):backend.resolve('https://www.douyin.com/video/6961737553342991651')
            self.assertEqual(list(backend.fetcher.root.iterdir()),[])
        backend,_,_=self.backend('detail');backend.retain_capture=True
        record=backend.resolve('https://www.douyin.com/video/6961737553342991651')
        backend.cancel_captures();self.assertEqual(list(backend.fetcher.root.iterdir()),[])
    def test_tamper_cannot_transfer_or_redirect_cleanup(self):
        backend,calls,_=self.backend('inline');backend.retain_capture=True
        record=backend.resolve('https://www.douyin.com/video/6961737553342991651')
        target=backend.fetcher.root/record.capture.name;target.write_bytes(b'changed')
        with self.assertRaises(ValueError):backend.transfer_capture(record.capture)
        backend.cancel_captures();self.assertEqual(target.read_bytes(),b'changed')
        count=len(calls)
        with self.assertRaisesRegex(ValueError,'capture_cleanup_uncertain'):
            backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(len(calls),count)

    def test_deadline_and_cancellation_clean_untransferred_source(self):
        from unittest.mock import patch
        from adapters.link_intake import douyin_backend as module
        import time
        from adapters.link_intake.fetch import FetchError
        for cancellation in (False,True):
            backend,_,_=self.backend('inline');backend.retain_capture=True
            original=module.inspect_page
            def end(*args):
                if cancellation:raise KeyboardInterrupt()
                result=original(*args);backend.fetcher.deadline=time.monotonic()-1;return result
            with patch.object(module,'inspect_page',side_effect=end):
                with self.assertRaises(KeyboardInterrupt if cancellation else FetchError):backend.resolve('https://www.douyin.com/video/6961737553342991651')
            self.assertEqual(list(backend.fetcher.root.iterdir()),[])
        backend,_,_=self.backend('refused');backend.retain_capture=True
        with self.assertRaises(ValueError):backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(list(backend.fetcher.root.iterdir()),[])

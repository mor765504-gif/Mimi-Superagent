"""Request cancellation: fetcher clones share cancel_event; service keeps request_cancelled."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.chatgpt import ChatGPTProvider, ChatGPTProviderError
from adapters.link_intake.providers.instagram import InstagramProvider
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from adapters.link_intake.tests.test_fetch import Response, Transport
from adapters.link_intake.tests.test_service import Authority, NoDomainRecords, Provider
from adapters.share_intake.link_host import LinkHost
from adapters.share_intake.cache import SnapshotStore
from adapters.share_intake.service import ShareIntake


class CloneCancellationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.clock = lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc)
        self.event = threading.Event()
        self.transport = Transport([Response()])
        self.fetcher = SecureFetcher(self.root, resolver=lambda *_: ('93.184.216.34',),
                                     transport=self.transport, clock=self.clock)
        self.fetcher.cancel_event = self.event
        self.binding = HostBinding('owner', 'task', 'selector')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)

    def assert_cancelled_clone(self, clone, url='https://example.org/file'):
        # Clones must share the request's cancel_event object. The end-to-end
        # "cancelled clone performs zero requests" probe needs SecureFetcher
        # cancel support and lands with B09 (VN18-C0-029).
        self.assertIs(clone.cancel_event, self.event)

    def test_link_host_clone_shares_cancel_event(self):
        clones = []
        class InspectionDone(Exception):
            pass
        def inspect(fetcher, *args, **kwargs):
            clones.append(fetcher)
            raise InspectionDone()
        host = LinkHost(self.fetcher, None, self.root, self.root/'retained', clock=self.clock)
        share = SimpleNamespace(channels={'link': (None, 'fixture-chat')})
        with patch('adapters.share_intake.link_host.provider_registry', side_effect=inspect):
            with self.assertRaises(InspectionDone):
                host.create('https://www.instagram.com/p/Leaf_1/', 'link', share)
        self.assertEqual(len(clones), 1)
        self.assert_cancelled_clone(clones[0])

    def test_chatgpt_clone_shares_cancel_event(self):
        clones = []
        def inspect(clone, candidate, url, **kwargs):
            clones.append(clone)
            # Expose the short-lived inspection fetcher without consuming a
            # fixture response. The actual cancellation probe below is unpatched.
            raise FetchError('inspection_stopped')
        provider = ChatGPTProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
        with patch.object(SecureFetcher, 'fetch', autospec=True, side_effect=inspect):
            with self.assertRaises(ChatGPTProviderError):
                provider.resolve('https://chatgpt.com/share/abcdefgh-1234', {})
        self.assertEqual(len(clones), 1)
        self.assert_cancelled_clone(clones[0], 'https://chatgpt.com/share/abcdefgh-1234')

    def test_instagram_clone_shares_cancel_event(self):
        provider = InstagramProvider(self.fetcher, self.locators, clock=self.clock)
        self.assert_cancelled_clone(provider.page_fetcher)


class ServiceCancellationTests(unittest.TestCase):
    def test_resolve_cancellation_is_terminal_without_fallback_or_later_fetch(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            clock = lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc)
            binding = HostBinding('owner', 'task', 'selector')
            event = threading.Event()
            requests, fallback_calls = [], []
            class CountingFetcher:
                def fetch(self, candidate, url):
                    requests.append((url, event.is_set()))
                    event.set()
                    raise FetchError('request_cancelled')
            fetcher = CountingFetcher()
            class CancelledResolver(Provider):
                def resolve(self, url, host_ctx):
                    return fetcher.fetch(None, url)
            class FallbackResolver(Provider):
                def can_handle(self, url):
                    fallback_calls.append(url)
                    return True
            retention = Retention(Path(root)/'retained', Authority(), existing_records=NoDomainRecords())
            service = LinkIntakeService(ProviderRegistry({'fixture': CancelledResolver(),
                'fallback': FallbackResolver()}), fetcher, None, retention, binding,
                EphemeralLocators(binding, clock=clock), clock=clock)
            receipt = service.resolve('https://example.org/item')
            self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'request_cancelled'))
            self.assertEqual(requests, [('https://example.org/item', False)])
            self.assertEqual(fallback_calls, [])
            self.assertEqual(service._staged, {})

    def test_cancelled_fetch_preserves_reason_and_never_retries_or_fetches_next_candidate(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            clock = lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc)
            binding = HostBinding('owner', 'task', 'selector')
            locators = EphemeralLocators(binding, clock=clock)
            transport = Transport([Response()])
            fetcher = SecureFetcher(root, resolver=lambda *_: ('93.184.216.34',),
                                    transport=transport, clock=clock)
            class TwoCandidates(Provider):
                def resolve(self, url, host_ctx):
                    first = super().resolve(url, host_ctx)
                    candidate = replace(first.candidates[0], candidate_id='second')
                    return replace(first, candidates=(*first.candidates, candidate))
            retention = Retention(Path(root)/'retained', Authority(), existing_records=NoDomainRecords())
            service = LinkIntakeService(ProviderRegistry({'fixture': TwoCandidates(locators)}),
                fetcher, None, retention, binding, locators, clock=clock)
            resolved = service.resolve('https://example.org/item').result
            with patch.object(fetcher, 'fetch', side_effect=FetchError('request_cancelled')) as fetch:
                receipts = service.fetch(resolved, ['original', 'second'])
            self.assertEqual(len(receipts), 1)
            self.assertEqual((receipts[0].status, receipts[0].reason), ('unavailable', 'request_cancelled'))
            self.assertNotIn('fetch_failed', str([r.to_dict() for r in receipts]))
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(transport.calls, [])
            self.assertEqual(service._staged, {})


class HostCancellationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.stage = self.root/'stage'
        self.stage.mkdir(mode=0o700)
        self.clock = lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc)
        self.event = threading.Event()
        self.transport = Transport([Response()])
        fetcher = SecureFetcher(self.stage, resolver=lambda *_: ('93.184.216.34',),
                                transport=self.transport, clock=self.clock)
        fetcher.cancel_event = self.event
        self.host = LinkHost(fetcher, None, self.root, self.root/'retained', clock=self.clock)
        self.sends = []
        class Sender:
            def send_card(inner, target, card, key):
                self.sends.append((target, card, key))
                return 'local-message'
        self.share = ShareIntake(SnapshotStore(self.root/'cache'), b'x'*32, 'https://example.org',
            None, channels={'link': (Sender(), 'fixture-chat')}, link_host=self.host)

    def registry(self, fetcher, locators, **kwargs):
        class ThreeCandidates(Provider):
            def resolve(inner, url, host_ctx):
                first = super().resolve(url, host_ctx)
                candidates = tuple(replace(first.candidates[0], candidate_id=name,
                    locator=locators.issue('https://example.org/'+name, first.expires_at))
                    for name in ('first', 'second', 'third'))
                return replace(first, access='public', candidates=candidates)
        return self.with_fixture(ThreeCandidates(locators))

    def with_fixture(self, provider):
        class UnmatchedProvider:
            def can_handle(self, url):
                return False
        # Keep the host's complete content-validation source set configured.
        return ProviderRegistry({'fixture': provider, **{name: UnmatchedProvider()
            for name in ('wechat', 'xiaohongshu', 'x', 'reddit', 'instagram', 'bilibili')}})

    def assert_cancelled(self, out, requests, expected):
        self.assertEqual((out['status'], out['reason']), ('unavailable', 'request_cancelled'), out)
        self.assertEqual(requests, expected)
        self.assertEqual(out['phases'][-1]['status'], 'unavailable')
        self.assertEqual(out['phases'][-1]['reason'], 'request_cancelled')
        self.assertNotIn('fetch_failed', str(out))
        self.assertEqual(out['files'], [])
        self.assertFalse(out['cards_delivered'])
        self.assertEqual(self.sends, [])
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_resolve_cancellation_reaches_share_path_without_fetch_or_cards(self):
        def registry(fetcher, locators, **kwargs):
            class CancelledResolver(Provider):
                def resolve(inner, url, host_ctx):
                    return fetcher.fetch(None, url)
            return self.with_fixture(CancelledResolver())
        def fetch(fetcher, candidate, url):
            requests.append((url, self.event.is_set()))
            self.event.set()
            raise FetchError('request_cancelled')
        for url in ('https://youtu.be/cancelled', 'https://chatgpt.com/share/abcdefgh-1234'):
            with self.subTest(url=url):
                self.event.clear()
                requests = []
                with patch('adapters.share_intake.link_host.provider_registry', side_effect=registry), \
                        patch.object(SecureFetcher, 'fetch', autospec=True, side_effect=fetch):
                    out = self.share.create(url, 'link')
                self.assert_cancelled(out, requests, [(url, False)])

    def test_candidate_cancellation_is_terminal_even_after_an_earlier_failure(self):
        for cancel_on in ('first', 'second'):
            with self.subTest(cancel_on=cancel_on):
                self.event.clear()
                requests = []
                def fetch(fetcher, candidate, url):
                    requests.append((candidate.candidate_id, self.event.is_set()))
                    if candidate.candidate_id == cancel_on:
                        # The typed receipt is terminal even without an event.
                        if cancel_on == 'second':
                            self.event.set()
                        raise FetchError('request_cancelled')
                    raise FetchError('representation_mismatch')
                with patch('adapters.share_intake.link_host.provider_registry', side_effect=self.registry), \
                        patch.object(SecureFetcher, 'fetch', autospec=True, side_effect=fetch):
                    out = self.share.create('https://youtu.be/cancelled', 'link')
                expected = [('first', False)] if cancel_on == 'first' else [('first', False), ('second', False)]
                self.assert_cancelled(out, requests, expected)

    def test_event_after_first_candidate_stops_before_next_request_or_send(self):
        real_fetch = SecureFetcher.fetch
        for outcome in ('representation_mismatch', 'network_interrupted', 'ok'):
            with self.subTest(outcome=outcome):
                self.event.clear()
                requests = []
                def fetch(fetcher, candidate, url):
                    requests.append((candidate.candidate_id, self.event.is_set()))
                    if outcome == 'ok':
                        stage = real_fetch(fetcher, candidate, url)
                        self.event.set()
                        return stage
                    self.event.set()
                    raise FetchError(outcome)
                with patch('adapters.share_intake.link_host.provider_registry', side_effect=self.registry), \
                        patch.object(SecureFetcher, 'fetch', autospec=True, side_effect=fetch):
                    out = self.share.create('https://youtu.be/cancelled', 'link')
                self.assert_cancelled(out, requests, [('first', False)])

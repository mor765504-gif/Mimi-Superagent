"""Request cancellation across the real fetcher clone and receipt boundaries."""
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
from adapters.link_intake.tests.test_contracts import resolution
from adapters.link_intake.tests.test_fetch import Response, Transport
from adapters.link_intake.tests.test_service import Authority, NoDomainRecords, Provider
from adapters.share_intake.link_host import LinkHost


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
        self.assertIs(clone.cancel_event, self.event)
        self.event.set()
        with self.assertRaisesRegex(FetchError, '^request_cancelled$'):
            clone.fetch(resolution().candidates[0], url)
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_link_host_clone_shares_event_and_stops_before_network(self):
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

    def test_chatgpt_clone_shares_event_and_stops_before_network(self):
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

    def test_instagram_clone_shares_event_and_stops_before_network(self):
        provider = InstagramProvider(self.fetcher, self.locators, clock=self.clock)
        self.assert_cancelled_clone(provider.page_fetcher)


class ServiceCancellationTests(unittest.TestCase):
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

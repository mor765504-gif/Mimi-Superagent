"""B09: one absolute deadline for the default production DNS subprocess.

Custom injected resolver without resolve_with_deadline retains the old ABI and
is explicitly not considered a bounded production resolver by this test.
"""
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from adapters.link_intake.fetch import FetchError, SecureFetcher, system_resolver


class DeadlineDnsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def fetcher(self, *, seconds=5, resolver=system_resolver):
        return SecureFetcher(self.root, resolver=resolver, deadline=time.monotonic()+seconds)

    def test_absolute_deadline_is_passed_to_isolated_dns_worker(self):
        f = self.fetcher(seconds=5)
        fake = SimpleNamespace(returncode=0, stdout=json.dumps(['93.184.216.34']))
        with patch('adapters.link_intake.fetch.subprocess.run', return_value=fake) as run:
            self.assertEqual(f._addresses('https://example.com/a'), ('93.184.216.34',))
        options = run.call_args.kwargs
        self.assertGreater(options['timeout'], 0)
        self.assertLessEqual(options['timeout'], 5)
        self.assertEqual(options['stderr'], subprocess.DEVNULL)
        self.assertIn('-I', run.call_args.args[0])
        self.assertEqual(json.loads(options['input']), ['example.com', 443])

    def test_dns_subprocess_timeout_returns_deadline_not_unbounded_wait(self):
        f = self.fetcher(seconds=5)
        with patch('adapters.link_intake.fetch.subprocess.run',
                   side_effect=subprocess.TimeoutExpired('dns', timeout=1)):
            with self.assertRaisesRegex(FetchError, 'request_deadline'):
                f._addresses('https://example.com/a')

    def test_preexpired_deadline_refuses_before_dns_or_transport(self):
        f = self.fetcher(seconds=-1)
        with patch('adapters.link_intake.fetch.subprocess.run') as run:
            with self.assertRaisesRegex(FetchError, 'request_deadline'):
                f._addresses('https://example.com/a')
            run.assert_not_called()

    def test_child_failure_corruption_or_private_address_never_admits(self):
        for fake,reason in (
            (SimpleNamespace(returncode=1, stdout=''), 'unsafe_url_or_dns'),
            (SimpleNamespace(returncode=0, stdout='bad json'), 'unsafe_url_or_dns'),
            (SimpleNamespace(returncode=0, stdout=json.dumps(['127.0.0.1'])), 'unsafe_address'),
            (SimpleNamespace(returncode=0, stdout=json.dumps(['93.184.216.34']*65)), 'unsafe_url_or_dns'),
        ):
            with self.subTest(fake=fake):
                f = self.fetcher()
                with patch('adapters.link_intake.fetch.subprocess.run',return_value=fake):
                    with self.assertRaisesRegex(FetchError,reason):
                        f._addresses('https://example.com/a')

    def test_same_budget_decreases_between_hops(self):
        f = self.fetcher(seconds=5)
        observed=[]
        def fake_run(*args, **kwargs):
            observed.append(kwargs['timeout'])
            time.sleep(.01)
            return SimpleNamespace(returncode=0,stdout='["93.184.216.34"]')
        with patch('adapters.link_intake.fetch.subprocess.run',side_effect=fake_run):
            f._addresses('https://example.com/one')
            f._addresses('https://example.com/two')
        self.assertEqual(len(observed),2)
        self.assertLess(observed[1],observed[0])

    def test_custom_bounded_host_port_is_used_without_default_dns(self):
        class Bound:
            def __init__(self):self.deadlines=[]
            def resolve_with_deadline(self,host,port,*,deadline):
                self.deadlines.append(deadline)
                return ('93.184.216.34',)
            def __call__(self,*args):
                raise AssertionError('unbounded resolver invoked')
        resolver=Bound();f=self.fetcher(resolver=resolver)
        self.assertEqual(f._addresses('https://example.org'),('93.184.216.34',))
        self.assertEqual(resolver.deadlines,[f.deadline])

    def test_trusted_legacy_host_resolver_cannot_release_after_expiration(self):
        def slow(host,port):
            time.sleep(.015)
            return ('93.184.216.34',)
        f=self.fetcher(seconds=.003,resolver=slow)
        with self.assertRaisesRegex(FetchError,'request_deadline'):
            f._addresses('https://example.com')
        # Not a strict wall-time bound: only default DNS subprocess or a
        # host-owned resolve_with_deadline port qualifies for B09 acceptance.


if __name__=='__main__':
    unittest.main()

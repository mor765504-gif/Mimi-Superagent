"""B09: one absolute deadline for the default production DNS subprocess.

Custom injected resolver without resolve_with_deadline retains the old ABI and
is explicitly not considered a bounded production resolver by this test.
"""
import json
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from adapters.link_intake.fetch import FetchError, SecureFetcher, system_resolver


class DeadlineDnsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        killpg = patch('adapters.link_intake.fetch.os.killpg')
        self.killpg = killpg.start()
        self.addCleanup(killpg.stop)

    def fetcher(self, *, seconds=5, resolver=system_resolver):
        return SecureFetcher(self.root, resolver=resolver, deadline=time.monotonic()+seconds)

    def child(self, *, returncode=0, stdout='["93.184.216.34"]'):
        child=MagicMock()
        child.pid=12345
        child.returncode=returncode
        child.poll.return_value=returncode
        child.communicate.return_value=(stdout, None)
        return child

    def test_absolute_deadline_is_passed_to_isolated_dns_worker(self):
        f = self.fetcher(seconds=5)
        fake = self.child(stdout=json.dumps(['93.184.216.34']))
        with patch('adapters.link_intake.fetch.subprocess.Popen', return_value=fake) as run:
            self.assertEqual(f._addresses('https://example.com/a'), ('93.184.216.34',))
        options = run.call_args.kwargs
        timeout = fake.communicate.call_args_list[0].kwargs['timeout']
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 5)
        self.assertLessEqual(timeout, .02)
        self.assertEqual(options['stderr'], subprocess.DEVNULL)
        self.assertEqual(options['stdin'], subprocess.DEVNULL)
        self.assertIs(options['start_new_session'], True)
        self.assertIn('-I', run.call_args.args[0])
        self.assertIn('-S', run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-2:], ['example.com', '443'])
        cleanup_timeout=fake.communicate.call_args.kwargs['timeout']
        self.assertGreaterEqual(cleanup_timeout, 0)
        self.assertLessEqual(cleanup_timeout, .1)
        self.killpg.assert_called_once_with(fake.pid, signal.SIGKILL)

    def test_dns_subprocess_timeout_returns_deadline_not_unbounded_wait(self):
        f = self.fetcher(seconds=5)
        fake=self.child()
        fake.poll.return_value=None
        def timeout(**kw):
            if self.killpg.called:return ('', None)  # bounded kill/reap cleanup
            f.deadline=time.monotonic()
            raise subprocess.TimeoutExpired('dns', timeout=1)
        fake.communicate.side_effect=timeout
        with patch('adapters.link_intake.fetch.subprocess.Popen', return_value=fake):
            with self.assertRaisesRegex(FetchError, 'request_deadline'):
                f._addresses('https://example.com/a')
        self.killpg.assert_called_once_with(fake.pid, signal.SIGKILL)
        self.assertLessEqual(fake.communicate.call_args.kwargs['timeout'], .1)

    def test_cleanup_pipe_timeout_closes_pipe_and_bounds_final_wait(self):
        f=self.fetcher(seconds=-1)
        fake=self.child()
        # Start with a live budget, then expire it during the first poll.
        f.deadline=time.monotonic()+5
        def timeout(**kwargs):
            f.deadline=time.monotonic()
            raise subprocess.TimeoutExpired('dns', timeout=kwargs['timeout'])
        fake.communicate.side_effect=timeout
        fake.wait.side_effect=subprocess.TimeoutExpired('dns', timeout=0)
        with patch('adapters.link_intake.fetch.subprocess.Popen', return_value=fake):
            with self.assertRaisesRegex(FetchError, 'request_deadline'):
                f._addresses('https://example.com/a')
        self.killpg.assert_called_once_with(fake.pid, signal.SIGKILL)
        fake.stdout.close.assert_called_once()
        fake.wait.assert_called_once()
        cleanup=fake.communicate.call_args.kwargs['timeout']
        final_wait=fake.wait.call_args.kwargs['timeout']
        self.assertGreaterEqual(final_wait, 0)
        self.assertLessEqual(final_wait, cleanup)
        self.assertLessEqual(cleanup, .1)

    def test_preexpired_deadline_refuses_before_dns_or_transport(self):
        f = self.fetcher(seconds=-1)
        with patch('adapters.link_intake.fetch.subprocess.Popen') as run:
            with self.assertRaisesRegex(FetchError, 'request_deadline'):
                f._addresses('https://example.com/a')
            run.assert_not_called()

    def test_child_failure_corruption_or_private_address_never_admits(self):
        for fake,reason in (
            (self.child(returncode=1, stdout=''), 'unsafe_url_or_dns'),
            (self.child(returncode=0, stdout='bad json'), 'unsafe_url_or_dns'),
            (self.child(stdout='{}'), 'unsafe_url_or_dns'),
            (self.child(stdout='[1]'), 'unsafe_url_or_dns'),
            (self.child(stdout=json.dumps(['x'*129])), 'unsafe_url_or_dns'),
            (self.child(stdout='["not-an-ip"]'), 'unsafe_url_or_dns'),
            (self.child(stdout='[]'), 'unsafe_address'),
            (self.child(returncode=0, stdout=json.dumps(['127.0.0.1'])), 'unsafe_address'),
            (self.child(returncode=0, stdout=json.dumps(['93.184.216.34']*65)), 'unsafe_url_or_dns'),
        ):
            with self.subTest(fake=fake):
                f = self.fetcher()
                with patch('adapters.link_intake.fetch.subprocess.Popen',return_value=fake):
                    with self.assertRaisesRegex(FetchError,reason):
                        f._addresses('https://example.com/a')

    def test_same_budget_decreases_between_hops(self):
        f = self.fetcher(seconds=5)
        observed=[]; fake=self.child()
        def communicate(**kwargs):
            if not self.killpg.called:
                observed.append(kwargs['timeout'])
                time.sleep(.01)
            return ('["93.184.216.34"]', None)
        fake.communicate.side_effect=communicate
        # Inspect the actual poll budgets in the final 20 ms of the same
        # deadline, where the poll cap cannot hide a refreshed hop budget.
        with patch('adapters.link_intake.fetch.subprocess.Popen',return_value=fake), \
             patch('adapters.link_intake.fetch.time.monotonic',return_value=f.deadline-.02) as clock:
            f._addresses('https://example.com/one')
            self.killpg.reset_mock()
            clock.return_value+=.01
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

    def test_bounded_port_is_checked_after_return_for_deadline_and_cancel(self):
        for cancelled in (False, True):
            class Bound:
                def resolve_with_deadline(inner,host,port,*,deadline):
                    if cancelled:f.cancel()
                    else:f.deadline=time.monotonic()
                    return ('93.184.216.34',)
                def __call__(inner,*args):
                    raise AssertionError('unbounded resolver invoked')
            f=self.fetcher(resolver=Bound())
            with self.assertRaisesRegex(FetchError,'request_cancelled' if cancelled else 'request_deadline'):
                f._addresses('https://example.org')

    def test_pre_cancelled_request_refuses_before_dns(self):
        f=self.fetcher(); f.cancel()
        with patch('adapters.link_intake.fetch.subprocess.Popen') as child:
            with self.assertRaisesRegex(FetchError,'request_cancelled'):
                f._addresses('https://example.org')
            child.assert_not_called()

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

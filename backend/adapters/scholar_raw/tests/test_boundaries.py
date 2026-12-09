import io
import json
import signal
import sys
import time
import unittest
from unittest import mock

from adapters.scholar_raw import mcp_server as sr
from adapters.research_export import mcp_server as rx


class Response(io.BytesIO):
    def __init__(self, body, delay=0):
        super().__init__(body)
        self.delay = delay
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        time.sleep(self.delay)
        return super().read(size)

    def read1(self, size=-1):
        return self.read(size)


class ScholarBoundaries(unittest.TestCase):
    def test_response_cap(self):
        response = Response(b'x' * 65)
        with mock.patch.object(sr, 'MAX_RESPONSE_BYTES', 64, create=True), \
                mock.patch.object(sr.urllib.request, 'urlopen', return_value=response):
            with self.assertRaisesRegex(ValueError, 'response_too_large'):
                sr._get('https://fixture.invalid', {})
        self.assertTrue(response.closed)
        self.assertTrue(all(0 < size <= 65 for size in response.read_sizes))

    def test_absolute_deadline_includes_open(self):
        def slow_open(*args, **kwargs):
            time.sleep(.2)
            return Response(b'{}')
        started = time.monotonic()
        with mock.patch.object(sr, 'TIMEOUT', .03), \
                mock.patch.object(sr.urllib.request, 'urlopen', side_effect=slow_open):
            with self.assertRaisesRegex(TimeoutError, 'response_deadline_exceeded'):
                sr._get('https://fixture.invalid', {})
        self.assertLess(time.monotonic() - started, .15)

    def test_absolute_deadline_during_read(self):
        response = Response(b'{}', delay=.2)
        with mock.patch.object(sr, 'TIMEOUT', .03), \
                mock.patch.object(sr.urllib.request, 'urlopen', return_value=response):
            with self.assertRaisesRegex(TimeoutError, 'response_deadline_exceeded'):
                sr._get('https://fixture.invalid', {})
        self.assertTrue(response.closed)

    def test_exact_limit_and_alarm_restored(self):
        before = signal.getsignal(signal.SIGALRM)
        with mock.patch.object(sr, 'MAX_RESPONSE_BYTES', 2, create=True), \
                mock.patch.object(sr.urllib.request, 'urlopen', return_value=Response(b'{}')):
            self.assertEqual(sr._get('https://fixture.invalid', {}), b'{}')
        self.assertEqual(signal.getsignal(signal.SIGALRM), before)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))


class RPCBoundaries(unittest.TestCase):
    def test_invalid_requests_then_valid_ping(self):
        invalid = ['{', '[]', 'null', '1', '"text"',
                   '{"id":3,"method":"initialize","params":null}',
                   '{"id":4,"method":"tools/call","params":[]}',
                   '{"id":5,"method":"tools/call","params":{"name":[]}}',
                   '{"id":6,"method":"tools/call","params":{"name":"x","arguments":[]}}']
        for module in (sr, rx):
            with self.subTest(module=module.__name__):
                output = io.StringIO()
                lines = '\n'.join(invalid + [json.dumps({'id': 'original-id', 'method': 'ping'})]) + '\n'
                with mock.patch.object(sys, 'stdin', io.StringIO(lines)), mock.patch.object(sys, 'stdout', output):
                    module.main()
                replies = [json.loads(line) for line in output.getvalue().splitlines()]
                self.assertEqual(len(replies), len(invalid) + 1)
                self.assertEqual(replies[0]['error']['code'], -32700)
                self.assertTrue(all('error' in reply for reply in replies[:-1]))
                self.assertEqual(replies[-1], {'jsonrpc': '2.0', 'id': 'original-id', 'result': {}})

    def test_oversized_line_then_valid_ping(self):
        for module in (sr, rx):
            output = io.StringIO()
            with mock.patch.object(module, 'MAX_REQUEST_CHARS', 64), \
                    mock.patch.object(sys, 'stdin', io.StringIO('x' * 130 + '\n{"id":7,"method":"ping"}\n')), \
                    mock.patch.object(sys, 'stdout', output):
                module.main()
            replies = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(len(replies), 2)
            self.assertEqual(replies[0]['error']['code'], -32600)
            self.assertEqual(replies[1]['id'], 7)


class SharedDeadlineTests(unittest.TestCase):
    def test_two_fetches_share_tool_budget_and_keep_request_id(self):
        def two_fetches(**kwargs):
            sr._get('https://fixture.invalid/one', {})
            sr._get('https://fixture.invalid/two', {})
            return []
        def opened(*args, **kwargs):
            return Response(b'{}', delay=.04)
        output = io.StringIO()
        request = {'id': 'keep-id', 'method': 'tools/call', 'params': {'name': 'fixture'}}
        with mock.patch.dict(sr.TOOLS, fixture=(two_fetches, 'fixture', {})), \
                mock.patch.object(sr, 'TIMEOUT', .06), \
                mock.patch.object(sr.urllib.request, 'urlopen', side_effect=opened), \
                mock.patch.object(sys, 'stdin', io.StringIO(json.dumps(request) + '\n{"id":8,"method":"ping"}\n')), \
                mock.patch.object(sys, 'stdout', output):
            sr.main()
        failed, ping = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(failed['id'], 'keep-id')
        self.assertTrue(failed['result']['isError'])
        self.assertIn('response_deadline_exceeded', failed['result']['content'][0]['text'])
        self.assertEqual(ping['result'], {})

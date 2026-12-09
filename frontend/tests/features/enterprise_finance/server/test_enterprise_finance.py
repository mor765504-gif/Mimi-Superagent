import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import contextmanager

from server.app import App, Request
from server.shared.transport import ApiError
from server.features.enterprise_finance.feature import register, TrustedFinance, HostFinance

AUTH = dict(authenticated=True, principal='alice', profile='p')



def req(app, path, body=None, method='POST'):
    return app.handle(Request(method, '/api/features/enterprise_finance/' + path, {}, {}, body))


class Routes(unittest.TestCase):
    def make(self, service=None, auth=AUTH):
        app = App(services={} if service is None else {'enterprise_finance': service})
        app.set_auth_provider(lambda _: auth)
        register(app)
        return app

    def test_auth_unavailable_and_spoofing(self):
        app = self.make()
        with self.assertRaises(ApiError) as e: req(app, 'materials', method='GET')
        self.assertEqual((e.exception.status, e.exception.code), (503, 'FINANCE_UNAVAILABLE'))
        with self.assertRaises(ApiError) as e: req(self.make(auth=None), 'materials', method='GET')
        self.assertEqual(e.exception.status, 401)
        with self.assertRaises(ApiError) as e: req(app, 'answer', {'question':'q', 'revision':'r', 'principal':'mallory'})
        self.assertEqual(e.exception.status, 400)

    def test_frozen_host_operation_and_ui_requests(self):
        calls = []
        def host(op, payload):
            calls.append((op, payload))
            return dict(version='c-f/1.0', outcome='unknown', reason='unconfigured', payload=None)
        app = self.make(HostFinance(host, lambda auth: 'trusted-' + auth['principal']))
        for path, data in [('revision',dict(document_id='d',revision='r')), ('revise',dict(document_id='d',revision='r',cell={},text='x',request_key='k')), ('answer',dict(question='q',revision='r')), ('export',dict(revision='r',idempotencyKey='k'))]:
            self.assertEqual(req(app, path, data)[1]['outcome'], 'unknown')
        req(app, 'materials', method='GET')
        self.assertEqual([c[1]['operation'] for c in calls], ['get_revision','revise','answer','export','list_materials'])
        self.assertTrue(all(c[0] == 'enterprise_finance' and c[1]['selector'] == 'trusted-alice' for c in calls))




    def test_http_lifecycle(self):
        import threading
        import urllib.request
        from server.app import create_server
        class Service:
            def call(self, op, args, auth):
                return dict(version='c-f/1.0',outcome='success',reason=None,payload=[dict(document_id='d',revision='r',title='Title')])
        server = create_server(self.make(Service()), 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen('http://127.0.0.1:%s/api/features/enterprise_finance/materials' % server.server_port) as response:
                self.assertEqual(json.load(response)['payload'][0]['title'], 'Title')
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_reject_mismatched_success(self):
        class Service:
            def call(self, op, args, auth):
                return dict(version='c-f/1.0', outcome='success', reason=None, payload=dict(document_id='d', revision='r2', cells=[]))
        with self.assertRaises(ApiError) as e:
            req(self.make(Service()), 'revise', dict(document_id='d', revision='r1', cell={}, text='x', request_key='k'))
        self.assertEqual(e.exception.code, 'INVALID_FINANCE_RESPONSE')

if __name__ == '__main__': unittest.main()

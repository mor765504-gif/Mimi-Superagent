"""Provider evidence routing: wire loopback plus real host/worker sockets."""
from datetime import datetime, timezone
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core import core_protocol, contracts
from assisthub_core.server import _RequestHandler, CoreServer
from .test_service_host import LoopbackSocket
from .test_subscriptions import SubscriptionFixture, NOW


class ProviderHost(SubscriptionFixture, unittest.TestCase):
    def args(self, store):
        asset=store.command('record_subscription', dict(service_name='Example API',account_alias='personal',
            source_ref='manual:confirmed',request_key='asset-1',status='active'), NOW)['asset']
        return dict(asset_id=asset['asset_id'],source_ref='provider:fixture',raw_locator='response:fixture',
            observed_at=datetime.now(timezone.utc).isoformat(),request_key='balance-1',
            response=dict(status='ok',kind='balance',value='5.00',currency='USD'))

    def exercise(self, worker, host, store):
        args=self.args(store)
        for forged in (args,dict(args,privileged=True)):
            with self.assertRaises(core_protocol.CoreError) as caught:
                worker.call('subscription_provider_balance',forged)
            self.assertEqual(caught.exception.code,'SERVICE_REJECTED')
            self.assertIn('host_only',str(caught.exception))
        self.assertEqual(store.conn.execute('SELECT count(*) FROM subscription_observations').fetchone()[0],0)
        result=host.call('subscription_provider_balance',args)
        self.assertEqual(result['observation']['verification'],'verified')
        self.assertEqual(result['observation']['original_value'],'5.00')
        self.assertEqual(host.call('subscription_provider_balance',args)['reason'],'already_recorded')
        with self.assertRaises(core_protocol.CoreError) as caught:
            host.call('subscription_provider_balance',dict(args,privileged=True))
        self.assertEqual(caught.exception.code,'BAD_REQUEST')
        self.assertEqual(store.conn.execute('SELECT count(*) FROM subscription_observations').fetchone()[0],1)

    def test_registered_host_only_not_named_tool(self):
        self.assertIn('subscription_provider_balance',core_protocol.OPS)
        self.assertNotIn('subscription_provider_balance',contracts.NAMED_TOOLS)

    def test_host_and_worker_wire_dispatch(self):
        handlers={}
        owner=SimpleNamespace(store=self.store)
        for name,privileged in (('worker',False),('host',True)):
            handler=object.__new__(_RequestHandler)
            handler.server=SimpleNamespace(store=self.store,privileged=privileged,owner_server=owner)
            handlers[name]=handler
        class RoutedSocket:
            def __enter__(sock): return sock
            def __exit__(sock,*a): pass
            def settimeout(sock,timeout): pass
            def connect(sock,path): sock.inner=LoopbackSocket(handlers[path])
            def sendall(sock,data): sock.inner.sendall(data)
            def recv(sock,size): return sock.inner.recv(size)
        with patch('assisthub_core.core_protocol.socket.socket',side_effect=lambda *a:RoutedSocket()):
            self.exercise(core_protocol.CoreClient('worker'),core_protocol.CoreClient('host'),self.store)

    def test_host_and_worker_real_sockets(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            root=Path(td)
            with CoreServer(root/'db',root/'blobs',root/'worker',host_socket_path=root/'host') as server:
                self.exercise(core_protocol.CoreClient(root/'worker'),core_protocol.CoreClient(root/'host'),server.store)

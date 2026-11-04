"""Material-list final authorization over a real Core owner socket."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
from assisthub_core.server import CoreServer
from deploy.mimi_cli.enterprise_binding import HostBinding, TrustedProjection
from deploy.mimi_cli.enterprise_service import bind_enterprise


class MaterialListFinalExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(prefix='listing224-');self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.server=CoreServer(root/'db',root/'blobs',root/'s',host_socket_path=root/'h',service_scopes={},memory_authority_path=root/'memory')
        self.server.start();self.addCleanup(self.server.stop)
        self.client=CoreClient(root/'h');self.now=datetime(2026,1,1,tzinfo=timezone.utc);self.reads=0
        self.bindings={}
        for domain,principal in (('customer-a','alice'),('customer-b','bob')):
            binding=HostBinding(domain,principal,'session-'+domain,1)
            grants=tuple(Grant(domain,principal,'reader','financial_document',obj,'read',self.now+timedelta(seconds=seconds),False) for obj,seconds in (('soon',1),('long',100)))
            grants += (Grant(domain,principal,'reader','enterprise_finance','list_materials','execute',self.now+timedelta(seconds=100),False),)
            value=TrustedProjection(binding,'reader',AuthoritySnapshot(principal,True,grants))
            self.bindings[domain]=(SimpleNamespace(current=lambda value=value:value),binding)
        @contextmanager
        def context(selector):yield self.bindings.get(selector)
        def clock():
            self.reads+=1
            return self.now if self.reads<=1 else self.now+timedelta(seconds=2)
        self.rows=lambda domain:[dict(document_id=obj,title=domain+':'+obj,revision='r1') for obj in ('soon','long','hidden')]
        self.paused=False
        self.service=bind_enterprise(self.server.services,context,clock=clock,material_listing=lambda domain:self.rows(domain),lifecycle_status=lambda domain,op:'paused' if self.paused else None)

    def call(self,selector='customer-a',args=None):
        return self.client.call('enterprise_finance',dict(selector=selector,operation='list_materials',args={} if args is None else args))['payload']

    def test_expiring_first_row_removed_for_each_customer(self):
        for domain in ('customer-a','customer-b'):
            with self.subTest(domain=domain):
                self.reads=0
                self.assertEqual(self.call(domain),[dict(document_id='long',title=domain+':long',revision='r1')])
                self.assertGreaterEqual(self.reads,2)

    def test_unchanged_rejections_and_active_rows(self):
        self.reads=-100
        self.assertEqual([x['document_id'] for x in self.call()],['soon','long'])
        with self.assertRaises(CoreError) as wrong:self.call('forged')
        self.assertEqual(wrong.exception.code,'SERVICE_REJECTED')
        with self.assertRaises(CoreError) as invalid:self.call(args={'principal':'alice'})
        self.assertEqual(invalid.exception.code,'BAD_REQUEST')
        self.rows=lambda domain:[dict(document_id='long',title='Bad')]
        with self.assertRaises(CoreError) as malformed:self.call()
        self.assertEqual(malformed.exception.code,'SERVICE_UNAVAILABLE')
        self.rows=lambda domain:[];self.paused=True
        with self.assertRaises(CoreError) as paused:self.call()
        self.assertEqual(paused.exception.code,'SERVICE_UNAVAILABLE')

if __name__=='__main__':unittest.main()

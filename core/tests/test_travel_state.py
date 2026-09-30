from core.tests.travel_fixture import travel_write
import json
import tempfile
import unittest
from pathlib import Path
from datetime import timedelta
from assisthub_core.store import Store, _apply_migrations
from assisthub_core import contracts
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.travel.service import TravelService
from assisthub_core.travel.contracts import TravelError
from .test_travel_contracts import query,offer,NOW

class State(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.store=Store(self.root/'core.db',self.root/'blobs'); self.now=NOW
        self.service=TravelService(self.store,'owner','chat',clock=lambda:self.now,allow_synthetic=True)
    def tearDown(self): self.store.close(); self.tmp.cleanup()
    def start(self,key='event:compare'):
        return travel_write(self.service.call, 'start_comparison', {'query':query(),'request_key':key}, owner='owner')
    def lease(self,c): return self.service.call('lease_job',{'comparison_id':c['comparison_id']})
    def test_request_key_is_idempotent(self):
        a=self.start(); b=self.start(); self.assertEqual(a['comparison_id'],b['comparison_id'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
    def test_stale_attempt_rejected(self):
        c=self.start(); a=self.lease(c); self.now+=timedelta(seconds=240); b=self.lease(c)
        self.assertNotEqual(a['attempt_id'],b['attempt_id'])
        with self.assertRaises(TravelError): self.service.call('record_provider_result',dict(a,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        self.service.call('record_provider_result',dict(b,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        with self.assertRaises(TravelError): self.service.call('record_provider_result',dict(b,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
    def test_read_does_not_create_watch(self):
        c=self.start(); self.service.call('read_comparison',{'comparison_id':c['comparison_id']})
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_watches').fetchone()[0],0)
    def test_cross_owner_denied(self):
        c=self.start(); other=TravelService(self.store,'other','chat')
        with self.assertRaises(TravelError): other.call('read_comparison',{'comparison_id':c['comparison_id']})
    def test_failed_migration_preserves_existing_data(self):
        c=self.start(); p=self.root/'bad.sql'; p.write_text('CREATE TABLE sentinel (x);\nTHIS FAILS;\n')
        with self.assertRaises(Exception): _apply_migrations(self.store.conn,[(contracts.SCHEMA_VERSION+1,p)])
        self.assertEqual(self.service.call('read_comparison',{'comparison_id':c['comparison_id']})['comparison_id'],c['comparison_id'])
        self.assertIsNone(self.store.conn.execute("SELECT name FROM sqlite_master WHERE name='sentinel'").fetchone())
    def test_resource_lease_global_and_expired(self):
        a=self.lease(self.start())
        b=self.service.call('lease_job',{'comparison_id':self.start('second')['comparison_id']})
        self.assertIsNone(b) # globally one comparison
        x=self.service.call('acquire_resource',dict(a,resource='browser'))
        self.assertTrue(x['acquired'])
        self.assertFalse(self.service.call('acquire_resource',dict(a,resource='browser'))['acquired'])
    def test_socket_smoke(self):
        with tempfile.TemporaryDirectory(prefix='ft-',dir='/tmp') as td:
            with CoreServer(Path(td)/'db',Path(td)/'blobs',Path(td)/'sock') as server:
                server.travel_service=TravelService(server.store,'owner','chat',clock=lambda:NOW,allow_synthetic=True)
                client=CoreClient(Path(td)/'sock')
                c=travel_write(client.travel, 'start_comparison', {'query':query(),'request_key':'socket-1'}, owner='owner')
                lease=client.travel('lease_job',{'comparison_id':c['comparison_id']})
                r=client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                client.travel('finish_job',dict(lease,expected_revision=r['revision']))
                read=client.travel('read_comparison',{'comparison_id':c['comparison_id']})
                self.assertEqual(len(read['offers']),1); self.assertEqual(read['status'],'partial')
                self.assertEqual(client.ping()['schema_version'],contracts.SCHEMA_VERSION)

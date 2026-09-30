from core.tests.travel_fixture import travel_write
from datetime import timedelta
from .test_travel_watch import Watch
from .test_travel_contracts import offer
from assisthub_core.travel.contracts import TravelError

class WatchFences(Watch):
    def test_invalidated_watch_cannot_run_or_return(self):
        for operation in ('cancel','pause','update','expire'):
            with self.subTest(operation=operation):
                w=self.create_watch()
                c=self.service.call('due_watches',{'max_jobs':1})[0]
                lease=self.service.call('lease_job',c)
                if operation=='expire': self.now+=timedelta(days=30)
                else:
                    args=dict(operation=operation,watch_id=w['watch_id'],expected_version=w['version'],request_key=operation)
                    if operation=='update':args['condition']={'currency':'CNY','below_minor':120000}
                    travel_write(self.service.call, 'manage_watch', args, owner='owner')
                with self.assertRaises(TravelError):self.service.call('acquire_resource',dict(lease,resource='browser'))
                with self.assertRaises(TravelError):self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                self.assertIsNone(self.service.call('lease_job',c))
                self.assertNotIn(c['comparison_id'],[x['comparison_id'] for x in self.service.call('pending_comparisons',{'max_jobs':10})])
            self.tearDown();self.setUp()

    def test_old_delivery_preserves_new_watch_baseline(self):
        for operation in ('update','cancel','expire','offset_expire'):
            with self.subTest(operation=operation):
                w=self.create_watch()
                candidate=self.service.call('watch_candidate',dict(w,offer=offer()))
                claim=self.service.call('claim_delivery',candidate)
                if operation=='expire':self.now+=timedelta(days=30)
                elif operation=='offset_expire':
                    from datetime import datetime, timezone
                    self.now=datetime(2026,10,14,20,tzinfo=timezone.utc)
                else:
                    args=dict(operation=operation,watch_id=w['watch_id'],expected_version=w['version'],request_key=operation)
                    if operation=='update':args['condition']={'currency':'CNY','below_minor':120000}
                    travel_write(self.service.call, 'manage_watch', args, owner='owner')
                receipt=self.service.call('record_delivery',dict(delivery_id=claim['delivery_id'],status='sent',message_id='actual-send'))
                self.assertTrue(receipt['applied'])
                self.assertIsNone(self.store.conn.execute('SELECT baseline_json FROM travel_watches WHERE id=?',(w['watch_id'],)).fetchone()[0])
                self.assertEqual(self.store.conn.execute('SELECT status FROM travel_deliveries WHERE id=?',(claim['delivery_id'],)).fetchone()[0],'sent')
            self.tearDown();self.setUp()

class MaterialIO(Watch):
    def test_material_read_does_not_block_other_core_writes(self):
        from pathlib import Path
        from threading import Event, Thread
        from unittest.mock import patch
        who={'sender_id':'owner','chat_id':'chat','message_id':'m'}
        material=self.service.call('register_material',dict(who,kind='text',content='hello'))
        for operation,args in [('resolve_material',material),('register_turn',dict(who,**material)),('import_promotion',dict(material,request_key='import',candidate={'extracted_rules':[]}))]:
            if operation=='import_promotion':
                args['material_type']='text'
                args.update(self.service.call('register_ingress',dict(who,tool='import_travel_offer',arguments={k:v for k,v in args.items() if k not in ('candidate','request_key')})))
            entered=Event();release=Event();written=Event();errors=[]
            original=Path.read_text
            observed=[]
            def read(path,*a,**kw):
                observed.append(self.store.conn.in_transaction);entered.set();release.wait(3)
                return original(path,*a,**kw)
            def run():
                try:self.service.call(operation,args)
                except Exception as exc:errors.append(exc)
            def write():
                self.service.call('register_material',dict(who,message_id='other',kind='text',content='other'));written.set()
            with patch.object(Path,'read_text',read):
                worker=Thread(target=run);worker.start();self.assertTrue(entered.wait(2))
                writer=Thread(target=write);writer.start();progress=written.wait(1)
                release.set();worker.join(3);writer.join(3)
            self.assertEqual(errors,[])
            self.assertEqual(observed,[False])
            self.assertTrue(progress,'other Core write blocked by blob I/O')

    def test_material_binding_rechecked_after_io(self):
        from pathlib import Path
        from unittest.mock import patch
        from assisthub_core.travel.repository import transaction
        who={'sender_id':'owner','chat_id':'chat','message_id':'m'}
        material=self.service.call('register_material',dict(who,kind='text',content='hello'))
        original=Path.read_text
        def read(path,*a,**kw):
            content=original(path,*a,**kw)
            with transaction(self.store) as conn:conn.execute('DELETE FROM travel_materials WHERE id=?',(material['material_ref'],))
            return content
        with patch.object(Path,'read_text',read),self.assertRaisesRegex(TravelError,'material_binding_changed'):
            self.service.call('register_turn',dict(who,**material))
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM travel_ingress WHERE operation='turn'").fetchone()[0],0)

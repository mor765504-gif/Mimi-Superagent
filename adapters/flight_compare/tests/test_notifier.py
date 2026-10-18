import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
from adapters.flight_compare.delivery import deliver


class FlightNotifierTests(unittest.TestCase):
    def client(self,previous=None):
        class Client:
            def travel(self,op,args):
                if op=='claim_delivery':return dict(claimed=True,delivery_id='delivery',target_chat='oc_old',previous_message_id=previous)
                if op=='create_actions':return {}
                return args
        return Client()

    def test_wecom_ordinary_markdown_and_decision_card(self):
        from adapters.notify.factory import get_notifier
        with tempfile.TemporaryDirectory() as td:
            n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':td},source='flight_compare')
            snapshot={'comparison_id':'c','revision':1,'requires_decision':True,
                'parsed_query':{'origin_airports':['PEK'],'destination_airports':['KIX'],
                    'outbound_dates':['2026-11-01']},
                'offers':[{'offer_id':'offer','seller':'seller','currency':'CNY',
                    'cash_due_now_estimate':10000}]}
            self.client_actions={'offer':[{'action':'verify','action_ref':'ref'}]}
            for decision in (False,True):
                with patch('adapters.flight_compare.delivery.render_comparison',return_value={'elements':[{'tag':'markdown','content':'price changed'}]}):
                    with patch('adapters.flight_compare.delivery.render_wecom_decision',return_value={'card_type':'button_interaction','task_id':'t','main_title':{'title':'title'},'sub_title_text':'body','button_list':[]}):
                        result=deliver(self.client('old-message'),n,dict(snapshot,requires_decision=decision))
                    self.assertEqual(result['status'],'unknown')
            messages=[json.loads(p.read_text()) for p in (Path(td)/'new').glob('*.json')]
            self.assertEqual({m['kind'] for m in messages},{'markdown','template_card'})
            self.assertTrue(all(m['to']=='owner' for m in messages))

    def test_lark_send_patch_unchanged(self):
        from adapters.notify.factory import get_notifier
        fake=Mock();fake.send_card.return_value='new'; n=get_notifier(environ={},client=fake)
        with patch('adapters.flight_compare.delivery.render_comparison',return_value={'elements':[]}):
            self.assertEqual(deliver(self.client(),n,{'comparison_id':'c','revision':1})['status'],'sent')
            deliver(self.client('old'),n,{'comparison_id':'c','revision':1})
        fake.send_card.assert_called_once_with('oc_old',{'elements':[]},'delivery')
        fake.update_card.assert_called_once_with('old',{'elements':[]})

    def test_wecom_companion_precedes_card_with_after_dependency(self):
        from adapters.notify.factory import get_notifier
        with tempfile.TemporaryDirectory() as td:
            notifier=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom',
                'ASSISTHUB_WECOM_OUTBOX':td},source='flight_compare')
            card={'card_type':'button_interaction','task_id':'t','main_title':{'title':'待确认'},
                  'sub_title_text':'详情见上一条','button_list':[]}
            with patch('adapters.flight_compare.delivery.render_comparison',return_value={'elements':[]}), \
                 patch('adapters.flight_compare.delivery.render_wecom_decision',return_value=('完整详情',card)):
                result=deliver(self.client(),notifier,{'comparison_id':'c','revision':1,'requires_decision':True})
            self.assertEqual(result['status'],'unknown')
            messages=[json.loads(p.read_text()) for p in (Path(td)/'new').glob('*.json')]
            companion=next(m for m in messages if m['kind']=='markdown')
            decision=next(m for m in messages if m['kind']=='template_card')
            self.assertEqual(companion['body']['content'],'完整详情')
            self.assertEqual(decision['after'],companion['id'])
            self.assertEqual(decision['dedupe_key'],'delivery')

    def test_gateway_sent_receipt_reconciles_but_uncertain_receipt_does_not(self):
        from adapters.notify.factory import get_notifier
        from adapters.flight_compare.delivery import reconcile_outbox
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':td},source='flight_compare')
            calls=[]
            class Client:
                def travel(self,op,args):calls.append((op,args));return {'applied':True}
            for i,status in enumerate(('sent','delivery_unknown')):
                mid=f'12345678-1234-1234-1234-{i:012d}'
                folder='sent' if status=='sent' else 'failed'
                (root/folder/f'{mid}.receipt.json').write_text(json.dumps(dict(v=1,id=mid,status=status,source='flight_compare',to='owner',chat_id='user',dedupe_key='delivery'+str(i))))
            reconcile_outbox(Client(),n)
            self.assertEqual([c[1]['status'] for c in calls],['unknown','sent'])
            self.assertEqual(calls[1][1]['reconciliation']['chat_id'],'user')

    def test_real_core_queue_fence_and_receipt_chat_binding(self):
        from adapters.notify.factory import get_notifier
        from adapters.flight_compare.delivery import reconcile_outbox
        from assisthub_core.store import Store
        from assisthub_core.travel.service import TravelService
        from core.tests.travel_fixture import travel_write
        from core.tests.test_travel_contracts import query,NOW
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();store=Store(root/'db',root/'blobs');self.addCleanup(store.close)
            service=TravelService(store,'owner','wecom-user',clock=lambda:NOW,allow_synthetic=True)
            c=travel_write(service.call,'start_comparison',{'query':query(),'request_key':'x'},owner='owner',chat='wecom-user')
            snapshot=service.call('read_comparison',{'comparison_id':c['comparison_id']})
            class Client:
                def travel(self,op,args):return service.call(op,args)
            n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(root/'spool')},source='flight_compare')
            self.assertEqual(deliver(Client(),n,snapshot)['status'],'unknown')
            envelope=json.loads(next((root/'spool/new').glob('*.json')).read_text())
            receipt=dict(v=1,id=envelope['id'],status='sent',source='flight_compare',to='owner',chat_id='wrong',dedupe_key=envelope['dedupe_key'])
            path=root/'spool/sent'/f"{envelope['id']}.receipt.json";path.write_text(json.dumps(receipt))
            reconcile_outbox(Client(),n)
            self.assertEqual(store.conn.execute('SELECT status FROM travel_deliveries').fetchone()[0],'unknown')
            receipt['chat_id']='wecom-user';path.write_text(json.dumps(receipt));reconcile_outbox(Client(),n)
            self.assertEqual(store.conn.execute('SELECT status FROM travel_deliveries').fetchone()[0],'sent')
            reconcile_outbox(Client(),n)
            self.assertEqual(len(list((root/'spool/new').glob('*.json'))),1)

    def test_bad_receipts_do_not_interrupt_reconciliation_or_due_watches(self):
        import asyncio
        from adapters.notify.factory import get_notifier
        from adapters.flight_compare.worker import run_due
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':td},source='flight_compare')
            good='12345678-1234-1234-1234-000000000001'
            bad='12345678-1234-1234-1234-000000000002'
            denied='12345678-1234-1234-1234-000000000003'
            (root/'sent'/f'{good}.receipt.json').write_text(json.dumps(dict(v=1,id=good,status='sent',source='flight_compare',to='owner',chat_id='u',dedupe_key='d')))
            (root/'failed'/f'{bad}.receipt.json').write_text('{"private":"DO_NOT_LOG"')
            (root/'failed'/f'{denied}.receipt.json').mkdir()
            calls=[]
            class Client:
                def travel(self,op,args):
                    calls.append((op,args));return [] if op in ('due_watches','pending_comparisons') else {'applied':True}
            with self.assertLogs('adapters.notify.receipts',level='WARNING') as logs:
                self.assertEqual(asyncio.run(run_due(client=Client(),lark=n)),[])
            self.assertEqual([op for op,_ in calls],['record_delivery','record_delivery','due_watches','pending_comparisons'])
            self.assertEqual(len(logs.output),2)
            self.assertIn('count=2',logs.output[-1]);self.assertNotIn('DO_NOT_LOG',' '.join(logs.output))
            self.assertNotIn(td,' '.join(logs.output))

    def test_corrupt_duplicate_target_does_not_interrupt_due_watches(self):
        import asyncio
        from adapters.notify.factory import get_notifier
        from adapters.flight_compare.worker import run_due
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);n=get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':td},source='flight_compare')
            mid='12345678-1234-1234-1234-000000000004'
            (root/'sent'/f'{mid}.receipt.json').write_text(json.dumps(dict(v=1,id=mid,status='deduplicated',source='flight_compare',to='owner',dedupe_key='d',duplicate_of='invalid')))
            calls=[]
            class Client:
                def travel(self,op,args):calls.append(op);return []
            self.assertEqual(asyncio.run(run_due(client=Client(),lark=n)),[])
            self.assertEqual(calls,['due_watches','pending_comparisons'])

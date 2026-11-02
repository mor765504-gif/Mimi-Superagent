from core.tests.travel_fixture import travel_write
import json
import tempfile
import unittest
from pathlib import Path
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreError
from assisthub_core.travel.service import TravelService
from adapters.lark_status.lark import LarkUnknown
from adapters.flight_compare.card import render_comparison, render_wecom_decision
from adapters.flight_compare.delivery import deliver
from core.tests.test_travel_contracts import query,offer,NOW

class Lark:
    def __init__(self,unknown=False):self.calls=[];self.unknown=unknown
    def send_card(self,chat,card,uuid):
        self.calls.append(('send',chat))
        if self.unknown:raise LarkUnknown('lost')
        return 'fake-id'
    def update_card(self,mid,card):self.calls.append(('update',mid))

class Cards(unittest.TestCase):
    def test_market_channel_and_fare_rules_visible_including_unknown(self):
        for market,rules,expected in [('CN',{'change':'fee applies'},'fee applies'),('unknown',{},'待确认')]:
            o=offer();o.update(market=market,fare_rules=rules,channel='web')
            s={'comparison_id':'x','revision':1,'status':'partial','updated_at':NOW.isoformat(),'parsed_query':query(),'offers':[o],'coverage':{'planned':1,'success':1,'no_inventory':0,'failed':0,'budget_exhausted':0,'sources':[]}}
            card=str(render_comparison(s,{}))
            self.assertIn('销售市场：'+('待确认' if market=='unknown' else market),card)
            self.assertIn('渠道：web',card);self.assertIn('退改：',card);self.assertIn(expected,card)
    def test_actions_versions_unknown_send(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as s:
                s.travel_service=TravelService(s.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);c=CoreClient(p/'sock')
                snapshot=travel_write(c.travel, 'start_comparison', {'query':query(),'request_key':'x'}, owner='u');lease=c.travel('lease_job',snapshot)
                r=c.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                snapshot=c.travel('read_comparison',{'comparison_id':snapshot['comparison_id']})
                actions=c.travel('create_actions',snapshot);ref=next(iter(actions.values()))[0]['action_ref']
                with self.assertRaises(CoreError):c.travel('resolve_action',{'sender_id':'other','chat_id':'chat','message_id':'m','action_ref':ref})
                payload={'sender_id':'u','chat_id':'chat','message_id':'m','action_ref':ref}
                self.assertEqual(c.travel('resolve_action',payload),c.travel('resolve_action',payload))
                card=render_comparison(snapshot,actions);self.assertIn('勤俭持家的秘秘',str(card))
                wecom=render_wecom_decision(snapshot,actions)
                wecom_card=wecom[1] if isinstance(wecom,tuple) else wecom
                from deploy.hermes.wecom_cards import parse_button_key
                key=next(b['key'] for b in wecom_card['button_list']
                         if parse_button_key(b['key'])[2]['frugal_action_ref']==ref)
                value=parse_button_key(key)[2]
                material=c.travel('register_material',dict(sender_id='u',chat_id='chat',message_id='wecom-click',kind='text',content='/card button '+json.dumps(value)))
                turn=c.travel('register_turn',dict(sender_id='u',chat_id='chat',message_id='wecom-click',material_ref=material['material_ref']))
                self.assertFalse(turn['blocked'])
                self.assertEqual(turn['action']['action_ref'],ref)
                lark=Lark(True);self.assertEqual(deliver(c,lark,snapshot)['status'],'unknown');deliver(c,lark,snapshot)
                self.assertEqual(len(lark.calls),1)
                c.travel('finish_job',dict(lease,expected_revision=r['revision']))
                with self.assertRaises(CoreError):c.travel('resolve_action',payload)
    def test_partial_card_does_not_claim_checkout(self):
        s={'comparison_id':'x','revision':1,'status':'partial','updated_at':NOW.isoformat(),'parsed_query':query(),'offers':[offer()],'coverage':{'planned':2,'success':1,'no_inventory':0,'failed':1,'budget_exhausted':0,'sources':[{'provider_id':'b','status':'timeout'}]}}
        card=render_comparison(s,{})
        self.assertIn('尚未核实到结算页',str(card));self.assertNotIn('全网最低',str(card))

class BeforeSendFailure(unittest.TestCase):
    def test_render_failure_is_definite_and_does_not_send(self):
        from unittest.mock import patch
        calls=[]
        class Client:
            def travel(self,op,a):
                calls.append((op,a))
                if op=='claim_delivery':return {'claimed':True,'delivery_id':'d','target_chat':'chat'}
                if op=='create_actions':return {}
                return a
        lark=Lark()
        with patch('adapters.flight_compare.delivery.render_comparison',side_effect=ValueError('render failed')):
            result=deliver(Client(),lark,{'comparison_id':'c','revision':1})
        self.assertEqual(result['status'],'failed');self.assertEqual(lark.calls,[])

    def test_wecom_decision_render_failure_is_failed_and_not_enqueued(self):
        from unittest.mock import patch
        from adapters.notify.outbox import WecomOutboxNotifier
        with tempfile.TemporaryDirectory() as td:
            notifier=WecomOutboxNotifier(Path(td))
            class Client:
                def travel(self,op,a):
                    if op=='claim_delivery':
                        return {'claimed':True,'delivery_id':'d','target_chat':'chat'}
                    if op=='create_actions':return {}
                    return a
            snapshot={'comparison_id':'c','revision':1,'requires_decision':True}
            with patch('adapters.flight_compare.delivery.render_comparison',return_value={'elements':[]}), \
                 patch('adapters.flight_compare.delivery.render_wecom_decision',side_effect=ValueError('render failed')):
                result=deliver(Client(),notifier,snapshot)
            self.assertEqual(result['status'],'failed')
            self.assertEqual(list((Path(td)/'new').glob('*.json')),[])


class WecomCardRoundTrip(unittest.TestCase):
    def test_card_click_payload_is_accepted_by_travel_turn_parser(self):
        import json
        import tempfile
        from pathlib import Path
        from assisthub_core.store import Store
        from deploy.hermes.wecom_cards import parse_button_key
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);store=Store(root/'db',root/'blobs')
            try:
                service=TravelService(store,'u','chat',clock=lambda:NOW,allow_synthetic=True)
                q=query();q['provider_scope']=['synthetic_ota_a']
                started=travel_write(service.call,'start_comparison',{'query':q,'request_key':'wecom-card'},owner='u',chat='chat')
                lease=service.call('lease_job',{})
                service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',
                    offers=[offer()],source_group='synthetic_ota_a',elapsed_ms=0,bytes=0,
                    provider_version='test',combinations=[]))
                snapshot=service.call('read_comparison',{'comparison_id':started['comparison_id']})
                actions=service.call('create_actions',{'comparison_id':snapshot['comparison_id'],'revision':snapshot['revision']})
                rendered=render_wecom_decision(snapshot,actions)
                card=rendered[1] if isinstance(rendered,tuple) else rendered
                selected=next(parse_button_key(b['key'])[2] for b in card['button_list'])
                who=dict(sender_id='u',chat_id='chat',message_id='wecom-button-click')
                material=service.call('register_material',dict(who,kind='text',content='/card button '+json.dumps(selected)))
                turn=service.call('register_turn',dict(who,material_ref=material['material_ref']))
                self.assertFalse(turn['blocked'])
                self.assertEqual(turn['action']['action_ref'],selected['frugal_action_ref'])
            finally:store.close()

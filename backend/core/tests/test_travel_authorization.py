"""Core rejects forged ingress even when the MCP preflight is bypassed."""
import unittest
from . import test_travel_state as state
from .test_travel_contracts import query
from assisthub_core.travel.contracts import TravelError


class Authorization(unittest.TestCase):
    setUp = state.State.setUp
    tearDown = state.State.tearDown

    def test_forged_key_direct_start_cannot_create_job(self):
        with self.assertRaisesRegex(TravelError, 'trusted_ingress_required'):
            self.service.call('start_comparison', {'query': query(), 'request_key': 'forged'})
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_comparisons').fetchone()[0], 0)

    def trusted(self, operation='start_comparison', args=None):
        from .travel_fixture import authorized_args
        return authorized_args(self.service.call, operation, args or {'query':query(), 'request_key':'event'})

    def test_exact_binding_before_cache_and_owner_operation(self):
        args = self.trusted()
        saved = self.service.call('start_comparison', args)
        self.assertEqual(self.service.call('start_comparison', args)['comparison_id'], saved['comparison_id'])
        for changed in (dict(args, query=dict(query(), adults=2)), dict(args, surprise=True),
                        dict(args, watch_id='forged', watch_version=1)):
            with self.subTest(changed=changed), self.assertRaises(TravelError):
                self.service.call('start_comparison', changed)
        from assisthub_core.travel.service import TravelService
        with self.assertRaises(TravelError):
            TravelService(self.store,'other','chat').call('start_comparison', args)
        with self.assertRaises(TravelError):
            self.service.call('prepare_verify', args)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)

    def test_all_user_writes_reject_forged_key(self):
        material = self.service.call('register_material', dict(sender_id='owner',chat_id='chat',message_id='m',kind='text',content='sale'))
        for operation,args in [('manage_watch',dict(operation='pause',watch_id='fake',expected_version=1)),
                               ('prepare_verify',dict(comparison_id='fake',offer_id='fake',expected_offer_version=1)),
                               ('import_promotion',dict(material,material_type='text',candidate={'extracted_rules':[]}))]:
            with self.subTest(operation=operation), self.assertRaisesRegex(TravelError,'trusted_ingress_required'):
                self.service.call(operation,dict(args,request_key='fake'))

    def test_ingress_requires_turn_and_turn_cannot_be_rebound(self):
        who=dict(sender_id='owner',chat_id='chat',message_id='m')
        with self.assertRaisesRegex(TravelError,'trusted_turn_required'):
            self.service.call('register_ingress',dict(who,tool='compare_flights',arguments={'query':query()}))
        from .travel_fixture import register_turn
        turn=register_turn(self.service.call,who)
        self.assertEqual(register_turn(self.service.call,who),turn)
        with self.assertRaisesRegex(TravelError,'turn_payload_conflict'):
            register_turn(self.service.call,who,'other text')

    def card_args(self):
        from .test_travel_contracts import offer
        from .travel_fixture import register_turn
        import json
        c=self.service.call('start_comparison',self.trusted())
        lease=self.service.call('lease_job',c)
        result=self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        self.service.call('finish_job',dict(lease,expected_revision=result['revision']))
        c=self.service.call('read_comparison',c)
        actions=self.service.call('create_actions',c)
        aid=next(iter(actions.values()))[0]['action_ref']
        who=dict(sender_id='owner',chat_id='chat',message_id='card-event')
        turn=register_turn(self.service.call,who,'/card button '+json.dumps({'frugal_action_ref':aid}))
        args=turn['action']['arguments']
        args=dict(args,**self.service.call('register_ingress',dict(who,tool='verify_flight_offer',arguments=args)))
        return who,turn,args

    def test_consumed_card_exact_replay_survives_revision_and_expiry(self):
        from datetime import timedelta
        who,turn,args=self.card_args()
        prepared=self.service.call('prepare_verify',args)
        self.now+=timedelta(minutes=11)
        self.assertEqual(self.service.call('prepare_verify',args),prepared)
        self.assertTrue(self.service.call('authorize_tool',dict(tool='verify_flight_offer',arguments=args))['authorized'])
        with self.assertRaises(TravelError):
            self.service.call('prepare_verify',dict(args,expected_offer_version=2))

    def test_unconsumed_expired_card_rejected(self):
        from datetime import timedelta
        who,turn,args=self.card_args()
        self.now+=timedelta(minutes=11)
        with self.assertRaisesRegex(TravelError,'action_expired'):
            self.service.call('prepare_verify',args)

    def test_import_cannot_substitute_same_message_content(self):
        from .travel_fixture import register_turn
        who=dict(sender_id='owner',chat_id='chat',message_id='material-event')
        register_turn(self.service.call,who,'original sale')
        material=self.service.call('register_material',dict(who,kind='text',content='invented sale'))
        with self.assertRaisesRegex(TravelError,'material_turn_mismatch'):
            self.service.call('register_ingress',dict(who,tool='import_travel_offer',arguments=dict(material,material_type='text')))

    def test_watch_internal_helper_not_wire_operation(self):
        with self.assertRaisesRegex(TravelError,'unknown_travel_operation'):
            self.service.call('create_comparison',{'query':query(),'request_key':'watch:fake'})

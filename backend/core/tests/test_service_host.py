"""Real CoreClient framing -> server dispatch -> canonical Store, offline.

The loopback exercises JSON boundaries without claiming AF_UNIX bind acceptance.
A separate test runs the actual socket where the execution environment permits it.
"""
from core.tests.travel_fixture import ingress, travel_write
import base64
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core import contracts, actions
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import _RequestHandler, CoreServer
from assisthub_core.service_host import CoreServiceHost, MAX_INLINE_BYTES
from assisthub_core.memory_service import bind_host_memory
from assisthub_core.store import Store, WriterLockError
from assisthub_core.travel.service import TravelService
from .test_travel_contracts import query, NOW
from .test_ebook_resources import candidate, verification

SCOPES = {'secretary': {'owner':'owner','profile':'secretary'},
          'frugal': {'owner':'owner','profile':'frugal','chat':'chat'},
          'secretary-school': {'owner':'owner','profile':'secretary-school','chat':'school-chat'},
          'other': {'owner':'other','profile':'other','chat':'other-chat'}}


class LoopbackSocket:
    def __init__(self, handler): self.handler = handler
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def settimeout(self, value): pass
    def connect(self, path): pass
    def sendall(self, data):
        self.handler.wfile = io.BytesIO()
        self.handler._dispatch(data)
        self.response = io.BytesIO(self.handler.wfile.getvalue())
    def recv(self, size): return self.response.read(size)


class ServiceHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(lambda: self.store.close())
        self.memory_guard = bind_host_memory(self.store, provision=True)
        self.host = CoreServiceHost(self.store, SCOPES, clock=lambda:NOW, memory_guard=self.memory_guard)
        self.travel = TravelService(self.store, 'owner','chat', clock=lambda:NOW)
        self.handler = object.__new__(_RequestHandler)
        self.handler.server = SimpleNamespace(store=self.store, privileged=False,
            owner_server=SimpleNamespace(services=self.host, travel_service=self.travel,
                                         memory_guard=self.memory_guard))
        self.client = CoreClient('offline-json-loopback')
        self.socket_patch = patch('assisthub_core.core_protocol.socket.socket', side_effect=lambda *a,**kw:LoopbackSocket(self.handler))
        self.socket_patch.start()
        self.addCleanup(self.socket_patch.stop)

    def rejected(self, fn, code='SERVICE_REJECTED', message=None):
        with self.assertRaises(CoreError) as caught: fn()
        self.assertEqual(caught.exception.code, code)
        if message: self.assertIn(message, str(caught.exception))

    def start_research(self):
        return self.client.research('create_research_request', {'operation':'research_public', 'request_key':'r','payload':{'query':'fixture'}})['execution_id']

    def test_research_lifecycle_idempotency_and_restart(self):
        eid = self.start_research()
        self.assertEqual(self.start_research(),eid)
        attempt = self.client.research('begin_attempt', {'execution_id':eid})
        args = dict(execution_id=eid, **attempt)
        self.assertTrue(self.client.research('attempt_active', args))
        self.client.research('record_usage_refs', dict(args,usage_refs=['usage:fixture']))
        result = {'execution_id':eid,'status':'ok','sources':[{'url':'https://example.org'}]}
        self.client.research('record_research_result', dict(args,result=result))
        self.assertEqual(self.client.research('read_research_result', {'execution_id':eid}),result)
        self.store.close()
        self.store = Store(self.root/'core.db',self.root/'blobs')
        self.memory_guard = bind_host_memory(self.store)
        self.host = CoreServiceHost(self.store,SCOPES, memory_guard=self.memory_guard)
        self.handler.server.owner_server.services = self.host
        self.handler.server.owner_server.memory_guard = self.memory_guard
        self.handler.server.store = self.store
        self.assertEqual(self.client.research('read_research_result', {'execution_id':eid}),result)
        with self.assertRaises(WriterLockError): Store(self.root/'core.db',self.root/'blobs')

    def test_research_scope_and_late_attempt_refused(self):
        eid = self.start_research()
        self.rejected(lambda:self.client.research('read_research_result', {'execution_id':eid},scope='other'))
        attempt = self.client.research('begin_attempt', {'execution_id':eid})
        self.client.research('cancel_research_request', {'execution_id':eid})
        self.rejected(lambda:self.client.research('record_research_result', dict(execution_id=eid,result={'execution_id':eid,'status':'ok'},**attempt)),message='stale_attempt')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_results').fetchone()[0],0)

    def prepare_resource(self):
        r = self.client.resources('start_ebook_request', {'request_key':'r','query':{'title':'book'}})
        r = self.client.resources('record_candidates', {'request_id':r['request_id'],'expected_version':r['version'],
            'candidates':[candidate()], 'sources':[], 'status':'ok'})
        return self.client.resources('prepare_acquisition', {'request_id':r['request_id'],'candidate_id':'one','expected_candidate_version':r['version'],'request_key':'a'})

    def test_resource_bytes_and_receipts_over_json(self):
        acq = self.prepare_resource()
        body = b'%PDF-fixture\x00\xff'
        original = self.store.put_blob
        def checked(*args):
            self.assertFalse(self.store.conn.in_transaction)
            return original(*args)
        with patch.object(self.store,'put_blob',side_effect=checked):
            artifact = self.client.resources('adopt_artifact', {'acquisition_id':acq['acquisition_id'],
                'content_b64':base64.b64encode(body).decode(), 'media_type':'application/pdf','verification':verification()})
        content = self.client.resources('artifact_content', {'artifact_id':artifact['artifact_id'],'length':4})
        self.assertEqual(base64.b64decode(content['content_b64']),body[:4])
        self.assertFalse(content['eof'])
        self.rejected(lambda:self.client.resources('artifact_content', {'artifact_id':artifact['artifact_id']},scope='other'))
        delivery = self.client.resources('claim_delivery', {'artifact_id':artifact['artifact_id'],'request_key':'d'})
        self.assertTrue(delivery['claimed'])
        self.assertFalse(self.client.resources('claim_delivery', {'artifact_id':artifact['artifact_id'],'request_key':'d'})['claimed'])
        self.client.resources('cancel_request', {'request_id':acq['request_id']})
        self.rejected(lambda:self.client.resources('check_delivery', {'delivery_id':delivery['delivery_id']}))
        self.assertEqual(self.client.resources('delivery_readback_target', {'delivery_id':delivery['delivery_id']})['target_chat'],'chat')

    def test_resource_wire_validation_before_blob_write(self):
        for a in ({'content_b64':'!'}, {'content_b64':'YQ==','owner':'other'}, {'content': 'abc'},
                  {'content_b64':'A'*(4*((MAX_INLINE_BYTES+2)//3)+1)}):
            self.rejected(lambda:self.client.resources('adopt_artifact', a),
                          code='SERVICE_REJECTED' if 'owner' in a else 'BAD_REQUEST')
        self.assertEqual(list((self.root/'blobs').iterdir()),[])

    def test_learning_host_grant_then_worker_lease_and_fence(self):
        self.rejected(lambda:self.client.learning_host('register_artifact',{}),message='host_channel_required')
        self.rejected(lambda:self.client.skills_release('execute',{}),message='host_channel_required')
        self.handler.server.privileged = True
        self.client.learning_host('register_artifact',dict(artifact_ref='book',revision='revision',title='Book',author='Author',
            units=[{'unit_ref':'one','locator':{'page':1},'text':'One verified unit.'}]))
        key = self.client.learning_host('trusted_enrollment',dict(sender='owner',profile='secretary-school',event_id='event',
            text='/school enroll learn',artifact_ref='book'))
        self.handler.server.privileged = False
        eid = self.client.learning('enroll',{'request_key':key})['enrollment_id']
        claim = self.client.learning('claim_unit',{'enrollment_id':eid})
        args = {k:claim[k] for k in ('enrollment_id','unit_ref','operation_id','attempt_id')}
        self.assertEqual(self.client.learning('read_unit',args),{'text':'One verified unit.'})
        self.client.learning('manage',{'enrollment_id':eid,'operation':'revoke'})
        self.rejected(lambda:self.client.learning('read_unit',args),message='grant_inactive')
        for operation in ('register_artifact','trusted_enrollment','_text'):
            self.rejected(lambda:self.client.learning(operation,{}))
        self.rejected(lambda:self.client.learning('enroll',{'request_key':'forged'}),message='trusted_grant_required')

    def promotion_args(self):
        comparison = travel_write(self.travel.call, 'start_comparison', {'query':query(),'request_key':'trip'}, owner='owner')
        args = {'comparison_id':comparison['comparison_id'],'expected_revision':comparison['revision'],'query':'offers'}
        key = ingress(self.travel.call, {'sender_id':'owner','chat_id':'chat','message_id':'msg',
            'tool':'find_travel_promotions','arguments':args})['request_key']
        return dict(args,request_key=key)

    def test_promotion_prepare_finish_and_unknown_replay(self):
        args = self.promotion_args()
        first = self.client.promotions('prepare',args)
        self.assertTrue(first['prepared'])
        self.assertNotIn('query',first['trip'])
        repeat = self.client.promotions('prepare',args)
        self.assertFalse(repeat['prepared'])
        self.assertEqual(repeat['result']['status'],'unknown')
        result = {'status':'unknown','candidate_count':0,'applied':False,'eligibility':'unknown','usage_refs':['usage:1'],'evidence':[]}
        self.assertEqual(self.client.promotions('finish',dict(args,candidates=[],result=result)),result)
        self.assertEqual(self.client.promotions('read',args),result)
        self.assertEqual(self.client.promotions('finish',dict(args,candidates=[],result=result)),result)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_watches').fetchone()[0],0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_promotions').fetchone()[0],0)

    def test_promotion_validated_candidate_and_stale_revision(self):
        from adapters.flight_compare.intelligence import extract
        from adapters.flight_compare.promotions import Material, ImportContext
        args = self.promotion_args()
        self.client.promotions('prepare',args)
        c = extract(Material('fixture:promo','text','No confirmed discount.'),ImportContext(NOW))
        result = {'status':'partial','candidate_count':1,'applied':False,'eligibility':'unknown','usage_refs':[],'evidence':[]}
        self.client.promotions('finish',dict(args,candidates=[c],result=result))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM p7_candidates').fetchone()[0],1)
        self.store.conn.execute('UPDATE travel_comparisons SET revision=revision+1 WHERE id=?',(args['comparison_id'],))
        self.rejected(lambda:self.client.promotions('finish',dict(args,candidates=[c],result=result)),message='comparison_revision_changed')

    def test_promotion_requires_trusted_ingress(self):
        args = self.promotion_args()
        for altered in (dict(args,request_key='fake'),dict(args,query='altered'),dict(args,owner='other')):
            self.rejected(lambda:self.client.promotions('prepare',altered))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM p7_requests').fetchone()[0],0)

    def test_missing_dependencies_and_malformed_wire_fail_closed(self):
        self.handler.server.privileged = True
        self.rejected(lambda:self.client.skills_release('execute',{'action_id':'a'}),code='SERVICE_UNAVAILABLE')
        self.rejected(lambda:self.client.research('read_research_result',{},scope='missing'),code='SERVICE_UNAVAILABLE')
        for request in ({'operation':3},{'operation':'_row'},{'operation':'begin_attempt','args':[]},
                        {'operation':'begin_attempt','args':{},'owner':'fake'}):
            self.rejected(lambda:self.client.call('research',dict(scope='secretary',**request)),code='BAD_REQUEST')
        self.rejected(lambda:self.client.research('begin_attempt',{}),code='BAD_REQUEST')
        self.assertEqual(self.client.ping()['schema_version'],contracts.SCHEMA_VERSION)

    def test_memory_missing_guard_and_malformed_controls_fail_closed(self):
        self.handler.server.privileged = True
        self.host.memory.bindings = {'fixture': dict(owner_ref='owner', scope='secretary', read=True, write=True)}
        # A real current guard must serve the same valid selector before faults.
        snapshot = self.client.memory('get_memory_snapshot', {}, selector='fixture')
        self.assertEqual(snapshot['facts'], [])
        self.assertEqual(snapshot['recovery_guard']['state'], 'ready')
        operations = (
            ('get_context', {}), ('get_memory_snapshot', {}),
            ('upsert_context', dict(subject_key='blocked', summary='must not persist')),
            ('close_context', dict(subject_key='blocked', expected_version=1)),
            ('withdraw_context', dict(subject_key='blocked', expected_version=1)),
        )
        for fault, path, reason in (
                ('absent_guard', None, 'memory_current_authority_unavailable'),
                ('malformed_control', self.memory_guard.control_path, 'memory_recovery_quarantined'),
                ('malformed_authority', self.memory_guard.authority.control_path, 'memory_current_authority_unavailable')):
            with self.subTest(fault=fault):
                original = path.read_bytes() if path is not None else None
                if path is not None:
                    path.write_text('{')
                try:
                    with patch.object(self.host.memory, 'recovery_guard',
                                      None if path is None else self.memory_guard), \
                         patch.object(self.store, 'command', side_effect=AssertionError('Memory write I/O')) as command, \
                         patch('assisthub_core.memory_service.open_reader', side_effect=AssertionError('Memory read I/O')) as reader:
                        for operation, args in operations:
                            with self.subTest(operation=operation):
                                self.rejected(lambda:self.client.memory(operation, args, selector='fixture'),
                                              code='SERVICE_UNAVAILABLE', message=reason)
                        command.assert_not_called()
                        reader.assert_not_called()
                        self.assertTrue(self.start_research())
                        self.assertEqual(self.client.ping()['schema_version'], contracts.SCHEMA_VERSION)
                finally:
                    if path is not None:
                        path.write_bytes(original)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM context_items').fetchone()[0], 0)
        self.assertEqual(self.client.memory('get_memory_snapshot', {}, selector='fixture')['recovery_guard']['state'], 'ready')

    def test_release_service_validates_confirmation_and_io_boundary(self):
        from assisthub_core.skills_release import SkillReleaseService
        from adapters.secretary_school.tests.test_skill_candidates import document, records, Scenarios
        from .test_skill_release import Confirmations
        self.handler.server.privileged = True
        confirmation = Confirmations()
        test = self
        class Publisher:
            def apply(self, plan):
                test.assertFalse(test.store.conn.in_transaction)
                return {'status':'ok','evidence':[{'profile':t['profile'],'observed':
                    {'version':t['version'],'content_hash':t['content_hash']}} for t in plan['targets']]}
            def readback(self, plan):
                raise AssertionError('completed release must not repeat IO')
        self.host.release = SkillReleaseService(self.store,records(),['read_calendar'],Scenarios(),confirmation,Publisher(),['mimi-secretary'])
        draft = self.client.skills_release('save',{'document':document()})
        action = self.client.skills_release('stage',{'skill':'meeting-brief','version':draft['version'],'profiles':['mimi-secretary']})
        self.rejected(lambda:self.client.skills_release('approve',{'action_id':action['id'],'confirmation':'model-says-yes'}))
        self.rejected(lambda:self.client.skills_release('execute',{'action_id':action['id']}))
        confirmation.grants['trusted-event'] = action['body_hash']
        self.client.skills_release('approve',{'action_id':action['id'],'confirmation':'trusted-event'})
        result = self.client.skills_release('execute',{'action_id':action['id']})
        self.assertEqual(result['status'],'ok')
        self.assertEqual(self.client.skills_release('execute',{'action_id':action['id']}),result)
        self.assertEqual(self.client.skills_release('recover',{'action_id':action['id']}),result)
        self.assertEqual(self.client.skills_release('discovery_status',{'profile':'mimi-secretary','skill':'meeting-brief'})['status'],'ok')
        self.rejected(lambda:self.client.skills_release('execute',{'action_id':action['id'],'now':'forged'}),code='BAD_REQUEST')
        self.client.skills_release('revoke_source',{'source_id':next(iter(draft['sources'].values()))['source_id']})
        self.assertEqual(self.client.skills_release('discovery_status',{'profile':'mimi-secretary','skill':'meeting-brief'})['status'],'needs_review')

    def test_profile_names_registered_without_exposing_host_operations(self):
        from assisthub_core.tools.mcp_server import EXPOSED_TOOLS, handle_message
        for name in ('research_public','inspect_github','get_research_result','find_ebooks',
                     'get_ebook_request','acquire_ebook','deliver_ebook','enroll_learning_book',
                     'study_book','get_learning_progress','query_learned_material','manage_learning','find_travel_promotions'):
            contracts.make_tool_response(name,'unknown',NOW.isoformat(),coverage_gaps=['fixture'])
            self.assertNotIn(name,EXPOSED_TOOLS)
        for name in ('register_artifact','trusted_enrollment','approve','execute','artifact_content'):
            self.assertIn('error',handle_message({'id':1,'method':'tools/call','params':{'name':name,'arguments':{}}},None))


class ActualPackageSocket(unittest.TestCase):
    def test_host_socket_must_be_separate(self):
        with self.assertRaisesRegex(ValueError,"host_socket_must_be_separate"):
            CoreServer("unused","unused","same",host_socket_path="./same")

    def test_research_socket_roundtrip(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            root = Path(td)
            with CoreServer(root/'db',root/'blobs',root/'sock',service_scopes=SCOPES,host_socket_path=root/'host'):
                import stat
                self.assertEqual(stat.S_IMODE((root/'host').stat().st_mode),0o600)
                client = CoreClient(root/'sock')
                request = client.research('create_research_request', {'operation':'research_public','request_key':'socket','payload':{}})
                self.assertEqual(client.research('read_research_result',{'execution_id':request['execution_id']})['status'],'unknown')

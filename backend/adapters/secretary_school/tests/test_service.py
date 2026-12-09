import asyncio
import unittest
from adapters.secretary_school.tests.test_reader import epub_bytes
from pathlib import Path
import tempfile
from assisthub_core.store import Store
from assisthub_core import contracts
from assisthub_core.learning.service import LearningService
from adapters.secretary_school.reader import read_book
from adapters.secretary_school.service import SchoolService, ExecutionResult
from adapters.secretary_school.mcp_server import Bridge


class FakeRunner:
    def __init__(self, core, mode='ok'):
        self.core,self.mode,self.requests=core,mode,[]
    async def execute(self, request):
        assert not self.core.store.conn.in_transaction
        self.requests.append(request)
        source=request.input_payload
        note=dict(source_ref=source['source_ref'],locator=source['locator'],author_claim='An interpretation',
            supporting_excerpt=source['text'][:20],method=None,conditions=None,exceptions=None,example=None,
            secretary_application_proposal='A proposal, not an author quote', disagreements=['Other sources may disagree'], unknowns=['Not tested'])
        if self.mode=='bad_quote': note['supporting_excerpt']='NOT IN ANY INPUT'
        return ExecutionResult(request.execution_id, self.mode if self.mode in ('unknown','partial','failed') else 'ok',
                               note, [], ['Not tested'], [], ['usage-attempt'])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.store=Store(root/'core.db',root/'blobs');self.addCleanup(lambda: self.store.close())
        version = self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
        self.assertEqual(int(version), contracts.SCHEMA_VERSION)
        self.core=LearningService(self.store,'owner')
        path=root/'book.epub';path.write_bytes(epub_bytes())
        doc=read_book(path)
        self.core.register_artifact('book',doc.revision,'Meeting Guide','Alice',doc.units)
        self.key=self.core.trusted_enrollment(sender='owner',profile='secretary-school',event_id='event',text='/school enroll 秘书工作',artifact_ref='book')
        self.runner=FakeRunner(self.core)
        self.service=SchoolService(self.core,self.runner)
        self.bridge=Bridge(self.service, enrollment_key=lambda:self.key)

    def call(self,name,args): return asyncio.run(self.bridge.call_tool(name,args))

    def test_mcp_two_units_progress_recall_and_private_fields(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        result=self.call('study_book',{'enrollment_id':eid,'batch_limit':2})
        self.assertEqual(result['status'],'ok')
        progress=self.call('get_learning_progress',{'enrollment_id':eid})['data']
        self.assertEqual(len(progress['read_units']),2)
        self.assertFalse(progress['book_complete'])
        found=self.call('query_learned_material',{'query':'会议'})['data']['records']
        self.assertEqual(len(found),1)
        self.assertEqual(found[0]['note']['author_claim_verification'],'unverified_interpretation')
        rendered=str(result)+str(found)
        for private in ('request_key','owner','source_ref','artifact_ref','operation_id','attempt_id'):
            self.assertNotIn(private,rendered)
        self.assertEqual(self.runner.requests[0].task_kind,'book_note')
        self.assertNotIn('Record decisions.',self.runner.requests[0].input_payload['text'])

    def test_unknown_partial_and_bad_quotes_preserve_unknown_without_progress(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        for mode in ('unknown','partial','bad_quote','failed'):
            self.runner.mode=mode
            result=self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
            self.assertNotEqual(result['status'],'ok')
            progress=self.call('get_learning_progress',{'enrollment_id':eid})['data']
            self.assertEqual(progress['read_units'],[])
            self.assertIsNone(progress['cost_usd'])
            self.assertEqual(progress['cost_status'],'unknown')

    def test_default_batch_finishes_all_units_and_repeat_does_not_rerun(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        result=self.call('study_book',{'enrollment_id':eid})
        self.assertTrue(result['data']['progress']['book_complete'])
        self.assertEqual(result['data']['committed_units'],3)
        result=self.call('study_book',{'enrollment_id':eid})
        self.assertEqual(result['data']['committed_units'],0)
        self.assertEqual(len(self.runner.requests),3)
        self.assertEqual([request.budget['timeout_seconds'] for request in self.runner.requests],[60,60,60])

    def test_provider_errors_not_exposed_as_progress_and_unknowns_persist(self):
        async def unavailable(request):
            return ExecutionResult(request.execution_id,'unknown',None,[],['Still uncertain'],
                ['private material handle source-secret; owner private-user'], ['usage-failure'])
        self.runner.execute=unavailable
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        result=self.call('get_learning_progress',{'enrollment_id':eid})
        self.assertEqual(result['data']['last_unknowns'],['Still uncertain'])
        self.assertEqual(result['data']['last_errors'],['learning_execution_incomplete'])
        self.assertNotIn('source-secret',str(result))
        self.assertNotIn('private-user',str(result))

    def test_note_validation_codes_persist_without_record_or_rejected_payload(self):
        import json
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.runner.mode='bad_quote'
        result=self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        codes=['note_evidence_invalid','note_validation:excerpt_not_in_unit','note_field:supporting_excerpt']
        self.assertEqual(result['status'],'unknown')
        self.assertEqual(result['data']['committed_units'],0)
        self.assertEqual(len(self.runner.requests),1)
        for code in codes:
            self.assertIn(code,result['data']['unknowns'])
        row=self.store.conn.execute('SELECT status,errors_json,unknowns_json FROM school_attempts').fetchone()
        self.assertEqual(row['status'],'unknown')
        self.assertEqual(json.loads(row['errors_json']),codes)
        self.assertEqual(json.loads(row['unknowns_json']),['Not tested']+codes)
        self.assertNotIn('NOT IN ANY INPUT',str(dict(row)))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_records').fetchone()[0],0)

    def test_p2_runner_fake_transport_roundtrip_and_usage(self):
        import json
        from adapters.intelligence import ExecutionContext
        from adapters.intelligence.openrouter_client import HTTPResponse
        from adapters.secretary_school import make_execution_port
        from adapters.secretary_school.notes import BOOK_NOTE_SCHEMA, strict_locator
        text = ''.join(f'Passage {i}: Keep  exact spacing; record the selected decision. ' for i in range(35))
        path = Path(self.tmp.name)/'choices.epub'
        path.write_bytes(epub_bytes(text, second=False))
        doc = read_book(path)
        unit = max(doc.units, key=lambda item: len(item['text']))
        self.core.register_artifact('choice-book', doc.revision, 'Choice Guide', 'Alice', doc.units)
        self.key = self.core.trusted_enrollment(sender='owner', profile='secretary-school',
            event_id='choice-event', text='/school enroll 秘书工作', artifact_ref='choice-book')
        calls = []; timeouts = []
        async def transport(url, headers, body, timeout):
            self.assertFalse(self.store.conn.in_transaction)
            calls.append(body); timeouts.append(timeout)
            source = json.loads(body['messages'][1]['content'])['input']
            self.assertEqual(source['excerpt_choices'],
                body['response_format']['json_schema']['schema']['properties']['supporting_excerpt']['enum'])
            note = {key: None for key in BOOK_NOTE_SCHEMA['properties']}
            note.update(source_ref=source['source_ref'], locator=source['locator'],
                        supporting_excerpt=source['excerpt_choices'][1],
                        author_claim='Selected quote interpretation', disagreements=[], unknowns=[])
            return HTTPResponse(200, {'choices':[{'finish_reason':'stop', 'message':{'content':json.dumps(note)}}]})
        self.service.runner = make_execution_port(
            context=ExecutionContext('owner', 'secretary-school', 'learning', frozenset()),
            env={'LUNA_MODEL':'fixture/semantic','OPENROUTER_API_KEY':'synthetic-key'}, transport=transport,
            submit_usage=self.store.record_usage, spool_dir=Path(self.tmp.name)/'usage')
        eid = self.call('enroll_learning_book', {})['data']['enrollment_id']
        result = self.call('study_book', {'enrollment_id':eid, 'batch_limit':1, 'unit_ref':unit['unit_ref']})
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(result['data']['committed_units'], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(timeouts, [60])
        wire_schema=calls[0]['response_format']['json_schema']['schema']
        from adapters.secretary_school.notes import book_note_schema
        source=json.loads(calls[0]['messages'][1]['content'])['input']
        self.assertEqual(wire_schema,book_note_schema(source['text']))
        self.assertEqual(len(source['excerpt_choices']),6)
        self.assertEqual(source['text'],unit['text'])
        self.assertEqual(source['locator'],strict_locator(unit['locator']))
        self.assertEqual([source['source_ref']],json.loads(calls[0]['messages'][1]['content'])['source_refs'])
        learned=self.call('query_learned_material',{'query':'Selected quote interpretation'})['data']['records']
        self.assertEqual(len(learned),1)
        self.assertEqual(learned[0]['note']['supporting_excerpt'],source['excerpt_choices'][1])
        self.assertIn('Keep  exact spacing;',learned[0]['note']['supporting_excerpt'])
        self.assertIn('exact contiguous substring',wire_schema['properties']['supporting_excerpt']['description'])
        self.assertIn('unchanged',wire_schema['properties']['locator']['description'])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0], 1)

    def test_p2_transport_timeout_is_unknown_without_automatic_retry(self):
        from adapters.intelligence import ExecutionContext
        from adapters.secretary_school import make_execution_port
        timeouts=[]
        async def transport(url, headers, body, timeout):
            timeouts.append(timeout)
            raise TimeoutError('offline timeout fixture')
        self.service.runner=make_execution_port(
            context=ExecutionContext('owner','secretary-school','learning',frozenset()),
            env={'LUNA_MODEL':'fixture/semantic','OPENROUTER_API_KEY':'synthetic-key'},transport=transport,
            submit_usage=self.store.record_usage,spool_dir=Path(self.tmp.name)/'usage')
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        result=self.call('study_book',{'enrollment_id':eid,'batch_limit':3})
        self.assertEqual(timeouts,[60])
        self.assertEqual(result['status'],'unknown',result)
        self.assertEqual(result['data']['committed_units'],0)
        self.assertIn('p2_status:uncertain',result['data']['unknowns'])
        attempt=self.store.conn.execute('SELECT status,errors_json FROM school_attempts').fetchone()
        self.assertEqual(attempt['status'],'unknown')
        self.assertIn('provider_execution_unknown',attempt['errors_json'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_attempts').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_records').fetchone()[0],0)

    def test_model_cannot_supply_identity_path_grant_or_raise_batch(self):
        for args in ({'request_key':self.key},{'owner':'owner'},{'artifact_ref':'book'},{'approved':True}):
            self.assertEqual(self.call('enroll_learning_book',args)['status'],'failed')
        self.assertEqual(asyncio.run(Bridge(self.service).call_tool('enroll_learning_book',{}))['status'],'failed')
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.assertEqual(self.call('study_book',{'enrollment_id':eid,'batch_limit':4})['status'],'failed')
        self.assertEqual(self.call('propose_secretary_skill',{})['status'],'failed')
        self.assertEqual(self.call('study_book',{'enrollment_id':eid,'path':'/etc/passwd'})['status'],'failed')

if __name__=='__main__': unittest.main()

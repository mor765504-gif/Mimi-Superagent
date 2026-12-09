from core.tests.authority_fixture import school_binding
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from adapters.moodle_gateway.service import MoodleGatewayService
from adapters.moodle_gateway.tests.fakes import FakeCore, FakeNode, FakePackager, FakePublisher, host_context, clock, REF, result
from adapters.secretary_school.core_port import MoodleCorePort
from adapters.secretary_school.provider import MoodleProvider
from adapters.secretary_school.identity import SchoolObjectRef


class MoodleProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='assisthub-u-',dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.core=FakeCore(Path(self.tmp.name));self.addCleanup(self.core.store.close)
        self.node=FakeNode()
        gateway=MoodleGatewayService(self.node,self.core,host_ctx=dict(host_context(self.tmp.name),scope='secretary-school'),
                    publisher=FakePublisher(),packager=FakePackager(),clock=clock)
        core=SimpleNamespace(store=self.core.store,moodle_gateway=gateway,
                moodle_gateway_owner_ref='synthetic-owner',tool_scope='secretary-school')
        self.port=MoodleCorePort(core,owner='synthetic-owner',binding_ref=school_binding(core,'synthetic-owner'))
        self.provider=MoodleProvider(self.port,site_ref=REF['site_ref'],account_ref=REF['account_ref'],
                                     term_ref=None,query='Synthetic',freshness='current')

    def test_current_binding_account_mismatch_denies_before_node(self):
        from assisthub_core.tools.authority import HostIdentity
        core=self.port.core
        identity=HostIdentity('synthetic-owner','secretary-school','other-account','secretary-school',2)
        self.port.binding_ref=core.tool_authority.register(current=lambda:identity,permits=lambda *_:True)
        before=len(self.node.calls)
        with self.assertRaises(PermissionError):self.port.call('search_moodle',{'query':'Synthetic'})
        self.assertEqual(len(self.node.calls),before)

    def test_actual_moodle_core_port_gateway_and_school_service_read(self):
        from adapters.secretary_school.service import StudentPackService
        result=StudentPackService(self.provider).read('assignments')
        self.assertEqual(result.status,'ok',result.gaps)
        ref=result.observations[0].ref
        self.assertIsNone(ref.term_ref)
        self.assertEqual(ref.kind,'assignment'); self.assertEqual(ref.object_id,3001)
        self.assertEqual(self.node.calls[0][1]['query'],'Synthetic')
        self.assertEqual(self.node.calls[0][1]['scope']['kind'],'assign')
        read=self.provider.read_object(ref)
        self.assertEqual(read.observations[0].data['text'],'Synthetic content')
        self.assertFalse(read.observations[0].data['official_compliance'])
        self.assertEqual(self.node.calls[-1][0],'read')
        self.assertGreater(self.core.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],0)

    def test_known_course_discovery_is_honestly_partial(self):
        r=self.provider.read_courses()
        self.assertEqual(r.status,'partial')
        self.assertEqual(r.observations[0].ref.kind,'course')
        self.assertIn('moodle_course_metadata_not_exposed',r.gaps)

    def test_actual_gateway_assignment_dates_material_to_deadline_candidate(self):
        from adapters.moodle_gateway.tests.fakes import bundle,evidence,result
        from adapters.secretary_school.deadline_mapping import DeadlineEvidence,DeadlineTarget
        from adapters.secretary_school.service import StudentPackService
        import hashlib
        raw=b'<time datetime="2026-10-12T04:00:00Z">Synthetic assignment dates</time>'
        sha=hashlib.sha256(raw).hexdigest()
        original=Path(self.tmp.name)/'dates.html';original.write_bytes(raw)
        self.core.staged['staging:synthetic']=original
        ev=dict(evidence(sha),kind='web_snapshot',mime='text/html',original_name=None)
        # Synthetic wire shape unit check; the separate default consumer test
        # below the host boundary exercises real native-generated evidence.
        b=bundle();b.update(components=[dict(name='dates',status='fetched',
            data={'due':{'value':'2026-10-12T04:00:00Z','source':'teacher_page','timezone':'UTC'}},evidence_refs=[ev])],
            evidence_refs=[ev],coverage={'scope':'assignment','items':[{'name':'dates','status':'fetched'}],
                                        'complete_within_scope':True})
        node=self.node;actual=node.call
        def call(operation,params,*,request_id=None):
            if operation=='read':
                node.calls.append((operation,params))
                r=result({'object_ref':REF,'content':b,'originals':[
                    {'staging_ref':'staging:synthetic','sha256':sha,'size':len(raw)}]})
                r['evidence']=[ev];r['request_id']=request_id
                return r
            return actual(operation,params,request_id=request_id)
        node.call=call
        self.provider.term_ref='T1'
        read=StudentPackService(self.provider).read('deadlines')
        self.assertEqual(read.status,'ok',read.gaps)
        obs=read.observations[0]
        self.assertEqual(obs.data['due_at'],'2026-10-12T04:00:00+00:00')
        self.assertEqual(obs.material_refs[0].sha256,sha)
        self.assertEqual(obs.material_refs[0].blob_ref,'blob:'+sha)
        env=read.envelopes('moodle','2026-10-07T04:00:00Z')[0];self.core.store.ingest(env)
        row=dict(self.core.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=?',
                  (env['idempotency_key'],)).fetchone())
        evidence=DeadlineEvidence.from_source_event(obs,row)
        task=self.core.store.command('record_task',{'title':'Synthetic assignment','due':'2026-10-10'})['task']
        target=DeadlineTarget.from_task(obs.ref,task,deadline_authority='lms')
        candidate=StudentPackService(self.provider).prepare_deadline(target,[evidence])
        self.assertEqual(candidate.effects[0]['args']['due'],obs.data['due_at'])

    def successor_deadline_response(self):
        from adapters.moodle_gateway.tests.fakes import bundle,evidence
        import hashlib
        raw=b'<time datetime="2026-10-15T04:00:00Z">Due</time>'
        sha=hashlib.sha256(raw).hexdigest()
        staged=Path(self.tmp.name)/'successor-date.html';staged.write_bytes(raw)
        self.core.staged['staging:successor-date.html']=staged
        self.provider=MoodleProvider(self.port,site_ref=REF['site_ref'],account_ref=REF['account_ref'],
            term_ref='T2',cohort_ref='B',freshness='current')
        ref=SchoolObjectRef.from_moodle_ref(dict(REF,kind='course_module',object_id=2001),term_ref='T2',cohort_ref='B')
        ev=dict(evidence(sha,'staging:successor-date.html'),source_ref=ref.to_moodle_ref(),
            kind='web_snapshot',mime='text/html',original_name=None)
        b=bundle();b['components']=[dict(name='dates',status='fetched',
            data={'due':{'value':'2026-10-15T04:00:00Z','source':'Due','timezone':'UTC'}},evidence_refs=[ev])]
        b['coverage']['items']=[dict(name='dates',status='fetched')];b['evidence_refs']=[ev]
        value=result(dict(object_ref=ref.to_moodle_ref(),content=b,originals=[dict(
            staging_ref=ev['blob_ref'],sha256=sha,size=len(raw))]))
        value['evidence']=[ev];self.node.response=value
        return ref,value

    def test_successor_exact_seven_field_cmid_without_query_preserves_source_and_instance(self):
        ref,_=self.successor_deadline_response()
        read=self.provider.read_deadlines(ref.course_ref,object_ref=ref)
        self.assertEqual(read.status,'ok',read.gaps)
        self.assertIsNone(self.provider.query)
        self.assertEqual(self.node.calls,[('read',dict(object_ref=ref.to_moodle_ref(),freshness='current'))])
        observation=read.observations[0]
        self.assertEqual(observation.ref,ref);self.assertEqual(observation.source_ref,ref.to_moodle_ref())
        self.assertEqual(observation.data['due_at'],'2026-10-15T04:00:00+00:00')
        self.assertEqual(observation.data['content']['assignment_ref'],REF)
        self.assertEqual(observation.material_refs[0].source_ref,ref.to_moodle_ref())
        self.assertEqual(observation.material_refs[0].kind,'web_snapshot')

    def test_successor_invalid_exact_selection_never_calls_native_or_guesses_query(self):
        from dataclasses import replace
        ref,_=self.successor_deadline_response()
        for wrong in (ref.to_dict(),replace(ref,term_ref='foreign'),replace(ref,cohort_ref='A'),
                      replace(ref,site_ref='foreign'),replace(ref,account_ref='foreign')):
            with self.subTest(wrong=wrong),self.assertRaises(ValueError):
                self.provider.read_deadlines(object_ref=wrong)
        for wrong_course in (999,str(ref.course_ref)):
            with self.assertRaises(ValueError):self.provider.read_deadlines(wrong_course,object_ref=ref)
        self.assertEqual(self.node.calls,[])
        self.assertEqual(self.provider.read_deadlines().gaps,('moodle_catalog_query_required',))
        self.assertEqual(self.node.calls,[])

    def test_successor_wrong_native_relationship_or_missing_date_evidence_is_unresolved(self):
        for change in ('course','kind','instance','cmid','source','missing','duplicate','original'):
            ref,value=self.successor_deadline_response()
            b=value['data']['content'];ev=b['components'][0]['evidence_refs'][0]
            if change=='course':b['assignment_ref']=dict(REF,course_id=999)
            if change=='kind':b['assignment_ref']=dict(REF,kind='course_module')
            if change=='instance':ev['module_instance_id']=999
            if change=='cmid':ev['cmid']=999
            if change=='source':ev['source_ref']=dict(ref.to_moodle_ref(),object_id=999)
            if change=='missing':b['components'][0]['evidence_refs']=[]
            if change=='duplicate':b['components'].append(dict(b['components'][0]))
            if change=='original':ev['kind']='original'
            self.node.response=value
            with self.subTest(change=change):
                read=self.provider.read_deadlines(object_ref=ref)
                self.assertNotEqual(read.status,'ok');self.assertEqual(read.observations,())

    def test_successor_partial_or_unknown_due_cannot_supply_complete_deadline(self):
        for change in ('partial','coverage','due'):
            ref,value=self.successor_deadline_response()
            if change=='partial':value['outcome']='partial'
            if change=='coverage':value['data']['content']['coverage']['complete_within_scope']=False
            if change=='due':value['data']['content']['components'][0]['data']['due']['value']=None
            self.node.response=value
            with self.subTest(change=change):
                read=self.provider.read_deadlines(object_ref=ref)
                self.assertNotEqual(read.status,'ok')

    def test_host_pinned_documents_and_missing_semantic_feeds(self):
        p=MoodleProvider(self.port,site_ref=REF['site_ref'],account_ref=REF['account_ref'],query='Synthetic',
                         observation_refs={'timetable':(REF,),'attendance':(REF,)},freshness='current')
        for read in (p.read_timetable,p.read_attendance):
            r=read();self.assertEqual(r.status,'partial')
            self.assertFalse(r.observations[0].data['official_compliance'])
        self.assertEqual(self.provider.read_attendance().status,'unavailable')
        self.assertEqual(self.provider.read_timetable().status,'unavailable')

    def test_auth_running_partial_and_forged_identity(self):
        self.node.response=result(None,'login_required')
        self.assertEqual(self.provider.read_assignments().status,'needs_authorization')
        self.node.response=result({'catalog':[{'object_ref':dict(REF,account_ref='wrong')}]})
        r=self.provider.read_assignments(); self.assertEqual(r.status,'unavailable');self.assertEqual(r.observations,())
        ref=SchoolObjectRef.from_moodle_ref(dict(REF,site_ref='wrong'))
        before=len(self.node.calls)
        with self.assertRaises(ValueError):self.provider.read_object(ref)
        self.assertEqual(len(self.node.calls),before)
        self.node.response=result({'catalog':[{'object_ref':REF}]},'partial')
        self.assertEqual(self.provider.read_assignments().status,'partial')

    def test_consuming_envelopes_distinguish_accounts_sites_terms_and_cohorts(self):
        from dataclasses import replace
        from adapters.secretary_school.tests.test_ics_provider import provider,calendar
        from adapters.secretary_school.manual_provider import ManualProvider
        from adapters.secretary_school.tests.test_manual_provider import material,evidence
        from adapters.secretary_school.deadline_mapping import DeadlineEvidence,DeadlineTarget,build_deadline_candidate
        refs=[SchoolObjectRef.from_moodle_ref(REF,term_ref='T1',cohort_ref='B')]
        refs+=[replace(refs[0],**patch) for patch in ({'site_ref':'another-site'},{'account_ref':'another-student'},
                            {'term_ref':'T2'},{'cohort_ref':'A'})]
        moodle=[];manual=[];ics=[]
        # Actual facade normalization/read port and actual canonical ingestion,
        # not just identity comparison. Synthetic transport has no remote auth.
        for i,ref in enumerate(refs):
            class ReadPort:
                def call(_,name,args):
                    from assisthub_core.contracts import make_tool_response
                    return make_tool_response(name,'ok','2026-10-07T04:00:00Z',
                        data={'catalog':[{'object_ref':ref.to_moodle_ref(),'title':'Same course object'}]})
            p=MoodleProvider(ReadPort(),site_ref=ref.site_ref,account_ref=ref.account_ref,
                            term_ref=ref.term_ref,cohort_ref=ref.cohort_ref,query='Same')
            read=p.read_assignments();moodle+=read.envelopes('moodle','2026-10-07T04:00:00Z')
            manual_read=ManualProvider(ref,material(),(evidence(),),category='assignment',facts={
                'due_at':'2026-10-12','deadline_role':'manual','deadline_audience':'cohort'}).read_assignments()
            envelopes=manual_read.envelopes('manual','2026-10-07T04:00:00Z');manual+=envelopes
            self.core.store.ingest(envelopes[0])
            row=dict(self.core.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=?',
                         (envelopes[0]['idempotency_key'],)).fetchone())
            ev=DeadlineEvidence.from_source_event(manual_read.observations[0],row)
            task=self.core.store.command('record_task',{'title':'Task '+str(i),'due':'2026-10-10','request_key':'instance:'+str(i)})['task']
            target=DeadlineTarget.from_task(ref,task)
            candidate=build_deadline_candidate(target,[ev],request_key='host:'+str(i))
            self.assertEqual(candidate.proposal['observation_refs'][0]['idempotency_key'],envelopes[0]['idempotency_key'])
            if i:
                foreign=build_deadline_candidate(target,[previous],request_key='foreign')
                self.assertTrue(foreign.unresolved);self.assertIsNone(foreign.proposal)
            previous=ev
            from adapters.secretary_school.ics_provider import ICSProvider
            ics_read=ICSProvider(calendar('UID:same\r\nDTSTART:20261007T040000Z'),
                site_ref=ref.site_ref,account_ref=ref.account_ref,term_ref=ref.term_ref,
                course_ref=ref.course_ref,cohort_ref=ref.cohort_ref).read_timetable()
            ics+=ics_read.envelopes('calendar','2026-10-07T04:00:00Z')
        for events in (moodle,manual,ics):
            self.assertEqual(len({e['idempotency_key'] for e in events}),len(refs))
            for env in events:
                self.core.store.ingest(env)
                retry=self.core.store.ingest(env)
                self.assertEqual(retry['status'],'duplicate')

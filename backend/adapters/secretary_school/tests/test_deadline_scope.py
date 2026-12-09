import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import Store
from adapters.secretary_school.identity import SchoolObjectRef
from adapters.secretary_school.provider import SchoolObservation
from adapters.secretary_school.deadline_mapping import DeadlineEvidence, DeadlineTarget, build_deadline_candidate
from adapters.secretary_school.service import StudentPackService

NOW='2026-10-07T04:00:00Z'


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='assisthub-u-due-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs');self.addCleanup(self.store.close)
        self.ref=SchoolObjectRef('non-University','student','2026-T1','CS1','course_module','007')

    def source(self, ref, due, role='lms', audience='global', native='m1', source='moodle'):
        data=dict(due_at=due,deadline_role=role,deadline_audience=audience)
        obs=SchoolObservation(ref,'assignment',{'provider':source,'id':native},'r1',data)
        env=contracts.make_envelope(source,native,'assignment',{'school_observation':obs.to_dict()},NOW)
        self.store.ingest(env)
        row=dict(self.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=? ORDER BY version DESC LIMIT 1',
                    (env['idempotency_key'],)).fetchone())
        return DeadlineEvidence.from_source_event(obs,row)

    def target(self, cohort, due='2026-10-10', authority='lms'):
        task=self.store.command('record_task',{'title':'CS1 '+cohort,'due':due,'request_key':'task:'+cohort})['task']
        return DeadlineTarget.from_task(replace(self.ref,cohort_ref=cohort),task,deadline_authority=authority)

    def test_global_lms_plus_B_extension_exact_D10_only_B_changes(self):
        a=self.target('A');b=self.target('B')
        lms=self.source(self.ref,'2026-10-10')
        extension=self.source(replace(self.ref,cohort_ref='B'),'2026-10-12','extension','cohort','email:B','gmail')
        ca=build_deadline_candidate(a,[lms,extension],request_key='host:A')
        cb=build_deadline_candidate(b,[lms,extension],request_key='host:B')
        self.assertEqual(ca.effects,());self.assertIsNone(ca.proposal)
        contracts.validate_interpretation_proposal(cb.proposal)
        self.assertEqual(cb.effects[0],{'type':'reschedule_task','args':{'task_id':b.task_id,'due':'2026-10-12',
                                                                    'expected_version':b.version}})
        self.assertEqual(cb.proposal['expected_versions'],[{'object_kind':'task','object_id':b.task_id,'version':b.version}])
        self.assertEqual(cb.proposal['observation_refs'],[extension.observation_ref])
        result=StudentPackService(None).submit_deadline(cb)
        self.assertEqual(result['reason'],'student_interpretation_unconfigured')
        self.assertEqual(self.store.conn.execute('SELECT due_at FROM tasks WHERE task_id=?',(b.task_id,)).fetchone()[0],'2026-10-10')

    def test_ambiguous_cohort_term_conflicts_no_latest_arrival(self):
        target=self.target('B')
        lms=self.source(self.ref,'2026-10-10')
        for ambiguous in (self.source(self.ref,'2026-10-12','extension','unresolved','ambiguous','gmail'),
                          self.source(replace(self.ref,term_ref=None,cohort_ref='B'),'2026-10-12','extension','cohort','unknown','gmail')):
            c=build_deadline_candidate(target,[lms,ambiguous],request_key='host')
            self.assertTrue(c.unresolved);self.assertIsNone(c.proposal)
        e1=self.source(replace(self.ref,cohort_ref='B'),'2026-10-12','extension','cohort','e1','gmail')
        e2=self.source(replace(self.ref,cohort_ref='B'),'2026-10-13','extension','cohort','e2','gmail')
        c1=build_deadline_candidate(target,[e1,e2],request_key='host')
        c2=build_deadline_candidate(target,[e2,e1],request_key='host')
        self.assertEqual(c1,c2);self.assertTrue(c1.unresolved)

    def test_cross_account_and_old_lms_cannot_override_manual_or_interpreted(self):
        old=self.source(self.ref,'2026-10-08')
        for authority in ('manual','interpreted','unknown'):
            target=self.target(authority,due='2026-10-12',authority=authority)
            c=build_deadline_candidate(target,[old],request_key='host:'+authority)
            self.assertTrue(c.unresolved);self.assertIsNone(c.proposal)
        target=self.target('B')
        other=self.source(replace(self.ref,account_ref='other'),'2026-10-12',native='other')
        self.assertTrue(build_deadline_candidate(target,[other],request_key='host').unresolved)
        c=build_deadline_candidate(target,[old],request_key='host',owner_ref='other',scope='school')
        self.assertIn('task_authority_unavailable',c.unresolved)

    def test_actual_source_payload_hash_binding_and_forgery(self):
        original=self.source(self.ref,'2026-10-10')
        row=dict(self.store.conn.execute('SELECT * FROM source_events LIMIT 1').fetchone())
        changed=replace(original.observation,data=dict(original.observation.data,due_at='2026-10-12'))
        with self.assertRaises(ValueError): DeadlineEvidence.from_source_event(changed,row)
        for patch in ({'content_hash':'sha256:'+'0'*64},{'version':True},{'source':'gmail'},
                      {'payload_json':json.dumps({'school_observation':changed.to_dict()})}):
            with self.assertRaises(ValueError):DeadlineEvidence.from_source_event(original.observation,dict(row,**patch))

    def test_host_only_S2_port_receives_exact_proposal_no_model_binding(self):
        target=self.target('B');ev=self.source(self.ref,'2026-10-12')
        candidate=build_deadline_candidate(target,[ev],request_key='trusted-host')
        class Port:
            def __init__(self):self.calls=[]
            def submit(self,proposal):self.calls.append(proposal);return {'applied':False,'reason':'not_integrated'}
        port=Port();s=StudentPackService(None,interpretation_port=port)
        self.assertEqual(s.submit_deadline(candidate)['reason'],'not_integrated')
        self.assertEqual(port.calls,[candidate.proposal])
        # This injected target is dependency-port evidence, never S2 acceptance.
        self.assertNotIn('owner_ref',port.calls[0]);self.assertNotIn('scope',port.calls[0])

    def test_actual_compatibility_mapper_readback_and_host_key_supply(self):
        from adapters.mapping.moodle import map_moodle_assignment
        ref=self.ref
        due='2026-10-12T04:00:00Z'
        obs=SchoolObservation(ref,'assignment',ref.to_moodle_ref(),'r1',
            {'due_at':due,'deadline_role':'lms','deadline_audience':'global'})
        env=map_moodle_assignment(dict(externalId='007',courseExternalId='CS1',dueAt=due),NOW,school_ref=ref)
        self.store.ingest(env)
        row=dict(self.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=?',('moodle:007',)).fetchone())
        ev=DeadlineEvidence.from_source_event(obs,row)
        target=self.target('B')
        s=StudentPackService(None,request_key_factory=lambda:'host-generated')
        candidate=s.prepare_deadline(target,[ev])
        self.assertEqual(candidate.proposal['request_key'],'host-generated')
        self.assertEqual(candidate.evidence_refs,(ev.observation_ref,))
        restricted=StudentPackService(None,host_owner_ref='student',host_scope='school')
        self.assertIn('task_authority_unavailable',restricted.prepare_deadline(target,[ev]).unresolved)

    def test_partial_generic_observation_is_review_only(self):
        ref=self.ref;target=self.target('B')
        obs=SchoolObservation(ref,'assignment',{'provider':'moodle'},'r1',
            {'due_at':'2026-10-12','deadline_role':'lms','deadline_audience':'global'})
        env=obs.to_envelope('moodle',NOW,coverage_gaps=('rubric_unread',));self.store.ingest(env)
        row=dict(self.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=?',
                                       (env['idempotency_key'],)).fetchone())
        ev=DeadlineEvidence.from_source_event(obs,row)
        candidate=build_deadline_candidate(target,[ev],request_key='host')
        self.assertIn('source_coverage_incomplete',candidate.unresolved);self.assertIsNone(candidate.proposal)

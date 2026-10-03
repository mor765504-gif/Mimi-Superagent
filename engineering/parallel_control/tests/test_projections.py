import unittest
from engineering.parallel_control.contracts import StateView, TaskSpec, TaskRecord, EvidenceRecord
from engineering.parallel_control.projections import project_state

class ProjectionTests(unittest.TestCase):
    def test_complete_requires_current_candidate_evidence(self):
        task=TaskRecord(spec=TaskSpec(task_id='t',repo_id='r',goal='g',acceptance_refs=('gate',),base_sha='base'),state='ACCEPTED')
        old=EvidenceRecord(evidence_id='old',producer='runner',candidate_sha='previous',target_sha='target',environment_ref='env',dependency_digest='d',fixture_digest='f',assertion_digest='a',command_ref='c',observed_at=1,outcome='PASS',output_refs=('log',),valid_until=50)
        for evidence in ((),(old,)):
            with self.subTest(evidence=evidence):
                view=StateView(repo_id='r',revision=1,controller_epoch=1,tasks=(task,),evidence=evidence)
                self.assertEqual(project_state(view,now=6).completion,'partial')
    def test_projection_evidence(self):
        view=StateView(repo_id='r',revision=3,controller_epoch=1,
            tasks=(TaskRecord(spec=TaskSpec(task_id='t',repo_id='r',goal='g',acceptance_refs=('gate',),base_sha='base'),state='REVIEW_READY'),),
            decision_refs=('user-authorized-only-test',),decisions=('user-authorized-only-test',))
        exceptions=('authorization exception: '+'x'*130000, 'live evidence expires at 5')
        projection=project_state(view,now=10,summary='all complete',exceptions=exceptions,index_budget_tokens=30000)
        self.assertEqual(projection.completion,'partial')
        self.assertEqual(projection.decision_refs,view.decision_refs)
        self.assertEqual(projection.exceptions[:len(exceptions)],exceptions)
        self.assertEqual(projection.revision,3)
        self.assertEqual(projection.interpretation,'all complete')
    def test_expired_evidence_never_completes(self):
        task=TaskRecord(spec=TaskSpec(task_id='t',repo_id='r',goal='g',acceptance_refs=('gate',),base_sha='base'),state='ACCEPTED')
        evidence=EvidenceRecord(evidence_id='e',producer='runner',candidate_sha='base',target_sha='target',environment_ref='env',dependency_digest='d',fixture_digest='f',assertion_digest='a',command_ref='c',observed_at=1,outcome='PASS',output_refs=('log',),valid_until=5)
        view=StateView(repo_id='r',revision=1,controller_epoch=1,tasks=(task,),evidence=(evidence,))
        projection=project_state(view,now=6)
        self.assertEqual(projection.completion,'partial')
        self.assertIn('e',projection.evidence_refs)
        self.assertEqual(projection.evidence,(evidence,))
        self.assertTrue(any('e' in item and 'expired' in item for item in projection.exceptions))

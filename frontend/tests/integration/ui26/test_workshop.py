"""Actual U18/U21 routes and durable recovery on the same P5 host, no GitHub."""
from pathlib import Path
import time
import unittest
from workshop_candidate import workshop_gate


class WorkshopRoutes(unittest.TestCase):
    def test_flags_correction_retains_actual_redo_receipt_after_client_recreation(self):
        from engineering.parallel_control.contracts import AppendObservation,RecordEvidence,EvidenceRecord
        from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsClient
        from server.app import Request
        with workshop_gate() as host:
            app=host['app'];w=app.test_boundary['workshop']
            observations=[]
            def route(suffix,body=None,query=None):
                status,result=app.handle(Request('GET' if body is None else 'POST','/api/features/workshop_flags/'+suffix,query or {},{},json=body))
                observations.append(dict(route=suffix,status=status,result=result))
                self.assertEqual(status,200,result);return result
            # Explicit incident input, not acceptance evidence for the candidate.
            w.request('record_evidence',RecordEvidence(evidence=EvidenceRecord(evidence_id='synthetic-incident-input',producer=host['principal'],candidate_sha=w.run.combined_sha,target_sha=w.run.target_sha,environment_ref='synthetic-incident-source',dependency_digest='d',fixture_digest='f',assertion_digest='a',command_ref='incident-input',observed_at=time.time(),outcome='FAIL',output_refs=('explicit-synthetic-incident',))))
            w.request('append_observation',AppendObservation(event_type='PRODUCT_DEFECT',task_id=w.task_id,attempt_id=w.attempt_id,incident_id='incident',payload_ref='synthetic-incident-input'))
            self.assertEqual(route('incidents')['incidents'][0]['incident_id'],'incident')
            first=route('decisions',dict(incident_id='incident',action='ok',expected_version=0,request_key='flag-first'))
            correction=route('corrections',dict(incident_id='incident',supersedes=first['decision']['decision_ref'],expected_version=1,request_key='flag-correction',reason='Correct explicit incident decision'))
            self.assertEqual(len(correction['history']),2)
            redo=route('decisions',dict(incident_id='incident',action='redo',expected_version=2,request_key='flag-redo'))
            ref=redo['decision']['decision_ref'];deadline=time.monotonic()+15
            while True:
                result=route('redo',dict(decision_ref=ref))
                if result['status']=='accepted':break
                self.assertLess(time.monotonic(),deadline,result);time.sleep(.02)
            aid=result['new_attempt_id'];attempt=next(a for a in w.client.snapshot(w.repo_id).attempts if a.attempt_id==aid)
            self.assertNotEqual(aid,w.attempt_id);self.assertIsNotNone(attempt.process_ref)
            corrected=route('corrections',dict(incident_id='incident',supersedes=ref,expected_version=3,request_key='flag-preserve-effect',reason='Preserve original native redo receipt'))
            self.assertEqual(corrected['effects'][ref]['new_attempt_id'],aid)
            restored=WorkshopFlagsClient(w.client,w.principal).call('read_ui_decisions',{'incident_id':'incident'},{'authenticated':True,'principal':w.principal})
            self.assertEqual(restored['effects'][ref]['new_attempt_id'],aid)
            self.assertEqual(len(restored['history']),4)
            collect=dict(task_id=attempt.task_id,attempt_id=aid,expected_version=w.client.snapshot(w.repo_id).revision,request_key='flags-real-collect')
            while True:
                status,current=app.handle(Request('POST','/api/features/workshop_redo/collect',{}, {},json=collect))
                self.assertEqual(status,200,current)
                if current['status']=='collected':break
                self.assertLess(time.monotonic(),deadline,current);time.sleep(.02)
            self.assertIsNotNone(w.authority.exit_receipt(aid));self.assertFalse(w.client.snapshot(w.repo_id).claims)


if __name__=='__main__':unittest.main()

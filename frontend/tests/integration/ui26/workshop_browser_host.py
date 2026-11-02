"""Explicit browser fixture around real P5/Integration/local Git services."""
from dataclasses import replace
import time
from pathlib import Path
from isolated_host import build as base_build,SCOPE,AUTH

TEST_CONFIGURATION=True


def build(core_host,root,state_root):
    from server.shared.workshop_control import WorkshopControl
    from engineering.parallel_control.contracts import AppendObservation,RecordEvidence,EvidenceRecord
    app,cleanup=base_build(core_host,root,state_root,workshop_prepare=True)
    w=app.test_boundary['workshop'];w.preserve=True
    try:
        # Explicit native-transport-boundary pending input. Actual Core approval
        # authority and U11 UI; no ask flag or fabricated chat message is added.
        effect=Path(state_root)/'approval-local-effect'
        def execute(args):
            with effect.open('a') as stream:stream.write('owned local effect\n')
            return dict(receipt_id='owned-local-approval',status='succeeded')
        app.services['approval'].bind_action('local-card-proof',execute)
        app.services['approval'].register_pending(AUTH,approval_id='isolated-card',request_id='isolated-request',
            session_id='session-a',run_id='isolated-native-boundary-run',summary='Explicit approval protocol fixture',
            allowed_choices=['once','deny'],deadline=time.time()+300,action_kind='local-card-proof',action_args={})
        w.collect_candidate(app)
        # Binding exists only for the actual issued CandidateRun. The original
        # U19 accepted predicate remains false until its actual checks succeed.
        delivery=w.delivery_for(dict(run_id=w.run.run_id))
        app.services['workshop_control']=WorkshopControl({(SCOPE[0],w.repo_id):replace(w.binding,delivery=delivery)})
        w.request('record_evidence',RecordEvidence(evidence=EvidenceRecord(evidence_id='browser-incident-input',producer=SCOPE[0],candidate_sha=w.run.combined_sha,target_sha=w.run.target_sha,environment_ref='explicit-synthetic-incident',dependency_digest='d',fixture_digest='f',assertion_digest='a',command_ref='incident-input',observed_at=time.time(),outcome='FAIL',output_refs=('explicit-synthetic-incident',))))
        w.request('append_observation',AppendObservation(event_type='PRODUCT_DEFECT',task_id=w.task_id,attempt_id=w.attempt_id,incident_id='browser-incident',payload_ref='browser-incident-input'))
    except BaseException:
        cleanup();raise
    return app,cleanup

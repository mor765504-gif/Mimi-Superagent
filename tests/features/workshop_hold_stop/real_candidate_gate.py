"""C0-only final isolated candidate gate; NOT RUN by original-owner worker.

From C0's collected lab/backend environment (PYTHONPATH set to those roots):
  python3.11 -B tests/features/workshop_hold_stop/real_candidate_gate.py \
    --factory trusted_i0_candidate:workshop_gate --out /tmp/u17-candidate-result.json

The trusted factory is a no-argument context manager yielding a dict containing:
app, service (the actual UI26ControlService), principal, repo_id, task_id,
attempt_id, request_key, scratch_root (a fresh directory inside /tmp), and
delivery_for(accepted_view) -> actual DeliveryService. The root must prepare a
real exited/collected task and immutable CandidatePlan/gates before yielding.
delivery_for uses U20 bind_accepted_candidate with the SAME U19 Integration,
actual issued run/evidence and an isolated local repo CAS action. No fixture
CandidateRun, patched Git methods, external target/sender or production state.

This script does not create host authority, SSH, configure credentials or execute
Git CLI commands itself. The real Integration/finalizer invoke local Git when C0
runs this gate in its explicitly isolated final-candidate environment. C0 owns
that execution; --help and syntax checking are not candidate evidence.
"""
import argparse
from dataclasses import replace
import importlib
import json
from pathlib import Path
import sys
import time
import traceback


def stop_check():
    if (Path.home() / '.control-plane/failover/STOP_REQUESTED').exists():
        raise RuntimeError('STOP_REQUESTED; preserve isolated state and receipts')


def execute(factory_ref, observations):
    from server.app import Request
    from server.shared.workshop_control import WorkshopControl
    from engineering.parallel_control.ui26_workshop_redo import WorkshopRedo
    from engineering.parallel_control.ui26_workshop_accept import WorkshopAcceptance
    from engineering.parallel_control.ui26_workshop_deliver import DeliveryService
    from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsClient
    from engineering.parallel_control.integration import Integration

    module, separator, symbol = factory_ref.partition(':')
    assert separator and module and symbol, 'factory must be trusted_module:symbol'
    factory = getattr(importlib.import_module(module), symbol)
    stop_check()
    with factory() as host:
        app, service = host['app'], host['service']
        scratch = Path(host['scratch_root']).resolve()
        assert scratch.is_relative_to(Path('/tmp').resolve()) and scratch != Path('/tmp').resolve()
        assert app.fixture is False
        control = app.services['workshop_control']
        assert isinstance(control, WorkshopControl)
        binding = control.bindings[(host['principal'], host['repo_id'])]
        assert isinstance(binding.redo, WorkshopRedo)
        assert isinstance(binding.acceptance, WorkshopAcceptance)
        assert isinstance(binding.flags, WorkshopFlagsClient)
        assert binding.flags.principal == host['principal']
        assert binding.redo.client is binding.acceptance.client is binding.flags.client is binding.client
        assert binding.redo.supervisor is binding.supervisor
        assert binding.redo.repo_id == binding.acceptance.repo_id == host['repo_id']
        assert binding.client.socket_path == service.socket_path
        assert binding.acceptance.evidence_client.socket_path == service.socket_path
        assert service.authority is service.store.authority
        assert service.store.root.resolve().is_relative_to(scratch)
        assert binding.supervisor.root.resolve().is_relative_to(scratch)
        integration = binding.acceptance.integration
        assert type(integration) is Integration
        assert integration.repo.is_relative_to(scratch) and (integration.repo / '.git').exists()
        assert not {'_head', '_git', '_tree_matches', 'prepare_candidate', 'verify_candidate'} & integration.__dict__.keys()

        def route(feature, suffix, body=None, query=None):
            status, result = app.handle(Request('GET' if body is None else 'POST',
                '/api/features/' + feature + '/' + suffix, query or {}, {}, json=body))
            observations.append(dict(feature=feature, route=suffix, status=status, result=result))
            assert status == 200, (status, result)
            return result

        tasks = route('workshop_redo', 'tasks')
        assert tasks['repo_id'] == host['repo_id']
        context = route('workshop_accept', 'current', query={
            'task_id': [host['task_id']], 'attempt_id': [host['attempt_id']]})
        body = {key: context[key] for key in ('task_id', 'attempt_id', 'expected_revision',
                                             'base_sha', 'candidate_sha', 'acceptance_refs')}
        body['request_key'] = host['request_key']
        stop_check()
        accepted = route('workshop_accept', 'dispatch', body)
        assert accepted['accepted'] is True and accepted['state'] == 'ACCEPTED', accepted
        assert accepted['evidence'] and all(e['outcome'] == 'PASS' for e in accepted['evidence'])
        run = integration._runs[accepted['run_id']]
        assert run.combined_sha == accepted['combined_sha'] and integration._tree_matches(run)
        delivery = host['delivery_for'](accepted)
        assert isinstance(delivery, DeliveryService)
        delivered_binding = delivery.bindings[host['task_id']]
        assert delivered_binding.integration is integration and delivered_binding.run is run
        assert delivered_binding.port.adapter.authority is service.authority
        assert delivered_binding.port.adapter.client.socket_path == service.socket_path
        for action in delivered_binding.port.actions.values():
            assert action.cwd.resolve().is_relative_to(scratch)
        bindings = dict(control.bindings)
        bindings[(host['principal'], host['repo_id'])] = replace(binding, delivery=delivery)
        app.services['workshop_control'] = WorkshopControl(bindings)
        view = route('workshop_deliver', 'binding', query={'task_id': [host['task_id']]})
        assert view['state'] == 'READY' and view['delivered'] is False
        intent = dict(task_id=host['task_id'], session_id=delivered_binding.session_id,
            run_id=view['run_id'], op_id=view['op_id'], request_key=view['request_key'],
            target_ref=view['target_ref'], action_ref=view['action_ref'],
            expected_target_version=view['expected_version'])
        stop_check()
        final = route('workshop_deliver', 'execute', intent)
        assert final['state'] == 'SUCCEEDED' and final['delivered'] is True, final
        assert final['observed_version'] == run.combined_sha and final['result_refs']
        reread = route('workshop_deliver', 'reconcile', intent)
        assert reread['op_id'] == final['op_id'] and reread['state'] == 'SUCCEEDED', reread
        assert reread['observed_version'] == run.combined_sha and reread['result_refs']
        route('workshop_deliver', 'runs', query={'task_id': [host['task_id']]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--factory', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    observations = []
    result = dict(status='FAIL', evidence_level='isolated_real_candidate', factory=args.factory,
                  observed_at=time.time(), observations=observations)
    # Refuse to overwrite earlier failures/receipts.
    with args.out.open('x') as output:
        try:
            execute(args.factory, observations)
            result['status'] = 'PASS'
        except Exception:
            result['error'] = traceback.format_exc()
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps(dict(status=result['status'], evidence=str(args.out))))
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())

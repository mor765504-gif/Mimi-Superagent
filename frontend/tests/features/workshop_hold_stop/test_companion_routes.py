"""Actual owner routes -> unmodified U17 boundary -> actual companion ports.

Local SQLite/socket/Supervisor evidence. No Git/external services. U19 candidate
completion and U20 successful delivery need C0's final real candidate gate.
"""
from pathlib import Path
import importlib.util
import json
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).parent))
from test_control import WorkshopTests, IDENTITY
import engineering.parallel_control as control_package
for lane in ('U18', 'U19', 'U20', 'U21', 'I0'):
    control_package.__path__.append(str(ROOT.parent / lane / '.local/backend/engineering/parallel_control'))

from engineering.parallel_control.ui26_workshop_redo import WorkshopRedo
from engineering.parallel_control.ui26_workshop_accept import WorkshopAcceptance
from engineering.parallel_control.ui26_workshop_deliver import DeliveryService
from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsClient, U18RedoPort
from engineering.parallel_control.ui26_host import UI26ControlService
from engineering.parallel_control.integration import Integration
from engineering.parallel_control.contracts import AppendObservation, RecordEvidence, EvidenceRecord
from server.shared.workshop_control import HostBinding, WorkshopControl, WorkshopError
from server.app import Request
from server.shared.transport import ApiError


def load_route(lane, feature):
    path = ROOT.parent / lane / f'server/features/{feature}/feature.py'
    spec = importlib.util.spec_from_file_location('u17_a2_' + feature, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CompanionRoutes(unittest.TestCase):
    """Reuse U17's isolation/cleanup, never its state machine as a test double."""
    cleanup_process = WorkshopTests.cleanup_process
    finish_temp = WorkshopTests.finish_temp
    until = WorkshopTests.until
    request = WorkshopTests.request
    target = WorkshopTests.target
    route = WorkshopTests.route
    launch = WorkshopTests.launch

    def setUp(self):
        WorkshopTests.setUp(self)
        self.observations = []
        # U21's native principal must match its issued P5 channel principal.
        self.identity = dict(IDENTITY, principal='c0')
        self.app.auth_provider = lambda request: self.identity
        # One P5 store/authority and I0's existing threaded native composition.
        self.service.close()
        self.service = UI26ControlService(self.store, self.store.root / 'control.sock', self.authority).start()
        self.client = type(self.client)(self.service.socket_path, self.authority.bind_channel('c0'))
        self.redo = WorkshopRedo(client=self.client, supervisor=self.supervisor, repo_id='r',
            journal_root=self.root / 'redo', cancel_grant='cancel-test',
            confirm_exit=self.authority.confirm_exit,
            authorize=lambda identity, op, task: identity.get('principal') == 'c0')
        self.service.flags.redo = U18RedoPort(self.store, self.redo, runner_for=lambda task, ctx: 'worker')
        self.integration = Integration(self.root / 'repo', repo_id='r', controller_epoch=1)
        self.addCleanup(self.integration._temp.cleanup)
        # No real candidate configured: context/dispatch must reject truthfully.
        self.acceptance = WorkshopAcceptance(client=self.client, evidence_client=self.client,
            integration=self.integration, repo_id='r', journal_root=self.root / 'accept',
            plan_for=lambda task, attempt: None,
            authorize=lambda identity, op, task: identity.get('principal') == 'c0')
        self.delivery = DeliveryService(())  # no accepted candidate; no fake success
        self.flags = WorkshopFlagsClient(self.client, 'c0')
        self.control = WorkshopControl({('c0', 'r'): HostBinding(self.client, self.supervisor,
            'cancel-test', self.authority.confirm_exit, redo=self.redo,
            acceptance=self.acceptance, delivery=self.delivery, flags=self.flags)})
        self.app.services['workshop_control'] = self.control
        for lane, feature in (('U18', 'workshop_redo'), ('U19', 'workshop_accept'),
                              ('U20', 'workshop_deliver'), ('U21', 'workshop_flags')):
            self.app.services[feature + '_repo_id'] = 'r'
            load_route(lane, feature).register(self.app)

    def tearDown(self):
        directory = os.environ.get('UI26_U17_ROUTE_EVIDENCE_DIR')
        if directory:
            view = self.client.snapshot('r')
            record = dict(test=self.id(), evidence_level='isolated_real_P5_IPC_processes_actual_owner_routes',
                candidate_evidence='U19/U20 positive final candidate NOT_RUN; no Git executed',
                incident_input='explicit synthetic FAIL source', observations=self.observations,
                final_revision=view.revision,
                tasks=[dict(task_id=t.spec.task_id, state=t.state, attempt_id=t.current_attempt_id) for t in view.tasks],
                attempts=[dict(attempt_id=a.attempt_id, task_id=a.task_id, state=a.state, generation=a.generation,
                    exit_registered=self.authority.exit_receipt(a.attempt_id) is not None) for a in view.attempts],
                claims=[c.owner_ref for c in view.claims])
            path = Path(directory) / (self._testMethodName + '.json')
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('x') as output:
                json.dump(record, output, indent=2)
                output.write('\n')

    def companion_route(self, feature, suffix, body=None, query=None):
        try:
            status, result = self.app.handle(Request('GET' if body is None else 'POST',
                '/api/features/' + feature + '/' + suffix, query or {}, {}, json=body))
        except ApiError as error:
            self.observations.append(dict(feature=feature, route=suffix, http_status=error.status, code=error.code))
            raise
        # Record identities/receipts without channel tokens or process secrets.
        keys = ('status', 'state', 'accepted', 'reason', 'task_id', 'attempt_id', 'old_attempt_id',
                'revision', 'task_state', 'new_attempt_id', 'decision_ref', 'version', 'run_id', 'error')
        summary = {key: result[key] for key in keys if key in result}
        for key in ('tasks', 'attempts', 'events', 'incidents', 'history'):
            if key in result:
                summary[key + '_count'] = len(result[key])
        if result.get('decision'):
            summary['decision'] = result['decision']
        if 'effects' in result:
            summary['effects'] = {key: {k: v for k, v in value.items()
                if k in ('status', 'decision_ref', 'new_attempt_id', 'related_op_ref')}
                for key, value in result['effects'].items() if value is not None}
        self.observations.append(dict(feature=feature, route=suffix, http_status=status, result=summary))
        return status, result

    def test_mounted_tasks_real_companion_and_exact_missing_ports(self):
        status, result = self.companion_route('workshop_redo', 'tasks')
        self.assertEqual(status, 200)
        self.assertEqual(result['repo_id'], 'r')
        self.assertEqual(result['tasks'][0]['spec']['task_id'], 'task')
        self.assertEqual(result['revision'], self.client.snapshot('r').revision)
        bare = WorkshopControl({('c0', 'r'): HostBinding(self.client)})
        operations = {
            'REDO_COMPANION_UNAVAILABLE': ('workshop_redo.tasks', 'workshop_redo.redo', 'workshop_redo.collect'),
            'ACCEPTANCE_COMPANION_UNAVAILABLE': ('workshop_accept.current', 'workshop_accept.dispatch'),
            'DELIVERY_UNAVAILABLE': tuple(self.delivery.OPERATIONS),
            'FLAGS_COMPANION_UNAVAILABLE': ('read_ui_incidents', 'read_ui_decisions',
                'record_ui_decision', 'correct_ui_decision', 'resume_ui_redo')}
        for code, names in operations.items():
            for operation in names:
                with self.subTest(operation=operation), self.assertRaises(WorkshopError) as error:
                    bare.call(operation, {'repo_id': 'r'}, self.identity)
                self.assertEqual((error.exception.status, error.exception.code), (503, code))
        for operation in ('workshop_redo.invented', 'workshop_accept.invented',
                          'delivery.github_merge', 'delivery.invented', 'invented_ui_decision'):
            with self.assertRaises(WorkshopError) as error:
                self.control.call(operation, {'repo_id': 'r'}, self.identity)
            self.assertEqual((error.exception.status, error.exception.code), (400, 'UNKNOWN_CONTROL_OPERATION'))

    def test_actual_redo_collect_routes_hold_and_exit_semantics(self):
        self.launch()
        initial = self.companion_route('workshop_redo', 'tasks')[1]
        old = self.client.snapshot('r').tasks[0].current_attempt_id
        payload = dict(task_id='task', attempt_id=old, expected_version=initial['revision'], request_key='redo-route')
        status, result = self.companion_route('workshop_redo', 'redo', payload)
        self.assertEqual((status, result['status']), (200, 'pending'))
        self.assertEqual(len(self.client.snapshot('r').attempts), 1)
        self.assertTrue(self.client.snapshot('r').claims)
        def started():
            nonlocal result
            result = self.companion_route('workshop_redo', 'redo', payload)[1]
            return result['status'] == 'started'
        self.until(started)
        self.assertNotEqual(result['attempt_id'], old)
        new = next(a for a in self.client.snapshot('r').attempts if a.attempt_id == result['attempt_id'])
        self.process = new.process_ref
        self.assertEqual(self.companion_route('workshop_redo', 'redo', payload)[1], result)
        self.route('hold', self.target(reason='hold via composed native handler'))
        self.assertTrue(self.supervisor.process_alive(self.process.pid))
        collect = dict(task_id='task', attempt_id=new.attempt_id,
            expected_version=self.client.snapshot('r').revision, request_key='collect-route')
        self.assertEqual(self.companion_route('workshop_redo', 'collect', collect)[1]['status'], 'pending')
        self.route('stop', self.target())
        def collected():
            nonlocal result
            result = self.companion_route('workshop_redo', 'collect', collect)[1]
            return result['status'] == 'collected'
        self.until(collected)
        self.assertEqual(result['task_state'], 'BLOCKED')
        self.assertFalse(self.client.snapshot('r').claims)
        self.assertIsNotNone(self.authority.exit_receipt(new.attempt_id))
        self.assertTrue(self.client.holds('r')[0]['active'])
        self.route('resume', self.target())
        self.assertEqual(self.client.snapshot('r').tasks[0].state, 'READY')

    def test_actual_acceptance_routes_preserve_unready_candidate_rejection(self):
        with self.assertRaises(ApiError) as error:
            self.companion_route('workshop_accept', 'current', query={'task_id': ['task']})
        self.assertEqual((error.exception.status, error.exception.code), (409, 'ATTEMPT_REQUIRED'))
        self.launch()
        with self.assertRaises(ApiError) as error:
            self.companion_route('workshop_accept', 'current', query={'task_id': ['task']})
        self.assertEqual((error.exception.status, error.exception.code), (503, 'CANDIDATE_UNBOUND'))
        target = self.target()
        payload = {k: target[k] for k in ('task_id', 'attempt_id', 'request_key', 'expected_revision')}
        payload.update(base_sha='fixed-test-input', candidate_sha='unconfigured', acceptance_refs=['gate'])
        with self.assertRaises(ApiError) as error:
            self.companion_route('workshop_accept', 'dispatch', payload)
        self.assertEqual((error.exception.status, error.exception.code), (409, 'TASK_NOT_READY'))
        self.assertEqual(self.client.snapshot('r').tasks[0].state, 'RUNNING')

    def test_actual_delivery_routes_without_issued_candidate_never_succeed(self):
        for suffix in ('binding', 'artifacts', 'runs', 'github'):
            status, result = self.companion_route('workshop_deliver', suffix, query={'task_id': ['task']})
            self.assertEqual((status, result['error']['code']), (404, 'delivery_binding_not_found'))
        status, result = self.companion_route('workshop_deliver', 'artifact', query={'output_ref': ['unissued']})
        self.assertEqual((status, result['error']['code']), (404, 'authorized_artifact_not_found'))
        for suffix in ('execute', 'reconcile', 'preview', 'github/refresh'):
            status, result = self.companion_route('workshop_deliver', suffix, {'task_id': 'task'})
            self.assertEqual((status, result['error']['code']), (404, 'delivery_binding_not_found'))
        self.assertFalse(self.client.snapshot('r').operations)

    def test_actual_flag_routes_roundtrip_correction_and_resume_error(self):
        # Explicit synthetic FAIL input; actual P5 evidence and incident persistence.
        self.assertEqual(self.request('record_evidence', RecordEvidence(evidence=EvidenceRecord(
            evidence_id='route-failure-input', producer='c0', candidate_sha='test', target_sha='test-target',
            environment_ref='synthetic-route-source', dependency_digest='d', fixture_digest='f',
            assertion_digest='a', command_ref='focused', observed_at=1, outcome='FAIL',
            output_refs=('synthetic-failure-input',)))).status, 'ok')
        self.assertEqual(self.request('append_observation', AppendObservation(event_type='PRODUCT_DEFECT',
            task_id='task', incident_id='route-incident', payload_ref='route-failure-input')).status, 'ok')
        incidents = self.companion_route('workshop_flags', 'incidents')[1]['incidents']
        self.assertEqual(incidents[0]['incident_id'], 'route-incident')
        body = dict(incident_id='route-incident', action='ok', expected_version=0, request_key='flag-route')
        first = self.companion_route('workshop_flags', 'decisions', body)[1]
        self.assertEqual(first['decision']['author_ref'], 'c0')
        self.assertEqual(self.companion_route('workshop_flags', 'decisions', body)[1]['decision'], first['decision'])
        current = self.companion_route('workshop_flags', 'decisions', query={'incident_id': ['route-incident']})[1]
        self.assertEqual(current['current'], first['decision'])
        corrected = self.companion_route('workshop_flags', 'corrections', dict(incident_id='route-incident',
            supersedes=first['decision']['decision_ref'], expected_version=1, request_key='correction-route',
            reason='correct synthetic route input'))[1]
        self.assertEqual(len(corrected['history']), 2)
        with self.assertRaises(ApiError) as error:
            self.companion_route('workshop_flags', 'redo', {'decision_ref': 'unissued'})
        self.assertEqual((error.exception.status, error.exception.code), (404, 'NOT_FOUND'))
        self.assertEqual(self.client.snapshot('r').tasks[0].state, 'READY')
        redo = self.companion_route('workshop_flags', 'decisions', dict(incident_id='route-incident',
            action='redo', expected_version=2, request_key='flag-real-redo'))[1]
        ref = redo['decision']['decision_ref']
        resumed = None
        def dispatched():
            nonlocal resumed
            resumed = self.companion_route('workshop_flags', 'redo', {'decision_ref': ref})[1]
            return resumed['status'] == 'accepted'
        self.until(dispatched)
        view = self.client.snapshot('r')
        attempt = next(a for a in view.attempts if a.attempt_id == resumed['new_attempt_id'])
        self.process = attempt.process_ref
        self.assertIsNotNone(self.process)
        self.assertNotEqual(attempt.task_id, 'task')
        self.assertTrue(self.supervisor.process_alive(self.process.pid))
        self.assertEqual(next(t for t in view.tasks if t.spec.task_id == 'task').state, 'READY')
        corrected = self.companion_route('workshop_flags', 'corrections', dict(incident_id='route-incident',
            supersedes=ref, expected_version=3, request_key='preserve-real-redo', reason='keep execution receipt'))[1]
        self.assertEqual(corrected['effects'][ref]['new_attempt_id'], attempt.attempt_id)
        self.assertTrue(self.supervisor.process_alive(self.process.pid))

    def test_all_companions_share_host_identity_repo_fence(self):
        operations = ('workshop_redo.tasks', 'workshop_accept.current', 'delivery.describe', 'read_ui_incidents')
        for operation in operations:
            for payload, identity, code in (({'repo_id': 'r'}, {}, 'AUTH_REQUIRED'),
                    ({'repo_id': 'r'}, dict(self.identity, principal='foreign'), 'WORKSHOP_FORBIDDEN'),
                    ({'repo_id': 'foreign'}, self.identity, 'WORKSHOP_FORBIDDEN'),
                    ({'repo_id': 'r', 'pid': 123}, self.identity, 'HOST_FIELDS_FORBIDDEN')):
                with self.subTest(operation=operation, code=code), self.assertRaises(WorkshopError) as error:
                    self.control.call(operation, payload, identity)
                self.assertEqual(error.exception.code, code)


if __name__ == '__main__':
    unittest.main(verbosity=2)

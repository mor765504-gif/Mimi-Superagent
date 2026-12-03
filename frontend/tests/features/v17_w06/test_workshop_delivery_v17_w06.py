"""VNext17 W06 · Python Workshop Delivery SHA-256 Parity, Missing-File Failure & Session Isolation Tests."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from deploy.mimi_cli.mimi_workshop import NativeWorkshop
from deploy.mimi_cli.mimi_workshop_acceptance import NativeAcceptance
from deploy.mimi_cli.mimi_workshop_delivery import NativeDelivery
from engineering.parallel_control.ui26_workshop_deliver import DeliveryError, DeliveryMaterials
from server.app import App, Request
from server.features.workshop_deliver.feature import register as register_delivery_routes
from server.shared.transport import ApiError
from server.shared.workshop_control import WorkshopError


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS='0')
    proc = subprocess.run(
        ['git', '-C', str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
        env=env,
    )
    return proc.stdout.strip()


class _FakeProfileService:
    def __init__(self, expected_op_id: str, native_sid: str):
        self.expected_op_id = expected_op_id
        self.native_sid = native_sid

    def validate_operation(self, port, operation_id):
        if operation_id != self.expected_op_id:
            raise WorkshopError(403, 'DELIVERY_FORBIDDEN', 'Invalid operation binding')
        return {'effective_native_sid': self.native_sid}


class WorkshopDeliveryV17W06Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='v17-w06-py-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

        # 1. Initialize real Git workspace with base commit and candidate commit containing generated artifact
        self.repo = self.root / 'workspace'
        self.repo.mkdir()
        _git(self.repo, 'init', '-q')
        (self.repo / 'README.md').write_text('# Base\n', encoding='utf-8')
        _git(self.repo, 'add', 'README.md')
        _git(self.repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base')
        self.base_sha = _git(self.repo, 'rev-parse', 'HEAD')

        self.artifact_dir = self.repo / 'dist'
        self.artifact_dir.mkdir()
        self.artifact_path = self.artifact_dir / 'summary.json'
        self.artifact_bytes = json.dumps({'wave': 'VNext17-W06', 'items': [1, 2, 3], 'ok': True}, indent=2).encode('utf-8')
        self.artifact_sha256 = hashlib.sha256(self.artifact_bytes).hexdigest()
        self.artifact_path.write_bytes(self.artifact_bytes)
        _git(self.repo, 'add', 'dist/summary.json')
        _git(self.repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'candidate')
        self.candidate_sha = _git(self.repo, 'rev-parse', 'HEAD')

        # 2. Build controlled NativeWorkshop + real NativeAcceptance + real NativeDelivery
        self.scope = ('owner', 'default')
        self.session_id = 'sess-w06-alpha'
        self.task_id = 'task-w06-1'
        self.attempt_id = 'att-w06-1'
        self.result_id = 'res-w06-1'
        self.output_ref = 'mimi-w06:result:summary'
        self.op_id = 'op-turn-1'

        self.task_record = {
            'task_id': self.task_id,
            'current_attempt': self.attempt_id,
            'revision': 1,
            'stop_requested': False,
            'resume_requested': False,
            'principal_ref': 'owner',
            'scope_ref': 'default',
            'ui26_turn_ref': {'scope': list(self.scope), 'operation_id': self.op_id},
        }
        self.attempt_record = {
            'attempt_id': self.attempt_id,
            'task_id': self.task_id,
            'quiet': True,
        }
        self.result_record = {
            'result_id': self.result_id,
            'task_id': self.task_id,
            'attempt_id': self.attempt_id,
            'receipt_id': 'rcpt-1',
            'result_ref': self.output_ref,
            'verification': 'verified',
        }

        self.workshop = NativeWorkshop.__new__(NativeWorkshop)
        self.workshop.workspace = self.repo
        self.workshop.scope = self.scope
        self.workshop.repo_id = 'local'
        self.workshop.journal_path = self.root / 'workshop.sqlite3'
        self.workshop.profiles = SimpleNamespace(
            services={self.scope: _FakeProfileService(self.op_id, self.session_id)},
            ports={self.scope: object()},
            scope=lambda identity: (identity.get('principal'), identity.get('profile'))
            if isinstance(identity, dict) and identity.get('authenticated') is True
            else None,
        )

        def _read(identity):
            if not isinstance(identity, dict) or identity.get('authenticated') is not True or identity.get('principal') != 'owner':
                raise WorkshopError(403, 'DELIVERY_FORBIDDEN', 'Unauthorized principal')
            return (
                1,
                {self.task_id: dict(self.task_record)},
                {self.attempt_id: dict(self.attempt_record)},
                [],
                [dict(self.result_record)],
            )

        self.workshop._read = _read
        self.workshop._result = lambda task, attempt, results, events: dict(self.result_record)

        self.state_dir = self.root / 'accept-state'
        self.state_dir.mkdir()
        self.acceptance = NativeAcceptance(
            self.workshop,
            inputs=['dist/summary.json'],
            checks={
                'json-valid': [
                    sys.executable,
                    '-c',
                    'import json, pathlib; d = json.loads(pathlib.Path("dist/summary.json").read_text()); assert d["ok"] is True',
                ]
            },
            state_dir=self.state_dir,
            base_ref=self.base_sha,
        )
        self.workshop.acceptance = self.acceptance

        self.auth = {
            'authenticated': True,
            'principal': 'owner',
            'profile': 'default',
            'allowed_sessions': [self.session_id],
        }
        current = self.acceptance.call('workshop_accept.current', {'task_id': self.task_id}, self.auth)
        accepted = self.acceptance.call(
            'workshop_accept.dispatch',
            {
                'task_id': self.task_id,
                'attempt_id': self.attempt_id,
                'request_key': 'accept-w06-1',
                'expected_revision': current['expected_revision'],
                'base_sha': current['base_sha'],
                'candidate_sha': current['candidate_sha'],
                'acceptance_refs': current['acceptance_refs'],
            },
            self.auth,
        )
        self.assertTrue(accepted['accepted'])

        self.delivery = NativeDelivery(self.workshop)
        self.workshop.delivery = self.delivery

        self.app = App(services={'workshop_control': self.workshop, 'workshop_deliver_repo_id': 'local'})
        self.app.set_auth_provider(lambda _req: self.auth)
        register_delivery_routes(self.app)

    def api(self, method: str, path: str, body=None, query=None):
        return self.app.handle(Request(method, path, query or {}, {}, json=body))

    def test_workspace_artifact_preview_sha256_parity_and_resolve(self):
        code, listing = self.api('GET', '/api/features/workshop_deliver/artifacts', query={'task_id': [self.task_id]})
        self.assertEqual(code, 200)
        self.assertEqual(len(listing['items']), 1)
        item = listing['items'][0]
        self.assertEqual(item['name'], 'summary.json')
        self.assertEqual(item['output_ref'], self.output_ref)
        self.assertEqual(item['sha256'], self.artifact_sha256)
        self.assertEqual(item['bytes'], len(self.artifact_bytes))
        mat_ref = item['material_ref']
        self.assertEqual(mat_ref['sha256'], self.artifact_sha256)

        code, resolved = self.api('GET', '/api/features/workshop_deliver/artifact', query={'output_ref': [self.output_ref]})
        self.assertEqual(code, 200)
        self.assertEqual(resolved['task_id'], self.task_id)
        self.assertEqual(resolved['session_id'], self.session_id)
        self.assertEqual(resolved['item']['material_ref'], mat_ref)

        code, preview = self.api(
            'POST',
            '/api/features/workshop_deliver/preview',
            {'task_id': self.task_id, 'material_ref': mat_ref},
        )
        self.assertEqual(code, 200)
        self.assertEqual(preview['sha256'], self.artifact_sha256)
        self.assertEqual(preview['bytes'], len(self.artifact_bytes))
        decoded = base64.b64decode(preview['content_base64'])
        self.assertEqual(hashlib.sha256(decoded).hexdigest(), self.artifact_sha256)
        self.assertEqual(decoded, self.artifact_bytes)

    def test_missing_workspace_file_fails_explicitly_with_404_artifact_file_missing(self):
        _, listing = self.api('GET', '/api/features/workshop_deliver/artifacts', query={'task_id': [self.task_id]})
        mat_ref = listing['items'][0]['material_ref']

        self.artifact_path.unlink()

        code, err_art = self.api('GET', '/api/features/workshop_deliver/artifacts', query={'task_id': [self.task_id]})
        self.assertEqual(code, 404)
        self.assertEqual(err_art['error']['code'], 'ARTIFACT_FILE_MISSING')

        code, err_prev = self.api(
            'POST',
            '/api/features/workshop_deliver/preview',
            {'task_id': self.task_id, 'material_ref': mat_ref},
        )
        self.assertEqual(code, 404)
        self.assertEqual(err_prev['error']['code'], 'ARTIFACT_FILE_MISSING')

    def test_cross_session_access_rejected_by_allowed_sessions_and_session_binding(self):
        # 1. Principal whose allowed_sessions only covers sess-other cannot list, resolve, or preview sess-w06-alpha
        self.auth = {
            'authenticated': True,
            'principal': 'owner',
            'profile': 'default',
            'allowed_sessions': ['sess-other'],
        }
        code, body = self.api('GET', '/api/features/workshop_deliver/artifacts', query={'task_id': [self.task_id]})
        self.assertEqual(code, 403)
        self.assertEqual(body['error']['code'], 'DELIVERY_FORBIDDEN')

        code, body = self.api('GET', '/api/features/workshop_deliver/artifact', query={'output_ref': [self.output_ref]})
        self.assertEqual(code, 403)
        self.assertEqual(body['error']['code'], 'DELIVERY_FORBIDDEN')

        # 2. Mismatched explicit session_id parameter is also rejected
        self.auth = {
            'authenticated': True,
            'principal': 'owner',
            'profile': 'default',
            'allowed_sessions': [self.session_id, 'sess-other'],
        }
        with self.assertRaises(WorkshopError) as ctx:
            self.delivery.call('delivery.artifacts', {'task_id': self.task_id, 'session_id': 'sess-other'}, self.auth)
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, 'DELIVERY_FORBIDDEN')

    def test_delivery_materials_sha256_mismatch_and_missing_original_translate_explicitly(self):
        state = {'mode': 'ok'}
        mat_ref = {
            'source_ref': {'provider': 'u09', 'id': 'm1'},
            'revision': 1,
            'sha256': self.artifact_sha256,
            'bytes': len(self.artifact_bytes),
            'mime': 'application/json',
            'original_name': 'summary.json',
            'blob_ref': 'blob:summary',
            'kind': 'original',
        }

        class ControlledU09:
            def call(s, operation, query, identity):
                if operation == 'lookup':
                    if state['mode'] == 'lookup_missing':
                        return {'status': 'missing', 'material_ref': None}
                    return {'status': 'bound', 'material_ref': mat_ref}
                if state['mode'] == 'file_deleted':
                    raise DeliveryError(404, 'upload_not_found')
                if state['mode'] == 'tampered':
                    bad = bytearray(self.artifact_bytes)
                    bad[0] ^= 0xFF
                    return {
                        'material_ref': mat_ref,
                        'content_base64': base64.b64encode(bytes(bad)).decode('ascii'),
                        'bytes': len(bad),
                    }
                return {
                    'material_ref': mat_ref,
                    'content_base64': base64.b64encode(self.artifact_bytes).decode('ascii'),
                    'bytes': len(self.artifact_bytes),
                }

        dm = DeliveryMaterials(ControlledU09(), lambda run_id, identity: [{'request_key': 'rk-1', 'output_ref': self.output_ref}])
        delivery_with_mat = NativeDelivery(self.workshop, materials=dm)
        self.workshop.delivery = delivery_with_mat

        # Valid readback -> 200 with verified sha256
        code, ok_prev = self.api('POST', '/api/features/workshop_deliver/preview', {'task_id': self.task_id, 'material_ref': mat_ref})
        self.assertEqual(code, 200)
        self.assertEqual(ok_prev['sha256'], self.artifact_sha256)

        # Tampered content bytes (same byte length, wrong SHA-256) -> 409 ARTIFACT_SHA256_MISMATCH
        state['mode'] = 'tampered'
        code, bad_prev = self.api('POST', '/api/features/workshop_deliver/preview', {'task_id': self.task_id, 'material_ref': mat_ref})
        self.assertEqual(code, 409)
        self.assertEqual(bad_prev['error']['code'], 'ARTIFACT_SHA256_MISMATCH')

        # Deleted / missing original file -> 404 ARTIFACT_FILE_MISSING
        state['mode'] = 'file_deleted'
        code, miss_prev = self.api('POST', '/api/features/workshop_deliver/preview', {'task_id': self.task_id, 'material_ref': mat_ref})
        self.assertEqual(code, 404)
        self.assertEqual(miss_prev['error']['code'], 'ARTIFACT_FILE_MISSING')

        state['mode'] = 'lookup_missing'
        code, miss_list = self.api('GET', '/api/features/workshop_deliver/artifacts', query={'task_id': [self.task_id]})
        self.assertEqual(code, 404)
        self.assertEqual(miss_list['error']['code'], 'ARTIFACT_FILE_MISSING')


if __name__ == '__main__':
    unittest.main()

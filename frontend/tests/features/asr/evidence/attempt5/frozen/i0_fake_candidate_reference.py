"""Synthetic ASR host bindings for the collected native/model candidate.

Actual SessionDB, Core signatures/authority, U09 originals, native MM and private
broker run unchanged. Only provider I/O is fake. No installed key/account state.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import time

SCOPE = ('integration-owner', 'integration-profile')
SELECTOR = 'isolated-owner-selector'


class ASRCandidate:
    def __init__(self, state):
        from hermes_state import SessionDB
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        from deploy.mimi_cli.ui26_asr_authority import NativeASRScopeVerifier
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        from adapters.multimodal import production as p
        from adapters.multimodal.tests.test_processing_authority import Provider
        self.state = Path(state)
        self.owner = json.dumps(list(SCOPE), separators=(',', ':'))
        self.db = SessionDB(self.state/'native-sessions.db')
        self.ownership = NativeSessionOwnership({SCOPE: self.db})
        self.clock = time.time
        self.configured = {}
        # Explicit host registrations for these two synthetic sessions only.
        # A newly created session does not automatically acquire a signer.
        for sid in ('session-a', 'session-b'):
            self.db.create_session(sid, source='api_server', profile_name=SCOPE[1])
            self.ownership.grant_session(self.facts(), sid)
            self.configured[self.owner, sid, SCOPE[1]] = (
                TurnSigner(b't'*32, owner=self.owner, chat=sid, profile=SCOPE[1], clock=self.clock),
                TurnVerifier(b't'*32, owner=self.owner, chat=sid, profile=SCOPE[1], clock=self.clock))
        self.verifier = NativeASRScopeVerifier(identity_for=self.identity,
            verifier_for=lambda *scope: self.resolve(*scope, index=1), clock=self.clock)
        self.registry_root = self.state/'materials'
        root = self.registry_root/hashlib.sha256(self.owner.encode()).hexdigest()/'media'
        # This factory accepts NEW synthetic state only. No populated bootstrap.
        if root.exists(): raise ValueError('asr_candidate_requires_new_material_root')
        root.mkdir(parents=True, mode=0o700)
        root.parent.chmod(0o700); self.registry_root.chmod(0o700)
        control = self.state/'mm-control'; control.mkdir(mode=0o700)
        self.mm = p.MMJobStore(root, control_root=control)
        self.mm.guard.initialize_live()
        self.budget = p.MonthlyBudget(root, recovery_guard=self.mm.guard)
        candidate = self
        class ExactProvider(Provider):
            def request(self, task, binding):
                row = candidate.core.store.conn.execute(
                    'SELECT * FROM ui26_asr_jobs WHERE attempt_id=?', (task['attempt_id'],)).fetchone()
                if row is None or row['task_ref'] != task['task_ref']:
                    raise AssertionError('provider task/attempt changed')
                original = candidate.app.services['attachments'].call('original',
                    dict(session_id=row['session_id'], request_key=row['upload_request_key']), candidate.identity())
                audio = task['payload']['messages'][-1]['content'][0]['input_audio']['data'].split(',', 1)[1]
                if base64.b64decode(audio) != base64.b64decode(original['content_base64']):
                    raise AssertionError('provider original bytes changed')
                return super().request(task, binding)
        self.provider = ExactProvider(self.budget)
        self.ipc = self.app = self.core = None

    @staticmethod
    def facts():
        return dict(authenticated=True, principal=SCOPE[0], profile=SCOPE[1])

    def identity(self, selector=SELECTOR):
        if selector != SELECTOR: return None
        facts = self.facts()
        return dict(facts, allowed_sessions=self.ownership.sessions(facts))

    def resolve(self, owner, chat, profile, *, index):
        pair = self.configured.get((owner, chat, profile))
        if pair is None or chat not in self.identity()['allowed_sessions']: return None
        return pair[index]

    def selector(self, identity):
        if any(identity.get(k) != v for k, v in self.facts().items()):
            raise PermissionError('native_asr_scope_unavailable')
        return SELECTOR

    def context(self, identity, row):
        from adapters.multimodal.production import ProcessingHostContext
        return dict(ProcessingHostContext(self.owner, row['session_id'], row['profile'],
            'isolated-native-host', row['task_ref'], row['attempt_id']).to_dict(),
            blob_root=self.mm.guard.root, job_store=self.mm, artifact_sink=self.mm.artifact_sink,
            client=self.provider, binding=self.provider.binding,
            asr_sync_max_duration_s=60, asr_sync_max_bytes=10**7)

    def ports(self, core):
        self.core = core
        stage = self.state/'staging'; stage.mkdir(mode=0o700, exist_ok=True)
        core.material_staging_dir = str(stage)
        return dict(materials=dict(registry_root=self.registry_root, allowed_mimes=['audio/wav']),
            mm_bindings={SCOPE: dict(store=self.mm)}, native_asr=dict(selector_for=self.selector,
                identity_for=self.identity, native_context=self.context,
                signer_for_scope=lambda *scope: self.resolve(*scope, index=0),
                material_broker=self.state/'asr.sock'))

    def start(self, app):
        from adapters.secretary_school.broker import BrokerServer
        self.app = app
        self.ipc = BrokerServer(self.state/'asr.sock', app.services['ui26.asr_authority'], school_uid=os.geteuid())
        self.ipc.start()

    def close(self):
        if self.ipc: self.ipc.stop()
        if self.app: self.app.services['ui26.asr_authority'].close()
        (self.state/'asr-leaf-report.json').write_text(json.dumps(dict(
            boundary='NATIVE_CORE_MM_WITH_FAKE_ASR_PROVIDER_ONLY', provider_calls=self.provider.calls,
            native_messages=len(self.db._read_all('SELECT id FROM messages'))), indent=2)+'\n')
        self.db.close()

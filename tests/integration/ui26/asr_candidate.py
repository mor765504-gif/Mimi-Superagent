"""Isolated ASR bindings for the collected native/model candidate.

Actual SessionDB, Core signatures/authority, U09 originals, native MM and private
broker run unchanged. Default provider I/O is fake. Real I/O requires an explicit
trusted factory; its actual binding and usage sink remain coherent end to end.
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
    def __init__(self, state, *, provider_factory=None, canary_adapter=None):
        from hermes_state import SessionDB
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        from deploy.mimi_cli.ui26_asr_authority import NativeASRScopeVerifier
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        from adapters.multimodal import production as p
        self.state = Path(state)
        account_root = getattr(provider_factory, 'account_root', None)
        if account_root is not None and (self.state == account_root or account_root in self.state.parents
                                         or self.state in account_root.parents):
            raise ValueError('account_and_canary_roots_must_be_disjoint')
        self.injected = provider_factory is not None
        self.canary_adapter = canary_adapter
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
        self.ipc = self.app = self.core = None
        if provider_factory is not None:
            from adapters.multimodal.providers.bailian import BailianClient
            self.provider = provider_factory(self.mm)
            if not isinstance(self.provider, BailianClient):
                raise TypeError('actual_bailian_client_required')
            self.budget = self.provider.usage_sink
            return
        from adapters.multimodal.tests.test_processing_authority import Provider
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
            asr_sync_max_duration_s=10 if self.injected else 60,
            asr_sync_max_bytes=1024*1024 if self.injected else 10**7)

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
        registry = app.services['attachments']._registry(*SCOPE, mime='audio/wav')
        if registry.state.guard is not self.mm.guard:
            raise ValueError('u09_upload_requires_same_mm_guard')
        if app.services['asr'].request_authority != app.services['ui26.asr_authority'].request:
            raise ValueError('same_native_request_authority_required')
        self.ipc = BrokerServer(self.state/'asr.sock', app.services['ui26.asr_authority'], school_uid=os.geteuid())
        self.ipc.start()
        if self.canary_adapter is not None:
            from server.app import Response
            # Authenticated, isolated test-host operations only; no domain edits.
            @app.route('GET', '/api/features/i0-asr/adapter.mjs')
            def adapter(request):
                return Response(Path(self.canary_adapter).read_bytes(), 'text/javascript')
            @app.route('GET', '/api/features/i0-asr/observation')
            def observation(request):
                return self.observation()
            @app.route('POST', '/api/features/i0-asr/fence-reopen')
            def reopen(request):
                return self.fence_reopen()

    def observation(self):
        result = dict(boundary='EXPLICIT_CLIENT_FACTORY' if self.injected else 'NATIVE_CORE_MM_WITH_FAKE_ASR_PROVIDER_ONLY',
                      native_messages=len(self.db._read_all('SELECT id FROM messages')),
                      upload_guard_checked_before_upload=True)
        if not self.injected:
            result['provider_calls'] = self.provider.calls
        else:
            mirror = self.provider.usage_sink
            # Only this isolated journal's attempt is eligible for account readback.
            local = mirror.journal.snapshot()
            account = mirror.account.snapshot()
            if len(local['attempts']) > 1:
                raise ValueError('canary_one_attempt_only')
            result['journal_attempts'] = list(local['attempts'])
            result['this_account_attempt'] = {a:dict(reservation=account['attempts'].get(a),
                usage=account['usage'].get(a)) for a in local['attempts']}
            result['mirror_matches'] = all(local['attempts'][a] == account['attempts'][a]
                and local['usage'].get(a) == account['usage'].get(a) for a in local['attempts'])
            from datetime import datetime
            from zoneinfo import ZoneInfo
            month = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m')
            result['account_totals'] = dict(month=month, totals=account['months'].get(month, {}),
                                          quota_blocked=account['quota_blocked'])
        boundary = getattr(self.app, 'test_boundary', None)
        if boundary is not None:
            result['native_agent_constructions'] = len(boundary['native'].agent_checks)
        if hasattr(self, 'fixture_counts'):
            result['fixture_counts'] = dict(self.fixture_counts)
        return result

    def fence_reopen(self):
        # Quiescent same-object reopen, same MM owner, no bootstrap/owner adoption.
        # Trusted driver awaits submit/resume/list before this test-only route.
        # Native fence performs the actual in-flight invocation validation.
        epoch = self.mm.guard.status()['store_epoch']
        with self.mm.guard.snapshot_fence(recovery_id='i0-a13-canary', expected_epoch=epoch,
                mode='reject', deadline=time.monotonic()+5) as ticket:
            manifest = self.mm.guard.snapshot_manifest(ticket)
        self.app.services['ui26.asr_authority'].close()
        store = self.core.store
        db_path, blob_dir, native_path = store.db_path, store.blob_dir, self.db.db_path
        store.close(); store.__init__(db_path, blob_dir)
        self.db.close(); self.db.__init__(db_path=native_path)
        result = dict(snapshot=manifest, same_mm_owner=True, same_store_objects=True,
                      observation=self.observation())
        (self.state/'asr-recovery.json').write_text(json.dumps(result, indent=2)+'\n')
        return result

    def close(self):
        if self.ipc: self.ipc.stop()
        if self.app: self.app.services['ui26.asr_authority'].close()
        (self.state/'asr-leaf-report.json').write_text(json.dumps(self.observation(), indent=2)+'\n')
        if hasattr(self, 'source_roots'):
            import sys
            hashes = {}
            for module in tuple(sys.modules.values()):
                file = getattr(module, '__file__', None)
                if not file: continue
                path = Path(file).resolve()
                for label, root in self.source_roots.items():
                    if path.is_relative_to(root) and path.is_file() and path.suffix == '.py':
                        hashes[label+'/'+str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
                        break
            (self.state/'asr-runtime-sources.json').write_text(json.dumps(dict(
                scope='loaded project Python source closure; stdlib/installed runtime excluded',
                files=dict(sorted(hashes.items()))),indent=2)+'\n')
        if self.injected: self.provider.close()
        self.db.close()

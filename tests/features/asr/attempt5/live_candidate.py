"""Bounded test-host composition of documented I0 ASRCandidate ports.

Unlike the existing explicitly fake ASRCandidate, this constructor requires an
actual BailianClient. Its binding/usage sink remain the same through every
request context. Only isolated test identities/signatures/session state are
synthetic. Provider content is never replaced, relabelled fake or defaulted.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import time
import wave

from bootstrap import ROOT, BACK, I0, setup, stop_check

SCOPE = ('u10-canary', 'default')
SESSION = 'u10-canary-session'
SELECTOR = 'u10-canary-selector'


def short_wav(raw):
    if not isinstance(raw, bytes) or len(raw) > 1024*1024 or len(raw) < 44:
        raise ValueError('canary_wav_size_denied')
    with wave.open(io.BytesIO(raw), 'rb') as wav:
        if wav.getcomptype() != 'NONE' or wav.getnchannels() not in (1, 2) or wav.getsampwidth() != 2:
            raise ValueError('canary_pcm16_wav_required')
        duration = wav.getnframes()/wav.getframerate()
        data = wav.readframes(wav.getnframes())
        if len(data) != wav.getnframes()*wav.getnchannels()*2 or not 0 < duration <= 10:
            raise ValueError('canary_wav_duration_denied')
    return duration


def make_client(binding, transport, secret_reader, usage_sink):
    from adapters.multimodal.providers.bailian import BailianClient, BailianError

    class OneShortASRClient(BailianClient):
        attempt = None

        def _bounded(self, task, *, preflight=False):
            if task.get('model_id') != 'qwen3-asr-flash' or task.get('data_category') != 'audio':
                raise BailianError('canary_sync_asr_only', 'needs_authorization')
            duration = task.get('audio_seconds')
            if type(duration) not in (int, float) or not 0 < duration <= 10:
                raise BailianError('canary_short_wav_required', 'needs_authorization')
            # Native ASR deliberately validates its task BEFORE obtaining the
            # audio source. Full byte validation remains mandatory in request.
            if preflight and task.get('payload') == {}:
                return
            try:
                content = task['payload']['messages'][-1]['content']
                if len(content) != 1 or content[0]['type'] != 'input_audio':
                    raise ValueError()
                url = content[0]['input_audio']['data']
                if not url.startswith('data:audio/wav;base64,') or len(url) > 1400000:
                    raise ValueError()
                raw = base64.b64decode(url.split(',', 1)[1], validate=True)
                duration = short_wav(raw)
                if abs(duration-task['audio_seconds']) > 0.000001:
                    raise ValueError()
            except Exception:
                raise BailianError('canary_short_wav_required', 'needs_authorization') from None
            if self.attempt is not None and self.attempt != task['attempt_id']:
                raise BailianError('canary_one_attempt_only', 'needs_authorization')

        def validate(self, task, binding, *, asynchronous=False):
            self._bounded(task, preflight=True)
            return super().validate(task, binding, asynchronous=asynchronous)

        def request(self, task, binding):
            stop_check()
            self._bounded(task)
            self.attempt = task['attempt_id']
            return super().request(task, binding)

    return OneShortASRClient(binding, transport, secret_reader, usage_sink)


class LiveASRCandidate:
    def __init__(self, state, provider_factory):
        # Caller supplies a NEW absolute root, owned by the current Hermes UID.
        # Never open an existing Core/native/MM/material/recovery test root.
        self.state = Path(state)
        if not self.state.is_absolute() or self.state.resolve() != self.state:
            raise ValueError('new_absolute_state_required')
        account_root = getattr(provider_factory, 'account_root', None)
        if account_root is not None and (self.state == account_root or account_root in self.state.parents
                                         or self.state in account_root.parents):
            raise ValueError('account_and_canary_roots_must_be_disjoint')
        self.state.mkdir(mode=0o700, exist_ok=False)
        self.attachment_feature, self.asr_feature = setup(self.state/'native-home')
        from hermes_state import SessionDB
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        from deploy.mimi_cli.ui26_asr_authority import NativeASRScopeVerifier
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        from adapters.multimodal import production as p
        self.owner = json.dumps(list(SCOPE), separators=(',', ':'))
        self.db = SessionDB(self.state/'native-sessions.db')
        self.ownership = NativeSessionOwnership({SCOPE: self.db})
        self.db.create_session(SESSION, source='api_server', profile_name=SCOPE[1])
        self.ownership.grant_session(self.facts(), SESSION)
        self.clock = time.time
        # Fixed fake signing key for new isolated test authority only. No key
        # file, actual installed identity, scope registration or key generation.
        self.pair = (TurnSigner(b't'*32, owner=self.owner, chat=SESSION, profile=SCOPE[1], clock=self.clock),
                     TurnVerifier(b't'*32, owner=self.owner, chat=SESSION, profile=SCOPE[1], clock=self.clock))
        self.verifier = NativeASRScopeVerifier(identity_for=self.identity,
            verifier_for=lambda *scope: self.resolve(*scope, index=1), clock=self.clock)
        self.registry_root = self.state/'materials'
        root = self.registry_root/hashlib.sha256(self.owner.encode()).hexdigest()/'media'
        root.mkdir(parents=True, mode=0o700)
        root.parent.chmod(0o700); self.registry_root.chmod(0o700)
        control = self.state/'mm-control'; control.mkdir(mode=0o700)
        self.mm = p.MMJobStore(root, control_root=control)
        self.mm.guard.initialize_live()  # ONLY the new empty test host
        self.provider = provider_factory(self.mm)
        from adapters.multimodal.providers.bailian import BailianClient
        if not isinstance(self.provider, BailianClient):
            raise TypeError('actual_bailian_client_required')
        self.app = self.core = self.store = self.ipc = None
        self.mount(initialize=True)

    @staticmethod
    def facts():
        return dict(authenticated=True, principal=SCOPE[0], profile=SCOPE[1])

    def identity(self, selector=SELECTOR):
        if selector != SELECTOR: return None
        return dict(self.facts(), allowed_sessions=self.ownership.sessions(self.facts()))

    def resolve(self, owner, chat, profile, *, index):
        if (owner, chat, profile) != (self.owner, SESSION, SCOPE[1]): return None
        if chat not in self.identity()['allowed_sessions']: return None
        return self.pair[index]

    def context(self, identity, row):
        from adapters.multimodal.production import ProcessingHostContext
        return dict(ProcessingHostContext(self.owner, row['session_id'], row['profile'],
            'u10-isolated-canary-host', row['task_ref'], row['attempt_id']).to_dict(),
            blob_root=self.mm.guard.root, job_store=self.mm, artifact_sink=self.mm.artifact_sink,
            client=self.provider, binding=self.provider.binding,
            asr_sync_max_duration_s=10, asr_sync_max_bytes=1024*1024)

    def mount(self, *, initialize=False):
        from assisthub_core.store import Store
        from assisthub_core.service_host import CoreServiceHost
        from adapters.multimodal.ui26_asr import ASRService, recovery_registry_factory
        from adapters.multimodal.ui26_materials import AttachmentMaterials
        from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority
        from deploy.mimi_cli.ui26_host import NativeMMHost
        from adapters.secretary_school.broker import BrokerServer
        from server.app import App
        self.store = Store(self.state/'core.db', self.state/'blobs')
        if initialize:
            for schema in (ROOT/'tests/features/asr/evidence/attempt5/frozen/u09_schema.sql',
                           BACK/'core/assisthub_core/ui26_schema_asr.sql'):
                self.store.conn.executescript(schema.read_text())
        self.core = CoreServiceHost(self.store, scopes={}, material_turn_verifier=self.verifier)
        stage = self.state/'staging'; stage.mkdir(mode=0o700, exist_ok=True)
        self.core.material_staging_dir = str(stage)
        self.materials = AttachmentMaterials(self.core, registry_root=self.registry_root, allowed_mimes=['audio/wav'])
        self.materials._registry_type = recovery_registry_factory(lambda root: self.mm)
        self.authority = NativeASRAuthority(self.core, self.materials,
            selector_for=lambda identity: SELECTOR, identity_for=self.identity,
            native_context=self.context, signer_for_scope=lambda *scope: self.resolve(*scope, index=0),
            material_broker=self.state/'asr.sock')
        self.ipc = BrokerServer(self.state/'asr.sock', self.authority, school_uid=os.geteuid())
        self.ipc.start()
        self.mm_host = NativeMMHost(self.registry_root, {SCOPE: dict(store=self.mm,
            context_factory=self.authority.context, grants=self.authority.grants)})
        self.service = ASRService(self.store, self.materials, self.mm_host.executor,
                                  request_authority=self.authority.request)
        self.app = App(root=I0, services={'asr': self.service, 'attachments': self.materials})
        self.app.set_auth_provider(lambda request: self.identity())
        self.attachment_feature.register(self.app); self.asr_feature.register(self.app)

    def call(self, path, body=None, *, query=None):
        from server.app import Request
        stop_check()
        status, result = self.app.handle(Request('GET' if query is not None else 'POST',
            '/api/features/'+path, query or {}, {}, body))
        if status >= 300: raise RuntimeError('canary_api_denied:'+str(status)+':'+str(result.get('error', {}).get('code')))
        return result

    def prepare(self, raw):
        short_wav(raw)
        upload = self.call('attachments/upload', dict(session_id=SESSION, request_key='audio',
            original_name='synthetic-canary.wav', declared_mime='audio/wav', content_base64=base64.b64encode(raw).decode()))
        return self.call('asr/prepare', dict(session_id=SESSION, request_key='asr', upload_request_key='audio',
            draft_id='u10-canary-draft', draft_revision=1, material_ref=upload['material_ref'], options={}))

    def operation(self, operation):
        if operation not in ('submit', 'resume'): raise ValueError('explicit_asr_operation_required')
        return self.call('asr/'+operation, dict(session_id=SESSION, request_key='asr'))

    def reopen(self):
        # Keep SAME live MM owner and account client; grants are not restored.
        self.ipc.stop(); self.authority.close(); self.core.material_authority.close(); self.store.close()
        from hermes_state import SessionDB
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        self.db.close(); self.db = SessionDB(self.state/'native-sessions.db')
        self.ownership = NativeSessionOwnership({SCOPE: self.db})
        self.mount()

    def close(self):
        if self.ipc: self.ipc.stop()
        if self.app: self.authority.close()
        if self.core: self.core.material_authority.close()
        if self.store: self.store.close()
        self.provider.close(); self.db.close()

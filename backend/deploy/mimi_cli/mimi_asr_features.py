"""Local Whisper execution primitive; Core authorization must surround every call.

This module is deliberately not an authority or an ASRService mount. The caller
must hold current material and processing grants, validate the source and bind
its stable attempt ID before using it. It never retries a claimed execution.
"""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sqlite3
import wave


def _normalize_local_segments(segments, frames, rate):
    """Bound small Whisper end-timestamp overshoots to the observed source.

    Whisper emits timestamp tokens on a coarse grid and can extend its last
    segment into padded audio. Do not accept segments starting outside the
    source, malformed values, or an overshoot larger than 100 ms.
    """
    duration = frames / rate
    end_ms = frames * 1000 // rate
    if not segments:
        raise ValueError('local_transcript_empty')
    result = []
    for start, end, text in segments:
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not math.isfinite(start) or not math.isfinite(end)
                or not isinstance(text, str) or not text.strip()
                or not 0 <= start < end or start >= duration
                or end > duration + 0.1):
            raise ValueError('local_transcript_timestamps_invalid')
        start_ms = round(start * 1000)
        bounded_end_ms = min(round(end * 1000), end_ms)
        if start_ms >= bounded_end_ms:
            raise ValueError('local_transcript_timestamps_invalid')
        result.append((start_ms, bounded_end_ms, text.strip()))
    return result


class LocalWhisperJobs:
    def __init__(self, root, *, model='small', cache_dir, engine_factory=None):
        self.root = Path(root)
        self.cache_dir = Path(cache_dir)
        if not self.root.is_absolute() or not self.cache_dir.is_absolute():
            raise ValueError('absolute_private_paths_required')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077:
            raise ValueError('private_job_directory_required')
        self.model, self.engine_factory = model, engine_factory
        self.db = sqlite3.connect(str(self.root / 'jobs.sqlite3'), timeout=30)
        os.chmod(self.root / 'jobs.sqlite3', 0o600)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs (attempt TEXT PRIMARY KEY, input_hash TEXT NOT NULL, language TEXT, state TEXT NOT NULL, result TEXT)')
        self.db.commit()

    def close(self):
        self.db.close()

    def prepare(self, attempt, wav_bytes, language=None):
        if not isinstance(attempt, str) or not attempt.strip() or not isinstance(wav_bytes, bytes):
            raise ValueError('invalid_local_asr_input')
        if language is not None and (not isinstance(language, str) or not language.strip()):
            raise ValueError('invalid_language')
        with wave.open(io.BytesIO(wav_bytes), 'rb') as audio:
            if audio.getnframes() < 1 or audio.getframerate() < 1:
                raise ValueError('empty_audio')
        digest = hashlib.sha256(wav_bytes).hexdigest()
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO jobs VALUES (?,?,?,?,NULL)', (attempt, digest, language, 'prepared'))
            row = self.db.execute('SELECT input_hash,language,state FROM jobs WHERE attempt=?', (attempt,)).fetchone()
            if row[:2] != (digest, language):
                raise ValueError('attempt_input_conflict')
        return self.read(attempt)

    def execute(self, attempt, wav_bytes, language=None):
        self.prepare(attempt, wav_bytes, language)
        with self.db:
            claimed = self.db.execute("UPDATE jobs SET state='running' WHERE attempt=? AND state='prepared'", (attempt,)).rowcount
        if not claimed:
            return self.read(attempt)
        try:
            if self.engine_factory is None:
                from faster_whisper import WhisperModel
                engine = WhisperModel(self.model, device='cpu', compute_type='int8', local_files_only=True, download_root=str(self.cache_dir))
            else:
                engine = self.engine_factory()
            segments, info = engine.transcribe(io.BytesIO(wav_bytes), language=language, vad_filter=False)
            items = [dict(start_s=float(x.start), end_s=float(x.end), text=x.text.strip()) for x in segments if x.text.strip()]
            value = dict(text=' '.join(x['text'] for x in items), segments=items, language=info.language)
            state = 'completed' if value['text'] else 'failed'
            result = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except Exception as error:
            # Once execution is claimed, an exception does not prove whether
            # inference finished. Preserve uncertainty and never resubmit.
            state, result = 'unknown', json.dumps({'error_type': type(error).__name__})
        with self.db:
            self.db.execute("UPDATE jobs SET state=?,result=? WHERE attempt=? AND state='running'", (state, result, attempt))
        return self.read(attempt)

    def read(self, attempt):
        row = self.db.execute('SELECT state,result FROM jobs WHERE attempt=?', (attempt,)).fetchone()
        if row is None:
            return {'attempt_id': attempt, 'state': 'unknown'}
        # A running owner may still complete; status-only recovery never resubmits.
        return {'attempt_id': attempt, 'state': row[0], 'result': json.loads(row[1]) if row[1] else None}


class LocalWhisperEngine:
    """Offline model. Constructing the engine never loads or downloads a model."""
    def __init__(self, model_path):
        self.model_path = Path(model_path)
        if not self.model_path.is_absolute() or not self.model_path.is_dir():
            raise ValueError('local_whisper_model_required')
        self._model = None

    def transcribe(self, raw, language=None):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(str(self.model_path), device='cpu', compute_type='int8', local_files_only=True)
        segments, info = self._model.transcribe(io.BytesIO(raw), language=language, vad_filter=False)
        return [(float(s.start), float(s.end), s.text.strip()) for s in segments if s.text.strip()]


class LocalASRExecutor:
    """Core ASR executor over existing current grants and the real MM job store.

    NativeASRAuthority owns the context and grants; no browser-supplied authority
    is accepted. WAV completeness only; other formats fail closed for now.
    """
    def __init__(self, authority, engine):
        self.authority, self.engine = authority, engine

    def __call__(self, row, identity, *, resume):
        from copy import deepcopy
        from adapters.capability_contracts import CapabilityResult, MaterialRef, ProviderJob
        from adapters.multimodal.asr import _evidence_result
        from adapters.multimodal.asr_coverage import wav_input
        from adapters.multimodal.intake import _load_material
        from adapters.multimodal.job_store import ProcessingJobStore
        from adapters.multimodal.production import MaterialReadGuard
        from dataclasses import replace
        ctx = self.authority.context(deepcopy(identity), deepcopy(row))
        options = json.loads(row['options'])
        if resume:
            options['job_ref'] = row['attempt_id']
        arguments = dict(material_ref=json.loads(row['material_ref']), options=options)
        grants = self.authority.grants(ctx, deepcopy(arguments))
        ref = MaterialRef.from_dict(arguments['material_ref'])
        if ref.mime not in ('audio/wav', 'audio/webm'):
            return CapabilityResult('unavailable', None, (), ('local_audio_format_unsupported',), (), row['attempt_id']).to_dict()
        guard = MaterialReadGuard(ctx['material_authority_broker'], grants['_material_turn'],
            tool='transcribe_audio', arguments=arguments, owner=ctx['owner_ref'], chat=ctx['chat_id'])
        try:
            if guard.binding.get('task') != row['task_ref']:
                raise PermissionError('processing_read_task_mismatch')
            ctx = dict(ctx, material_read_guard=guard)
            store = ProcessingJobStore(ctx, ref, 'transcribe_audio', arguments, grants['_processing_turn'])
            handle = None
            target = options.get('_transcript_target')
            with store.invocation():
                if target is not None:
                    handle = self.authority.prepare_meeting_completion(arguments, grants, store._authority, resume=resume)
                with store.operation(attempt_id=row['attempt_id'], kind='resume' if resume else 'start') as op:
                    saved = store.load(row['attempt_id'])
                    if saved is None and resume:
                        result = CapabilityResult('unknown', None, (), ('attempt_not_found',), (), row['attempt_id'])
                    elif saved is None:
                        guard.check(ref)
                        if ref.mime == 'audio/wav':
                            raw, _, gaps = _load_material(ref, host_ctx=ctx)
                            if gaps:
                                raise ValueError('local_audio_invalid')
                            observation = wav_input(raw, ref)
                        else:
                            guard.check(ref)
                            raw = ctx['material_registry'].content(ref)
                            observed = observe_local_audio(raw, mime=ref.mime, source_sha256=ref.sha256)
                            observation = dict(observed, total_frames=observed['samples'], source_sha256=ref.sha256)
                        store.claim_dispatch(row['attempt_id'])
                        job = ProviderJob(row['task_ref'], row['attempt_id'], None, 'local-whisper',
                            str(self.engine.model_path), 'unknown', (), ())
                        fp = hashlib.sha256(('local-whisper:' + str(self.engine.model_path)).encode()).hexdigest()
                        meta = dict(phase='submitting', material_ref=ref.to_dict(), source_material_ref=None,
                            binding_fingerprint=fp, track_ids=[0], gaps=[], result=None)
                        if not store.create(job, meta):
                            raise RuntimeError('local_attempt_collision')
                        with store.provider_call():
                            segments = self.engine.transcribe(raw, options.get('language'))
                        segments = _normalize_local_segments(segments, observation['total_frames'], observation['sample_rate'])
                        # Neutral archived transcript schema understood by Core evidence conversion.
                        transcript = dict(transcripts=[dict(text=' '.join(t for _, _, t in segments),
                            sentences=[dict(text=t, begin_time=a, end_time=b) for a,b,t in segments])])
                        content = json.dumps(transcript, ensure_ascii=False).encode()
                        digest = hashlib.sha256(json.dumps(transcript, sort_keys=True, separators=(',', ':'),
                            ensure_ascii=False, allow_nan=False).encode()).hexdigest()
                        coverage = dict(version='host-wav-coverage/1' if ref.mime == 'audio/wav' else 'local-webm-opus-coverage/1', store_id=op.store_id,
                            attempt=row['attempt_id'], task_ref=row['task_ref'], original=ref.to_dict(),
                            provider_binding_sha256=fp, input=observation,
                            parts=[dict(start_frame=0, end_frame=observation['total_frames'], input_sha256=ref.sha256)],
                            completion_sha256=digest)
                        artifact = ctx['artifact_sink'](attempt_id=row['attempt_id'], material_ref=ref,
                            content=content, mime='application/json')
                        job = replace(job, state='succeeded', artifact_refs=(artifact,))
                        meta.update(phase='archived', result=transcript, input_coverage=coverage)
                        store.save(job, meta)
                        saved = (job, meta)
                    if saved is not None:
                        job, meta = saved
                        if job.provider != 'local-whisper' or meta.get('material_ref') != ref.to_dict():
                            raise PermissionError('local_attempt_binding_mismatch')
                        if job.state == 'succeeded' and meta.get('phase') == 'archived' and job.artifact_refs:
                            result = CapabilityResult('ok', dict(job=job.to_dict(), provider_result=meta['result'],
                                track_ids=meta['track_ids']), job.artifact_refs, (), job.usage_refs, job.attempt_id)
                            result = _evidence_result(result, ref, options.get('language'))
                        else:
                            result = CapabilityResult('unknown', None, (), ('submission_unknown',), (), job.attempt_id)
                result = store.release_final(result)
            value = result.to_dict()
            if target is not None and value.get('status') == 'ok':
                receipt = self.authority.commit_meeting_completion(handle, target)
                value['data']['transcript_receipt'] = receipt
            return value
        finally:
            guard.release()


class NativeASRBrokerAdapter:
    """Adapt NativeASRAuthority to the current BrokerServer constructor."""
    def __init__(self, authority, *, c1_asr_host_socket=None):
        self.authority = authority
        self.extraction_capability = None
        self.c1_asr_source_enabled = c1_asr_host_socket is not None
        if self.c1_asr_source_enabled:
            path = Path(c1_asr_host_socket)
            if not path.is_absolute():
                raise ValueError('absolute_core_host_socket_required')
            self.material_host_socket = str(path)
            self.verifier = authority.authority.verifier
            if not callable(getattr(self.verifier, 'verify', None)) or not callable(getattr(self.verifier, 'clock', None)):
                raise ValueError('current_asr_verifier_required')
        else:
            self.material_host_socket = authority.material_host_socket

    async def call(self, name, args, credential):
        return await self.authority.call(name, args, credential)

    def cancel(self):
        self.authority.cancel()


def observe_local_audio(raw, *, mime, source_sha256):
    """Decode one original locally and return reproducible input observations.

    This is not a Core completion proof: the trusted completion verifier must
    independently repeat the observation against its current registered bytes.
    """
    if not isinstance(raw, bytes) or not raw or hashlib.sha256(raw).hexdigest() != source_sha256:
        raise ValueError('original_audio_digest_mismatch')
    if mime not in ('audio/wav', 'audio/webm'):
        raise ValueError('unsupported_original_audio')
    import av
    digest = hashlib.sha256()
    sample_count = 0
    with av.open(io.BytesIO(raw), mode='r') as container:
        audio = list(container.streams.audio)
        if len(audio) != 1 or len(container.streams) != 1:
            raise ValueError('single_audio_stream_required')
        format_names = set(container.format.name.split(','))
        if mime == 'audio/webm' and (not {'matroska', 'webm'} & format_names or audio[0].codec_context.name != 'opus'):
            raise ValueError('webm_opus_required')
        if mime == 'audio/wav' and 'wav' not in format_names:
            raise ValueError('wav_required')
        resampler = av.AudioResampler(format='s16', layout='mono', rate=16000)
        def add(frame):
            nonlocal sample_count
            for converted in resampler.resample(frame):
                sample_count += converted.samples
                digest.update(converted.to_ndarray().tobytes())
        for frame in container.decode(audio[0]):
            add(frame)
        add(None)
    if sample_count < 1:
        raise ValueError('empty_audio')
    return dict(version='local-decoded-audio/1', original_sha256=source_sha256,
        original_mime=mime, decoder='pyav', decoder_version=av.__version__,
        sample_rate=16000, channels=1, format='s16', samples=sample_count,
        decoded_sha256=digest.hexdigest())


class C1ASRActionJournal:
    """Host-only record of an authenticated ASR UI action; never a grant.

    The App adapter is responsible for calling record only for an authenticated
    prepare or submit request. C1 is rechecked while the native writer commits.
    """
    _schema = '''CREATE TABLE IF NOT EXISTS ui26_asr_actions (
        action_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
        principal TEXT NOT NULL, profile TEXT NOT NULL, generation INTEGER NOT NULL,
        action TEXT NOT NULL, request_key TEXT NOT NULL, attempt_id TEXT NOT NULL,
        source_sha256 TEXT NOT NULL, created_at TEXT NOT NULL)'''

    def __init__(self, ownership):
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        if type(ownership) is not C1NativeSessionOwnership or ownership.profiles is None:
            raise ValueError('current_c1_ownership_required')
        self.ownership = ownership

    def install(self, identity):
        db, _ = self.ownership._store(identity)
        def setup(conn):
            from deploy.mimi_cli.ui26_finance_action_journal import _normalize_sql
            definitions = [
                ('table', 'ui26_asr_actions', self._schema),
                ('table', 'ui26_asr_meeting_approvals', '''CREATE TABLE IF NOT EXISTS ui26_asr_meeting_approvals (
                    action_id TEXT PRIMARY KEY REFERENCES ui26_asr_actions(action_id),
                    target_json TEXT NOT NULL)'''),
                ('trigger', 'ui26_asr_meeting_approvals_no_update', "CREATE TRIGGER IF NOT EXISTS ui26_asr_meeting_approvals_no_update BEFORE UPDATE ON ui26_asr_meeting_approvals BEGIN SELECT RAISE(ABORT, 'immutable_asr_meeting_action'); END"),
                ('trigger', 'ui26_asr_meeting_approvals_no_delete', "CREATE TRIGGER IF NOT EXISTS ui26_asr_meeting_approvals_no_delete BEFORE DELETE ON ui26_asr_meeting_approvals WHEN EXISTS (SELECT 1 FROM ui26_asr_actions WHERE action_id=OLD.action_id) BEGIN SELECT RAISE(ABORT, 'immutable_asr_meeting_action'); END"),
                ('trigger', 'ui26_asr_actions_no_update', "CREATE TRIGGER IF NOT EXISTS ui26_asr_actions_no_update BEFORE UPDATE ON ui26_asr_actions BEGIN SELECT RAISE(ABORT, 'immutable_asr_action'); END"),
                ('trigger', 'ui26_asr_actions_no_delete', "CREATE TRIGGER IF NOT EXISTS ui26_asr_actions_no_delete BEFORE DELETE ON ui26_asr_actions WHEN EXISTS (SELECT 1 FROM sessions WHERE id=OLD.session_id) BEGIN SELECT RAISE(ABORT, 'immutable_asr_action'); END"),
            ]
            for kind, name, sql in definitions:
                current = conn.execute('SELECT type,sql FROM sqlite_master WHERE name=?', (name,)).fetchone()
                if current is not None and (current['type'] != kind or _normalize_sql(current['sql']) != _normalize_sql(sql)):
                    raise ValueError('native_asr_action_schema_conflict')
                conn.execute(sql)
        db._execute_write(setup)

    def record(self, identity, row, action):
        from datetime import datetime, timezone
        from uuid import uuid4
        if (action not in ('prepare', 'submit') or not isinstance(identity, dict) or
                identity.get('authenticated') is not True or not isinstance(row, dict) or
                (row.get('principal'), row.get('profile')) != (identity.get('principal'), identity.get('profile'))):
            raise PermissionError('authenticated_asr_action_required')
        sid, key, attempt = (row.get(k) for k in ('session_id', 'request_key', 'attempt_id'))
        if any(not isinstance(v, str) or not v.strip() for v in (sid, key, attempt)):
            raise ValueError('invalid_asr_action')
        ref = json.loads(row['material_ref']) if isinstance(row.get('material_ref'), str) else row.get('material_ref')
        from adapters.capability_contracts import MaterialRef
        material = MaterialRef.from_dict(ref); material.validate()
        if (material.kind != 'original' or material.source_ref != dict(surface='ui26-attachments',
                session_id=sid, request_key=row.get('upload_request_key'))):
            raise PermissionError('exact_asr_original_required')
        generation = self.ownership.generation(identity, sid)
        db, _ = self.ownership._store(identity)
        action_id = uuid4().hex
        def write(conn):
            found = conn.execute("SELECT source FROM sessions WHERE id=?", (sid,)).fetchone()
            if found is None or found['source'] != 'api_server':
                raise PermissionError('native_session_owner_changed')
            conn.execute('INSERT INTO ui26_asr_actions VALUES (?,?,?,?,?,?,?,?,?,?)',
                (action_id, sid, identity['principal'], identity['profile'], generation, action, key,
                 attempt, material.sha256, datetime.now(timezone.utc).isoformat()))
        with self.ownership.hold(identity, sid, generation):
            db._execute_write(write)
        return dict(action_id=action_id, generation=generation, action=action, session_id=sid,
                    request_key=key, attempt_id=attempt, source_sha256=material.sha256)

    def verify(self, identity, action):
        if not isinstance(action, dict) or set(action) != {'action_id', 'generation', 'action', 'session_id', 'request_key', 'attempt_id', 'source_sha256'}:
            raise PermissionError('current_asr_action_required')
        db, _ = self.ownership._store(identity)
        with self.ownership.hold(identity, action['session_id'], action['generation']):
            rows = db._read_all('SELECT * FROM ui26_asr_actions WHERE action_id=?', (action['action_id'],))
            if len(rows) != 1:
                raise PermissionError('current_asr_action_required')
            found = rows[0]
            if ((found['principal'], found['profile']) != (identity.get('principal'), identity.get('profile')) or
                    any(found[k] != action[k] for k in action)):
                raise PermissionError('current_asr_action_required')
        return True

    def approve_meeting(self, identity, row):
        target = json.loads(row['options']).get('_transcript_target')
        if not isinstance(target, dict) or set(target) != {'mode', 'transcript_id', 'expected_revision'}:
            raise PermissionError('meeting_target_required')
        action = self.record(identity, row, 'prepare')
        db, _ = self.ownership._store(identity)
        encoded = json.dumps(target, sort_keys=True, separators=(',', ':'))
        with self.ownership.hold(identity, action['session_id'], action['generation']):
            db._execute_write(lambda conn: conn.execute(
                'INSERT INTO ui26_asr_meeting_approvals VALUES (?,?)', (action['action_id'], encoded)))
        return action

    def verify_meeting(self, identity, row):
        target = json.loads(row['options']).get('_transcript_target')
        encoded = json.dumps(target, sort_keys=True, separators=(',', ':'))
        generation = self.ownership.generation(identity, row['session_id'])
        db, _ = self.ownership._store(identity)
        with self.ownership.hold(identity, row['session_id'], generation):
            rows = db._read_all('SELECT a.source_sha256 FROM ui26_asr_actions a JOIN ui26_asr_meeting_approvals m ON m.action_id=a.action_id WHERE a.principal=? AND a.profile=? AND a.session_id=? AND a.generation=? AND a.attempt_id=? AND a.action=? AND m.target_json=?',
                (identity['principal'], identity['profile'], row['session_id'], generation, row['attempt_id'], 'prepare', encoded))
        material = json.loads(row['material_ref'])
        if not rows or any(x['source_sha256'] != material['sha256'] for x in rows):
            raise PermissionError('current_meeting_approval_required')
        return target


class C1ASRService:
    """App-facing authenticated operations, recording only actual calls."""
    def __init__(self, service, authority, journal):
        from adapters.multimodal.ui26_asr import ASRService
        if (not isinstance(service, ASRService) or service.request_authority != authority.request or
                authority.action_journal is not journal or not isinstance(journal, C1ASRActionJournal)):
            raise ValueError('c1_asr_composition_required')
        self.service, self.authority, self.journal = service, authority, journal

    def call(self, operation, payload, identity):
        if not isinstance(identity, dict) or identity.get('authenticated') is not True or not isinstance(payload, dict):
            raise PermissionError('authenticated_asr_action_required')
        # A browser may select audio and language, but an internal transcript
        # target must be established by a trusted, explicitly approved meeting
        # action before it can be bound into processing arguments.
        if operation == 'prepare' and isinstance(payload.get('options'), dict) and '_transcript_target' in payload['options']:
            from adapters.multimodal.ui26_asr import ASRError
            raise ASRError('native_transcript_target_untrusted', 403)
        sid = payload.get('session_id')
        if sid not in self.journal.ownership.sessions(identity):
            raise PermissionError('current_asr_session_required')
        generation = self.journal.ownership.generation(identity, sid)
        binding = (identity['principal'], identity['profile'], sid)
        if operation == 'submit':
            if set(payload) != {'session_id', 'request_key'}:
                raise ValueError('invalid_asr_arguments')
            row = self.service._row(binding, payload.get('request_key'))
            action = self.journal.record(identity, row, 'submit')
            with self.authority.authenticated_action(action):
                result = self.service.call(operation, payload, identity)
        else:
            result = self.service.call(operation, payload, identity)
            if operation == 'prepare':
                row = self.service._row(binding, payload.get('request_key'))
                self.journal.record(identity, row, 'prepare')
        # No broker or external call while the C1 fence holds Store's lock.
        with self.journal.ownership.hold(identity, sid, generation):
            pass
        return result


class C1LocalASRMount:
    """Own the ordinary U10 ASR service and its private broker lifecycle.

    The caller supplies already-open C1, Core and MM owners and stops App ingress
    before close. This mount neither installs migrations nor grants authority.
    Meeting transcript completion requires a separate trusted meeting path.
    """
    def __init__(self, app, core_store, materials, authority, journal, engine):
        import os
        from adapters.multimodal.ui26_asr import ASRService
        from adapters.secretary_school.broker import BrokerServer
        if app.services.get('asr') is not None:
            raise ValueError('asr_service_already_mounted')
        if materials.store is not core_store or authority.delegate.store is not core_store:
            raise ValueError('asr_core_store_mismatch')
        service = ASRService(core_store, materials, LocalASRExecutor(authority, engine),
                             request_authority=authority.request)
        wrapped = C1ASRService(service, authority, journal)
        broker = BrokerServer(authority.material_broker, NativeASRBrokerAdapter(
            authority, c1_asr_host_socket=authority.material_host_socket), school_uid=os.geteuid())
        try:
            broker.start()
            app.services['asr'] = wrapped
        except BaseException:
            broker.stop()
            raise
        self.app, self.service, self.broker = app, wrapped, broker
        self.closed = False

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.app.services.get('asr') is self.service:
            del self.app.services['asr']
        self.broker.stop()


class MimiMeetingASR:
    """Explicit App meeting action on the existing C1 and enterprise owners."""
    path = '/api/features/asr/meeting/prepare'

    def __init__(self, app, enterprise, ordinary_mount):
        from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
        if (type(enterprise) is not MimiEnterprise or enterprise.app is not app or
                enterprise.core is None or enterprise.bindings is None or ordinary_mount.app is not app or
                app.services.get('asr') is not ordinary_mount.service or
                app.services.get('meeting_asr') is not None):
            raise ValueError('current_meeting_owners_required')
        self.app, self.enterprise, self.mount = app, enterprise, ordinary_mount
        self.service = ordinary_mount.service
        self.authority = self.service.authority
        self.journal = self.service.journal
        if self.journal.ownership is not enterprise.ownership or self.authority.meeting_bind is not None:
            raise ValueError('current_meeting_ownership_required')
        self.bindings = []
        self.authority.meeting_bind = self._bind_source
        app.services['meeting_asr'] = self
        try:
            app.route('POST', self.path)(self._handle)
        except BaseException:
            del app.services['meeting_asr']
            self.authority.meeting_bind = None
            raise

    def _handle(self, request):
        from server.shared.transport import ApiError
        from uuid import uuid5, NAMESPACE_URL
        identity = request.auth
        try:
            facts = self.enterprise._identity()
            if (request.query or not isinstance(identity, dict) or identity.get('authenticated') is not True or
                    (identity.get('principal'), identity.get('profile')) != (facts['principal'], facts['profile'])):
                raise PermissionError('current_meeting_identity_required')
            body = request.json
            fields = {'session_id','request_key','upload_request_key','draft_id','draft_revision','options','meeting'}
            if not isinstance(body, dict) or set(body) != fields or not isinstance(body['options'], dict) or '_transcript_target' in body['options']:
                raise ValueError('invalid_meeting_request')
            sid = body['session_id']
            if sid not in self.journal.ownership.sessions(identity):
                raise PermissionError('current_meeting_session_required')
            choice = body['meeting']
            if not isinstance(choice, dict) or choice.get('mode') not in ('new','existing'):
                raise ValueError('invalid_meeting_choice')
            if choice['mode'] == 'new' and set(choice) == {'mode'}:
                key = json.dumps([self.enterprise.account, sid, body['request_key']], ensure_ascii=False)
                target = dict(mode='new', transcript_id='meeting-'+uuid5(NAMESPACE_URL, key).hex, expected_revision=0)
            elif choice['mode'] == 'existing' and set(choice) == {'mode','transcript_id'}:
                tid = choice['transcript_id']
                if not isinstance(tid, str) or not tid.strip() or tid != tid.strip():
                    raise ValueError('invalid_transcript_id')
                # Retry retains the originally approved revision, even if a
                # previous response was lost after the revision was committed.
                from adapters.multimodal.ui26_asr import ASRError
                try:
                    prior = self.service.service._row((identity['principal'], identity['profile'], sid), body['request_key'])
                except ASRError as error:
                    if error.code != 'asr_job_not_found':
                        raise
                    prior = None
                if prior is not None:
                    target = json.loads(prior['options']).get('_transcript_target')
                    if not isinstance(target, dict) or target.get('mode') != 'existing' or target.get('transcript_id') != tid:
                        raise PermissionError('meeting_target_conflict')
                    self.journal.verify_meeting(identity, prior)
                else:
                    from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
                    generation = self.journal.ownership.generation(identity, sid)
                    with self.journal.ownership.hold(identity, sid, generation):
                        latest = SQLiteTranscriptRepository(self.enterprise.core.store.conn, self.enterprise.account).latest(tid)
                    if latest is None or type(latest.revision) is not int or latest.revision < 1:
                        raise PermissionError('current_transcript_revision_required')
                    target = dict(mode='existing', transcript_id=tid, expected_revision=latest.revision)
            else:
                raise ValueError('invalid_meeting_choice')
            lookup = self.service.service.materials.call('lookup', dict(session_id=sid, request_key=body['upload_request_key']), identity)
            if lookup.get('status') not in ('registered','bound'):
                raise PermissionError('current_meeting_original_required')
            payload = {k:body[k] for k in ('session_id','request_key','upload_request_key','draft_id','draft_revision')}
            payload['material_ref'] = lookup['material_ref']
            payload['options'] = dict(body['options'], _transcript_target=target)
            result = self.service.service.call('prepare', payload, identity)
            row = self.service.service._row((identity['principal'],identity['profile'],sid),body['request_key'])
            self.journal.approve_meeting(identity,row)
            return result
        except (ValueError, PermissionError, KeyError, TypeError) as exc:
            raise ApiError(403, 'MEETING_ACTION_DENIED', 'Current meeting action is required') from exc

    def _bind_source(self, identity, row, action, source_binding):
        selector = self.enterprise.grant_meeting_asr(identity, row, action, source_binding, self.journal)
        self.bindings.append(selector)

    def close(self):
        if self.authority.meeting_bind == self._bind_source:
            self.authority.meeting_bind = None
        for selector in self.bindings:
            self.enterprise.revoke_meeting_asr(selector)
        self.bindings.clear()
        if self.app.services.get('meeting_asr') is self:
            del self.app.services['meeting_asr']
        self.app.routes[:] = [route for route in self.app.routes if not (route[0] == 'POST' and route[1] == self.path and route[3] == self._handle)]


def mount_meeting_asr(app, enterprise, ordinary_mount):
    return MimiMeetingASR(app, enterprise, ordinary_mount)

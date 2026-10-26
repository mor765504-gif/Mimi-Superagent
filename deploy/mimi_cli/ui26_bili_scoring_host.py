"""Shared capture terminal publisher and current native scoring composition.

No source discovery, timer, rating parser, reservation, credential loader or
action transport. U08 owns scoring/effects; the existing job owns execution.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from deploy.mimi_cli.patch_bili_round_scoring import ROUND_SHA, STORAGE_SHA, preflight

ENV = 'UI26_BILI_CAPTURE_CONTEXT'
MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 200000  # U08 RatingInput.text bound; never silently shorten.
CONTEXT_SCHEMA = 'mimi.bili.capture.context.v1'
CAPTURE_SCHEMA = 'mimi.bili.capture.v1'
REJECTED_SCHEMA = 'mimi.bili.capture.rejected.v1'
CAPTURE_FILE = 'capture-v1.json'
CONTEXT_FILE = 'capture-context-v1.json'
BVID = re.compile(r'BV[1-9A-HJ-NP-Za-km-z]{10}')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(',', ':'))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError('capture_fields_invalid')
    return value


def text(value, limit=512):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('capture_text_missing_or_oversize')
    return value


def private_dir(path):
    path = Path(path)
    if (not path.is_absolute() or path.is_symlink() or not path.is_dir()
            or path.resolve() != path or path.stat().st_uid != os.getuid()
            or stat.S_IMODE(path.stat().st_mode) & 0o077):
        raise ValueError('existing_private_artifact_directory_required')
    return path


def read_bytes(path, limit=MAX_BYTES, *, private=True):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_size > limit
                or (private and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise ValueError('capture_file_missing_private_or_oversize')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('capture_file_oversize')
        return data


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate_capture_key')
        value[key] = item
    return value


def parse(raw):
    def invalid(_):
        raise ValueError('nonfinite_capture_value')
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=invalid)


def scope_of(identity):
    if not isinstance(identity, dict) or identity.get('authenticated') is not True:
        raise PermissionError('current_capture_identity_required')
    scope = {key: deepcopy(identity.get(key)) for key in ('principal', 'profile_id', 'profile')}
    text(scope['principal']); text(scope['profile_id'])
    if not isinstance(scope['profile'], dict):
        raise PermissionError('current_trusted_profile_facts_required')
    from zoneinfo import ZoneInfo
    ZoneInfo(text(scope['profile'].get('timezone')))
    canonical(scope)
    return scope


def validate_context(value):
    exact(value, ('schema', 'job_id', 'capture_id', 'scope', 'artifact_dir'))
    if value['schema'] != CONTEXT_SCHEMA:
        raise ValueError('capture_context_version_invalid')
    text(value['job_id']); text(value['capture_id'])
    scope = exact(value['scope'], ('principal', 'profile_id', 'profile'))
    scope_of(dict(authenticated=True, **scope))
    private_dir(value['artifact_dir'])
    return value


def event_id(context, bvid):
    return 'bili-capture:v1:' + digest(canonical([
        context['job_id'], context['capture_id'], bvid]).encode('utf-8'))


def storage_module(path):
    path = Path(path)
    if digest(read_bytes(path, private=False)) != STORAGE_SHA:
        raise ValueError('unsupported_storage_source')
    spec = importlib.util.spec_from_file_location('_ui26_capture_installed_storage', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def immutable_json(storage, path, value):
    """Existing host owns single attempt writer; never change retry identity/data."""
    # Match installed storage.atomic_json's actual pretty-printed bytes, not
    # only canonical hash bytes: segment indentation also counts toward bounds.
    payload = json.dumps(value, ensure_ascii=False, indent=2, default=str).encode('utf-8')
    if len(payload) > MAX_BYTES:
        raise ValueError('capture_file_oversize')
    if path.exists() or path.is_symlink():
        if parse(read_bytes(path)) != value:
            raise ValueError('capture_retry_conflict')
        return
    storage.atomic_json(path, value)  # mkstemp 0600 + atomic replace, installed primitive.


def publish_round_capture(done, scratch, storage_path):
    """Called ONLY by opt-in actual round, immediately before scratch cleanup.

    Preserve original human digest even for unsupported/missing captures. A
    category-only rejected artifact is then refused by the bound reader.
    """
    configured = os.environ.get(ENV)
    if not configured:
        return
    context_path = Path(configured)
    if not context_path.is_absolute():
        raise ValueError('absolute_capture_context_required')
    context = validate_context(parse(read_bytes(context_path, 16384)))
    directory = private_dir(context['artifact_dir'])
    if context_path != directory / CONTEXT_FILE:
        raise ValueError('capture_context_location_invalid')
    storage = storage_module(storage_path)
    artifact = {'schema': CAPTURE_SCHEMA, 'context': context,
                'producer': {'round_sha256': ROUND_SHA, 'storage_sha256': STORAGE_SHA}, 'records': []}
    try:
        if not isinstance(done, list) or not done or len(done) > 100:
            raise ValueError('capture_missing_or_oversize')
        seen = set()
        for item in done:
            bvid = item.get('video_id')
            if not isinstance(bvid, str) or not BVID.fullmatch(bvid) or bvid in seen:
                raise ValueError('capture_native_id_invalid')
            seen.add(bvid)
            raw = read_bytes(Path(scratch) / ('watch-' + bvid + '.json'), private=False)
            watch = parse(raw)
            segments = watch.get('segments')
            if not isinstance(segments, list) or not segments or len(segments) > 10000:
                raise ValueError('capture_segments_missing_or_oversize')
            # Empty segments are preserved; the total transcript must be nonempty.
            if any(not isinstance(s, dict) or not isinstance(s.get('text'), str) for s in segments):
                raise ValueError('capture_segments_invalid')
            segments = [{'text': s['text']} for s in segments]
            transcript = text(' '.join(s['text'] for s in segments), MAX_TEXT)
            if transcript != item.get('text') or item.get('segs') != len(segments):
                raise ValueError('capture_round_text_mismatch')
            artifact['records'].append({'bvid': bvid, 'source_event_id': event_id(context, bvid),
                'text': transcript, 'segments': segments,
                'provenance': {'watch_sha256': digest(raw), 'watch_bytes': len(raw),
                    'text_sha256': digest(transcript.encode('utf-8')),
                    'transformation': 'watch.segments[*].text joined by U+0020; no truncation',
                    'original_bytes_retained': False}})
        if len(json.dumps(artifact, ensure_ascii=False, indent=2).encode('utf-8')) > MAX_BYTES:
            raise ValueError('capture_file_oversize')
    except (ValueError, TypeError, KeyError, OSError):
        artifact = {'schema': REJECTED_SCHEMA, 'context': context, 'code': 'CAPTURE_MISSING_INVALID_OR_OVERSIZE'}
    immutable_json(storage, directory / CAPTURE_FILE, artifact)


class CaptureRoundPort:
    """One existing job/capture attempt, with a paired runner + source reader."""
    def __init__(self, *, round_path, artifact_dir, job_id, capture_id,
                 identity_provider, api, authorized, runner=subprocess.run):
        self.round_path = Path(round_path)
        if not self.round_path.is_absolute() or self.round_path.name != 'bili_round.py':
            raise ValueError('explicit_patched_round_required')
        self.storage_path = self.round_path.parent / 'app/mcp_server/storage.py'
        before = self.round_path.read_bytes()
        if preflight(before, self.storage_path.read_bytes()) != before:
            raise ValueError('round_capture_hook_not_installed')
        self.storage = storage_module(self.storage_path)
        self.directory = private_dir(artifact_dir)
        self.identity_provider, self.api, self.authorized = identity_provider, api, authorized
        self.context = validate_context({'schema': CONTEXT_SCHEMA, 'job_id': job_id,
            'capture_id': capture_id, 'scope': scope_of(identity_provider()),
            'artifact_dir': str(self.directory)})
        self._runner = runner
        self.completed = False
        self.ran = False

    def current(self):
        identity = self.identity_provider()
        if scope_of(identity) != self.context['scope']:
            raise PermissionError('capture_owner_or_profile_changed')
        if self.authorized(identity['principal'], 'browse') is not True:
            raise PermissionError('capture_source_read_not_authorized')
        return identity

    def runner(self, argv, **kwargs):
        self.current()
        if self.ran or len(argv) < 2 or Path(argv[1]) != self.round_path:
            raise ValueError('one_current_round_invocation_required')
        current_source = self.round_path.read_bytes()
        if preflight(current_source, self.storage_path.read_bytes()) != current_source:
            raise ValueError('round_capture_hook_not_installed')
        self.ran = True
        context_path = self.directory / CONTEXT_FILE
        immutable_json(self.storage, context_path, self.context)
        env = dict(kwargs.get('env', os.environ))
        if ENV in env:
            raise ValueError('capture_context_already_bound')
        env[ENV] = str(context_path)
        # Host's own shared code, not a copied producer; keep existing app imports.
        root = str(Path(__file__).resolve().parents[2])
        env['PYTHONPATH'] = os.pathsep.join(filter(None, (root, env.get('PYTHONPATH'))))
        result = self._runner(argv, **{**kwargs, 'env': env})
        self.completed = result.returncode == 0
        self.current()
        return result

    def captured_sources(self, digest_path):
        # digest_path is the existing U08 ABI only; never read as capture truth.
        if not self.completed:
            raise ValueError('actual_round_completion_required')
        self.current()
        artifact = parse(read_bytes(self.directory / CAPTURE_FILE))
        exact(artifact, ('schema', 'context', 'producer', 'records'))
        if (artifact['schema'] != CAPTURE_SCHEMA or artifact['context'] != self.context
                or artifact['producer'] != {'round_sha256': ROUND_SHA, 'storage_sha256': STORAGE_SHA}):
            raise ValueError('capture_version_or_context_invalid')
        records = artifact['records']
        if not isinstance(records, list) or not records or len(records) > 100:
            raise ValueError('capture_records_missing_or_oversize')
        sources, seen, seen_aids = [], set(), set()
        for record in records:
            exact(record, ('bvid', 'source_event_id', 'text', 'segments', 'provenance'))
            bvid = record['bvid']
            if not isinstance(bvid, str) or not BVID.fullmatch(bvid) or bvid in seen:
                raise ValueError('capture_native_id_invalid')
            seen.add(bvid)
            event = event_id(self.context, bvid)
            if record['source_event_id'] != event:
                raise ValueError('capture_source_event_invalid')
            transcript = text(record['text'], MAX_TEXT)
            segments = record['segments']
            if not isinstance(segments, list) or not segments or len(segments) > 10000:
                raise ValueError('capture_segments_invalid')
            for segment in segments:
                exact(segment, ('text',))
                if not isinstance(segment['text'], str):
                    raise ValueError('capture_segments_invalid')
            if ' '.join(s['text'] for s in segments) != transcript:
                raise ValueError('capture_transcript_mismatch')
            provenance = exact(record['provenance'], ('watch_sha256', 'watch_bytes', 'text_sha256',
                                                    'transformation', 'original_bytes_retained'))
            if (not isinstance(provenance['watch_sha256'], str)
                    or not re.fullmatch('[0-9a-f]{64}', provenance['watch_sha256'])
                    or type(provenance['watch_bytes']) is not int or not 0 < provenance['watch_bytes'] <= MAX_BYTES
                    or provenance['text_sha256'] != digest(transcript.encode('utf-8'))
                    or provenance['original_bytes_retained'] is not False
                    or provenance['transformation'] != 'watch.segments[*].text joined by U+0020; no truncation'):
                raise ValueError('capture_provenance_invalid')
            self.current()
            video = self.api.resolve_video(bvid)
            exact(video, ('content_id', 'bvid', 'aid', 'mid'))
            if (video['content_id'] != 'bilibili:' + bvid or video['bvid'] != bvid
                    or any(type(video[k]) is not int or video[k] <= 0 for k in ('aid', 'mid'))):
                raise ValueError('authenticated_native_video_invalid')
            self.current()
            if video['aid'] in seen_aids:
                raise ValueError('capture_native_video_alias')
            seen_aids.add(video['aid'])
            sources.append({'source_event_id': event, 'video': video,
                            'content': [{'ref': event + ':transcript', 'text': transcript}],
                            'author_evidence': []})
        # Only actual other works in this fully validated batch establish author
        # data. One stable event per authenticated MID receives it; every video
        # retains its own independent content input. No author history lookup.
        by_mid = {}
        for source in sorted(sources, key=lambda s: s['video']['bvid']):
            by_mid.setdefault(source['video']['mid'], []).append(source)
        for works in by_mid.values():
            works[0]['author_evidence'] = [
                {'ref': other['source_event_id'] + ':author-work:transcript',
                 'text': other['content'][0]['text']}
                for other in works[1:]]
        # Resolve all before emitting any. Scope is rechecked even between yields.
        for source in sources:
            self.current()
            yield source


class ScopedAnalysis:
    """Run the concrete U08 adapter under existing native admission and profile."""
    def __init__(self, analysis, native_scope, validate):
        self.inner, self.native_scope, self.validate = analysis, native_scope, validate
        self.session_id = analysis.session_id

    @property
    def last_receipt(self):
        return self.inner.last_receipt

    @last_receipt.setter
    def last_receipt(self, value):
        self.inner.last_receipt = value

    def analyze(self, source):
        with self.native_scope():
            self.validate()
            return self.inner.analyze(source)


def build_scoring_job(services, *, preferences, identity_provider, account_mid,
                      round_path, api, interests_provider, api_host, session_id,
                      gateway_session_key, configured_profile_home,
                      native_execution_scope, confirmed_runtime_lock,
                      artifact_dir, job_id, capture_id, threshold,
                      author_threshold, folder_id, round_runner=subprocess.run):
    """Trusted installed host inputs only; no credential/config/default selection.

    U08 modules must already be installed by normal C0 integration. Missing code
    fails import; this function never loads another worker's worktree or fakes.
    native_execution_scope is the existing host lifecycle/concurrency guard.
    """
    from ui26_preferences import U07BiliGrant
    from ui26_scoring import MimiBiliScoring
    from ui26_rating import HermesRatingAnalysis
    from assisthub_core.preferences import PreferencesClient
    from bili_api import BiliAPI
    if not isinstance(preferences, PreferencesClient) or not isinstance(api, BiliAPI):
        raise ValueError('current_core_preferences_and_authenticated_bili_api_required')
    scope = scope_of(identity_provider())
    text(session_id); text(gateway_session_key)
    home = Path(configured_profile_home)
    if not home.is_absolute() or not callable(native_execution_scope) or type(confirmed_runtime_lock) is not bool:
        raise ValueError('configured_native_profile_and_admission_required')

    def current():
        identity = identity_provider()
        if scope_of(identity) != scope or session_id not in identity.get('allowed_sessions', []):
            raise PermissionError('current_scoring_session_owner_required')
        return identity

    def u07_identity():
        identity = current()
        return {**identity, 'profile': identity['profile_id']}

    class CurrentAPIBinding:
        def read_binding(self, *args, **kwargs):
            source, status = services['connections'].read_binding(*args, **kwargs)
            # Existing shared bind_connection_sources installs these concrete
            # bound BiliAPI methods as capabilities, independently of grants.
            # Require the SAME authenticated API object, never a second client
            # selected from a display name, environment default or model field.
            operations = getattr(source, 'installed_operations', {})
            if any(getattr(operations.get(name), '__self__', None) is not api
                   for name in ('collect', 'follow')):
                raise PermissionError('current_u07_bili_api_binding_mismatch')
            return source, status

    grant = U07BiliGrant(CurrentAPIBinding(), u07_identity, account_mid=account_mid)

    @contextmanager
    def native_scope():
        identity = current()
        # Use native multiplex profile scope + request-profile ContextVar, never
        # the listener's default. The host guard owns admission and release.
        from gateway.platforms.api_server import _api_request_profile
        token = _api_request_profile.set(identity['profile_id'])
        try:
            with api_host._profile_scope(identity['profile_id']):
                from hermes_constants import get_hermes_home
                if Path(get_hermes_home()).resolve() != home.resolve():
                    raise PermissionError('native_configured_profile_home_mismatch')
                with native_execution_scope():
                    yield
        finally:
            _api_request_profile.reset(token)

    def native_row():
        current()
        db = api_host._ensure_session_db()
        row = db.get_session(session_id) if db is not None else None
        if (not isinstance(row, dict) or row.get('source') != 'api_server'
                or row.get('user_id') != scope['principal'] or row.get('profile_name') != scope['profile_id']
                or row.get('session_key') != gateway_session_key):
            raise PermissionError('native_analysis_session_binding_invalid')
        text(row.get('model'))
        return row

    with native_scope():
        row = native_row()
        analysis = HermesRatingAnalysis.from_api_host(api_host, session_id=session_id,
            gateway_session_key=gateway_session_key, session_model=row['model'],
            confirmed_runtime_lock=confirmed_runtime_lock)
    def invocation_gate():
        # The existing admission guard may wait. Recheck current authority only
        # after entry, immediately before U08 can construct/call its native agent.
        # This is no reservation/retry/effect owner and writes no policy state.
        native_row()
        identity = current()
        if grant(identity['principal'], 'browse') is not True:
            raise PermissionError('current_native_analysis_source_grant_required')
        policy = preferences.get(identity['principal'], identity['profile'])
        if policy.get('values', {}).get('auto_collect_follow_enabled') is not True:
            raise PermissionError('current_native_analysis_preference_required')

    scoped = ScopedAnalysis(analysis, native_scope, invocation_gate)
    scoring = MimiBiliScoring(preferences, api, scoped, identity_provider=current,
        interests_provider=interests_provider, authorized=grant, threshold=threshold,
        author_threshold=author_threshold, folder_id=folder_id)
    capture = CaptureRoundPort(round_path=round_path, artifact_dir=artifact_dir,
        job_id=job_id, capture_id=capture_id, identity_provider=current, api=api,
        authorized=grant, runner=round_runner)
    return dict(preferences=preferences, identity_provider=current, authorized=grant,
                round_path=Path(round_path), runner=capture.runner, scoring=scoring,
                captured_sources=capture.captured_sources)


def run_scoring_job(services, *, preferences, identity_provider, account_mid,
                    round_path, scoring_setup):
    """Minimal trusted host entry for the EXISTING U08 job, never another ticker.

    C0 calls this under its already-configured native/Core host; BiliAPI may use
    its existing isolated opener for the later synthetic-content acceptance.
    No CLI credential/profile/model defaults or source discovery are introduced.
    """
    from deploy.mimi_cli.ui26_host import bili_job_factory
    kwargs = bili_job_factory(services, preferences=preferences,
        identity_provider=identity_provider, account_mid=account_mid,
        round_path=round_path, scoring_setup=scoring_setup)
    import bili_job
    return bili_job.main(**kwargs)

"""Trusted browser ingress, backed by the existing Core writer and material registry.

No I/O at import. The host owns this instance, its policy and authenticated identity.
Pending SQL is registered by I0, never migrated on feature mount.
"""
import base64
import binascii
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import uuid
from dataclasses import dataclass
from contextlib import nullcontext
from types import MethodType

from adapters.capability_contracts import MaterialRef


class MaterialsError(ValueError):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def identity_session(identity, session_id):
    if (not isinstance(identity, dict) or identity.get('authenticated') is not True
            or not isinstance(identity.get('principal'), str) or not identity['principal'].strip()
            or not isinstance(identity.get('profile'), str) or not identity['profile'].strip()):
        raise MaterialsError('authenticated_host_identity_required', 401)
    if not isinstance(session_id, str) or session_id not in identity.get('allowed_sessions', []):
        raise MaterialsError('session_forbidden', 403)
    return identity['principal'], identity['profile'], session_id


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', value):
        raise MaterialsError('request_key_required')
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def material_envelope(refs):
    return '\n\n```mimi-materials\n' + _json(refs) + '\n```'


class HermesMessageReader:
    """Concrete adapter to native Hermes session messages, via host JSON transport.

    request(method, path) is configured/authenticated by the host; no browser keys.
    Pages the real oldest-first API, including sessions longer than 500 messages.
    """
    def __init__(self, request):
        self.request = request

    def __call__(self, session_id, message_id):
        from urllib.parse import quote
        offset = 0
        while True:
            result = self.request('GET', '/api/sessions/' + quote(session_id, safe='') +
                '/messages?limit=500&order=oldest&offset=' + str(offset))
            if result.get('session_id') != session_id or not isinstance(result.get('data'), list):
                raise MaterialsError('native_session_identity_changed', 409)
            for message in result['data']:
                if str(message.get('id')) == str(message_id):
                    return message
            if len(result['data']) < 500:
                return None
            offset += len(result['data'])


class AttachmentMaterials:
    def __init__(self, core_host, *, registry_root, allowed_mimes, message_reader=None):
        from .production import MaterialRegistry
        self.host, self.store = core_host, core_host.store
        self.registry_root = Path(registry_root).absolute()
        self.registry_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        from .production import private_root
        private_root(self.registry_root)
        self.allowed_mimes = frozenset(allowed_mimes)
        if not self.allowed_mimes or core_host.material_staging_dir is None:
            raise MaterialsError('material_policy_unconfigured', 503)
        self.max_bytes = core_host.material_max_bytes
        self.message_reader = message_reader
        self._registry_type = MaterialRegistry
        self._lock = threading.RLock()
        self._c1_local = threading.local()

    def _registry(self, principal, profile, mime=None):
        owner = _json([principal, profile])
        root = self.registry_root / hashlib.sha256(owner.encode()).hexdigest()
        root.mkdir(mode=0o700, exist_ok=True)
        from .production import private_root
        private_root(root)
        child = root/('documents' if mime and not mime.startswith(('image/','audio/','video/')) else 'media')
        child.mkdir(mode=0o700, exist_ok=True)
        if mime and not mime.startswith(('image/','audio/','video/')):
            registry = AttachmentDocumentRegistry(root/'documents', owner, self.store)
        else:
            base = self._registry_type(root/'media', owner)
            if type(base) is not MaterialRegistry or base.root != child or base.owner != owner:
                raise MaterialsError('material_registry_factory_mismatch', 503)
            from .production import _MMState, _LegacyDomainState, _UnboundMMState, MMRecoveryGuard
            if (type(base.state) not in (_MMState, _LegacyDomainState, _UnboundMMState) or
                    (type(base.state) is _MMState and type(base.state.guard) is not MMRecoveryGuard)):
                raise MaterialsError('material_registry_factory_mismatch', 503)
            # MM consumers require exact MaterialRegistry type. Install only
            # fixed host methods, retaining its guard and canonical settings.
            registry = base
            registry.store = self.store
            registry.writer_guard = MethodType(_AttachmentRegistryAuthority.writer_guard, registry)
            registry._check_ref_locked = MethodType(_AttachmentRegistryAuthority._check_ref_locked, registry)
            registry.row = MethodType(_attachment_media_row, registry)
            registry._lookup_row = MethodType(_attachment_media_lookup_row, registry)

        with registry.writer_guard():
            with self.store._lock:
                recover_attachment_registry_locked(self.store, registry)
        return registry

    def _row(self, binding, request_key):
        with self.store._lock:
            row = self.store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE '
                'principal=? AND profile=? AND session_id=? AND request_key=?',
                (*binding, request_key)).fetchone()
        if row is None:
            raise MaterialsError('upload_not_found', 404)
        return dict(row)

    def _update(self, binding, request_key, **fields):
        with self.store._lock, self.store.conn:
            self.store.conn.execute('UPDATE ui26_attachment_uploads SET ' +
                ','.join(name+'=?' for name in fields) +
                ' WHERE principal=? AND profile=? AND session_id=? AND request_key=?',
                (*fields.values(), *binding, request_key))

    @staticmethod
    def _receipt(row):
        return dict(session_id=row['session_id'], request_key=row['request_key'],
            status=row['status'], bytes=row['bytes'], error=row['error'],
            message_id=row['message_id'],
            material_ref=json.loads(row['material_ref']) if row['material_ref'] else None)

    def call(self, operation, payload, identity):
        if not isinstance(payload, dict):
            raise MaterialsError('object_required')
        shapes = {
            'policy': {'session_id'}, 'upload': {'session_id','request_key','original_name','declared_mime','content_base64'},
            'lookup': {'session_id','request_key'}, 'cancel': {'session_id','request_key'},
            'original': {'session_id','request_key'}, 'bind': {'session_id','request_keys','message_id'},
            'history': {'session_id','message_id'}, 'library': set(),
        }
        if operation not in shapes or set(payload) != shapes[operation]:
            raise MaterialsError('invalid_material_arguments')
        if operation == 'library':
            if not isinstance(identity, dict) or identity.get('authenticated') is not True:
                raise MaterialsError('authenticated_host_identity_required', 401)
            principal = str(identity.get('principal') or '').strip()
            profile = str(identity.get('profile') or '').strip()
            if not principal or not profile:
                raise MaterialsError('authenticated_host_identity_required', 401)
            allowed = {str(s) for s in (identity.get('allowed_sessions') or ()) if isinstance(s, str) and s.strip()}
            with self._lock, self.store._lock:
                rows = self.store.conn.execute(
                    "SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? "
                    "AND status IN ('registered', 'bound') ORDER BY rowid DESC",
                    (principal, profile),
                ).fetchall()
            items = [self._receipt(dict(row)) for row in rows if dict(row).get('session_id') in allowed]
            return {'attachments': items}
        binding = identity_session(identity, payload['session_id'])
        with self._lock:
            if operation == 'policy':
                return dict(max_bytes=self.max_bytes, allowed_mimes=sorted(self.allowed_mimes))
            if operation == 'upload':
                fence = getattr(self._c1_local, 'fence', None)
                if fence is not None:
                    return self._upload_c1(binding, payload, identity, fence)
                return self._upload(binding, payload)
            if operation == 'bind':
                return self._bind(binding, payload)
            if operation == 'history':
                with self.store._lock:
                    rows = self.store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE '
                        'principal=? AND profile=? AND session_id=? AND message_id=? AND status=? '
                        'ORDER BY request_key', (*binding, str(payload['message_id']), 'bound')).fetchall()
                return {'session_id':binding[2], 'message_id':payload['message_id'],
                        'attachments':[self._receipt(dict(row)) for row in rows]}
            key = _key(payload['request_key'])
            row = self._row(binding, key)
            if operation == 'lookup':
                return self._receipt(row)
            if operation == 'cancel':
                with self.store._lock:
                    return _cancel_attachment_locked(self.store, binding, key)
            if row['status'] not in ('registered', 'bound'):
                raise MaterialsError('original_not_available', 409)
            ref = MaterialRef.from_dict(json.loads(row['material_ref']))
            raw = self._read_original(ref,binding)
            if len(raw) != row['bytes'] or hashlib.sha256(raw).hexdigest() != ref.sha256:
                raise MaterialsError('original_integrity_failed', 409)
            return dict(material_ref=ref.to_dict(), content_base64=base64.b64encode(raw).decode(),
                        bytes=len(raw))

    def upload_c1(self, payload, identity, fence):
        from assisthub_core.ui26_profiles import _RouteFence
        if type(fence) is not _RouteFence or getattr(self._c1_local, 'fence', None) is not None:
            raise MaterialsError('current_c1_fence_required', 403)
        self._c1_local.fence = fence
        try:
            return self.call('upload', payload, identity)
        finally:
            del self._c1_local.fence

    def _upload_c1(self, binding, payload, identity, fence):
        key = _key(payload['request_key'])
        name, mime, encoded = (payload[k] for k in ('original_name', 'declared_mime', 'content_base64'))
        if not isinstance(name, str) or not name.strip() or len(name) > 255 or any(ord(c)<32 or c in '/\\' for c in name):
            raise MaterialsError('invalid_original_name')
        if not isinstance(mime, str) or mime not in self.allowed_mimes:
            raise MaterialsError('material_type_rejected', 415)
        if not isinstance(encoded, str) or len(encoded) > 4*((self.max_bytes+2)//3):
            raise MaterialsError('material_size_limit', 413)
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise MaterialsError('invalid_upload_encoding') from None
        if not raw or len(raw) > self.max_bytes:
            raise MaterialsError('material_size_limit', 413)
        digest = hashlib.sha256(raw).hexdigest()
        source = dict(surface='ui26-attachments', session_id=binding[2], request_key=key)
        ref = MaterialRef(source_ref=source, revision=key, sha256=digest, mime=mime,
            original_name=name, blob_ref='blob:ui26-attachments/'+hashlib.sha256(
                _json([*binding,key,digest]).encode()).hexdigest(),
            fetched_at=datetime.now(timezone.utc).isoformat(), locators=(), kind='original')
        registry = self._registry(*binding[:2], mime)
        staged = 'ui26-'+uuid.uuid4().hex
        stage_fd = os.open(self.host.material_staging_dir, os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        prepared = None
        try:
            fd = os.open(staged, os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW, 0o600, dir_fd=stage_fd)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            prepared = self.store.prepare_original(self.host.material_staging_dir, staged_name=staged,
                declared_mime=mime, original_name=name, source_ref=source, max_bytes=self.max_bytes)
            if (prepared.sha256, prepared.size, prepared.media_type) != (digest, len(raw), mime):
                raise MaterialsError('material_adoption_mismatch', 409)
            submission = AttachmentCommit(binding, key, name, mime, raw, ref, registry)
            with registry.writer_guard():
                return fence.commit_attachment(self.store, identity, binding[2], prepared, submission)
        finally:
            if prepared is not None: prepared.close()
            try: os.unlink(staged, dir_fd=stage_fd)
            except FileNotFoundError: pass
            os.close(stage_fd)

    def _read_original(self, ref, binding):
        # Original access is independent of parser/derived capability. In
        # particular a genuine PNG renamed .pdf or a Core-supported CSV is not
        # made unreadable by the processing registry's extension/type-gap policy.
        # Reuse its actual full-ref owner lookup and controlled no-symlink reader.
        from .intake import _open_controlled
        registry = self._registry(*binding[:2],ref.mime)
        path = registry.resolve(ref)
        with _open_controlled(path,registry.root) as (stream,directory_fd,filename):
            before = os.fstat(stream.fileno())
            if before.st_size > self.max_bytes:
                raise MaterialsError('material_size_limit',413)
            raw = stream.read(self.max_bytes+1)
            after = os.fstat(stream.fileno())
            current = os.stat(filename,dir_fd=directory_fd,follow_symlinks=False)
            fingerprint = lambda item:(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)
            if (len(raw)>self.max_bytes or fingerprint(before)!=fingerprint(after)
                    or fingerprint(after)!=fingerprint(current)
                    or hashlib.sha256(raw).hexdigest()!=ref.sha256):
                raise MaterialsError('original_integrity_failed',409)
            return raw

    def _upload(self, binding, payload):
        key = _key(payload['request_key'])
        name, mime, encoded = (payload[k] for k in ('original_name','declared_mime','content_base64'))
        if (not isinstance(name, str) or not name.strip() or len(name) > 255
                or any(ord(c)<32 or c in '/\\' for c in name)):
            raise MaterialsError('invalid_original_name')
        if not isinstance(mime, str) or mime not in self.allowed_mimes:
            raise MaterialsError('material_type_rejected', 415)
        if not isinstance(encoded, str) or len(encoded) > 4*((self.max_bytes+2)//3):
            raise MaterialsError('material_size_limit', 413)
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise MaterialsError('invalid_upload_encoding') from None
        if not raw or len(raw) > self.max_bytes:
            raise MaterialsError('material_empty' if not raw else 'material_size_limit', 413)
        digest = hashlib.sha256(raw).hexdigest()
        try:
            old = self._row(binding, key)
        except MaterialsError as exc:
            if exc.status != 404:
                raise
            old = None
        if old is not None:
            if (old['original_name'],old['declared_mime'],old['content_sha256']) != (name,mime,digest):
                raise MaterialsError('request_key_conflict', 409)
            if old['status'] in ('registered','bound','cancelled'):
                return self._receipt(old)
        else:
            with self.store._lock, self.store.conn:
                self.store.conn.execute('INSERT INTO ui26_attachment_uploads '
                    '(principal,profile,session_id,request_key,original_name,declared_mime,'
                    'content_sha256,bytes,status) VALUES (?,?,?,?,?,?,?,?,?)',
                    (*binding,key,name,mime,digest,len(raw),'uploading'))
        self._update(binding,key,status='uploading',error=None)
        staged_name = 'ui26-'+uuid.uuid4().hex
        stage_fd = None
        try:
            # The host allocates the name and private root; no browser pathname.
            from assisthub_core.store import material_staging_stat
            configured = material_staging_stat(self.host.material_staging_dir)
            stage_fd = os.open(self.host.material_staging_dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            current = os.fstat(stage_fd)
            if (current.st_dev,current.st_ino) != (configured.st_dev,configured.st_ino):
                raise MaterialsError('material_staging_changed',409)
            fd = os.open(staged_name, os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW, 0o600, dir_fd=stage_fd)
            with os.fdopen(fd,'wb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            source = dict(surface='ui26-attachments', session_id=binding[2], request_key=key)
            adopted = self.host.call('materials', {'operation':'adopt_original','args':dict(
                staged_name=staged_name, declared_mime=mime, original_name=name, source_ref=source)},
                privileged=True)
            if adopted['sha256'] != digest or adopted['bytes'] != len(raw) or adopted['media_type'] != mime:
                raise MaterialsError('material_adoption_mismatch', 409)
            # Like the native school ingress, opaque blob_ref includes source identity.
            # Core's actual content hash remains sha256; identical bytes in distinct
            # sessions must not collide in MaterialRegistry's immutable source binding.
            ref = (MaterialRef.from_dict(json.loads(old['material_ref'])) if old and old['material_ref'] else
                MaterialRef(source_ref=source, revision=key, sha256=adopted['sha256'], mime=mime,
                    original_name=name, blob_ref='blob:ui26-attachments/'+hashlib.sha256(
                        _json([*binding,key,digest]).encode()).hexdigest(),
                    fetched_at=datetime.now(timezone.utc).isoformat(), locators=(), kind='original'))
            self._update(binding,key,material_ref=_json(ref.to_dict()))
            category = mime.split('/')[0] if mime.startswith(('image/','audio/','video/')) else 'document'
            self._registry(*binding[:2], mime).register(ref,raw,category=category)
            self._update(binding,key,status='registered')
        except Exception as exc:
            from assisthub_core.service_host import ServiceRejected
            code = exc.code if isinstance(exc,MaterialsError) else (
                str(exc) if isinstance(exc,(ServiceRejected,ValueError)) else 'material_registration_unavailable')
            self._update(binding,key,status='failed',error=code)
        finally:
            if stage_fd is not None:
                try:
                    os.unlink(staged_name,dir_fd=stage_fd)
                except FileNotFoundError:
                    pass
                finally:
                    os.close(stage_fd)
        return self._receipt(self._row(binding,key))

    def _bind(self, binding, payload):
        keys = payload['request_keys']
        message_id = payload['message_id']
        if (not isinstance(keys,list) or not keys or any(not isinstance(key,str) for key in keys) or len(keys)!=len(set(keys))
                or not isinstance(message_id,(str,int)) or isinstance(message_id,bool) or not str(message_id)):
            raise MaterialsError('invalid_message_binding')
        rows = [self._row(binding,_key(key)) for key in keys]
        if any(row['status'] not in ('registered','bound') or
               row['message_id'] not in (None,str(message_id)) for row in rows):
            raise MaterialsError('material_binding_conflict',409)
        if self.message_reader is None:
            raise MaterialsError('native_message_reader_unconfigured',503)
        message = self.message_reader(binding[2],str(message_id))
        if not message or str(message.get('id')) != str(message_id) or message.get('role') != 'user' or message.get('session_id') != binding[2]:
            raise MaterialsError('native_message_not_confirmed',409)
        content = message.get('content')
        if not isinstance(content,str):
            raise MaterialsError('native_material_reference_missing',409)
        envelopes = re.findall(r'```mimi-materials\n(.*?)\n```', content, re.S)
        refs = [json.loads(row['material_ref']) for row in rows]
        try:
            matched = any(json.loads(envelope) == refs for envelope in envelopes)
        except ValueError:
            matched = False
        if not matched:
            raise MaterialsError('native_material_reference_missing',409)
        with self.store._lock, self.store.conn:
            for key in keys:
                self.store.conn.execute('UPDATE ui26_attachment_uploads SET status=?,message_id=? '
                    'WHERE principal=? AND profile=? AND session_id=? AND request_key=?',
                    ('bound',str(message_id),*binding,key))
        return dict(session_id=binding[2],message_id=str(message_id),
                    attachments=[self._receipt(self._row(binding,key)) for key in keys])



from .production import MaterialRegistry


class DocumentRegistry(MaterialRegistry):
    """Document-only extension of the existing registry's private storage contract.

    Kept in a separate catalogue: the media registry's category allowlist and
    canonical media readers remain untouched. No media processing grant is made.
    """
    def register(self, ref, content, *, category):
        ref.validate()
        if (category != 'document' or ref.mime.startswith(('audio/','video/','image/'))
                or hashlib.sha256(content).hexdigest() != ref.sha256):
            raise ValueError('material_registration_mismatch')
        filename = 'original-'+hashlib.sha256((self.owner+ref.blob_ref).encode()).hexdigest()
        path = self.root/filename
        with self.state.transaction(dict) as rows:
            row = dict(owner=self.owner, material=ref.to_dict(), filename=filename, category='document')
            if ref.blob_ref in rows and rows[ref.blob_ref] != row:
                raise PermissionError('material_binding_changed')
            if path.exists() or path.is_symlink():
                if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != ref.sha256:
                    raise PermissionError('original_changed')
            else:
                fd = os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'wb') as stream:
                    stream.write(content); stream.flush(); os.fsync(stream.fileno())
            rows[ref.blob_ref] = row
        return ref

    def _lookup_row(self, blob_ref):
        from .production import read_json
        rows = read_json(self.state.path)
        row = rows.get(blob_ref)
        if row is None:
            return None
        ref = MaterialRef.from_dict(row['material'])
        filename = 'original-'+hashlib.sha256((self.owner+ref.blob_ref).encode()).hexdigest()
        if (row != dict(owner=self.owner,material=ref.to_dict(),filename=filename,category='document')
                or ref.blob_ref != blob_ref):
            raise PermissionError('material_not_registered')
        return row


class _AttachmentRegistryAuthority:
    def __init__(self, root, owner, store, *, base=None):
        super().__init__(root, owner)
        if base is not None:
            self.state = base.state
            self.canonical_reads = base.canonical_reads
        self.store = store

    def writer_guard(self):
        guard = getattr(self.state, 'guard', None)
        return guard.writer() if guard is not None else nullcontext()

    def _check_ref_locked(self, ref):
        source = ref.source_ref
        try:
            principal, profile = json.loads(self.owner)
            binding = (principal, profile, source['session_id'], source['request_key'])
        except Exception:
            raise PermissionError('material_not_registered') from None
        if source.get('surface') != 'ui26-attachments':
            raise PermissionError('material_not_registered')
        row = self.store.conn.execute('SELECT status,material_ref FROM ui26_attachment_uploads WHERE '
            'principal=? AND profile=? AND session_id=? AND request_key=?', binding).fetchone()
        if row is None or row['status'] not in ('registered', 'bound') or json.loads(row['material_ref']) != ref.to_dict():
            raise PermissionError('material_not_registered')

    def row(self, ref):
        with self.writer_guard():
            with self.store._lock:
                recover_attachment_registry_locked(self.store, self)
                self._check_ref_locked(ref)
                if self.canonical_reads:
                    row = super()._lookup_row(ref.blob_ref)
                    if row is None or row['material'] != ref.to_dict():
                        raise PermissionError('material_not_registered')
                    return row
                return super().row(ref)

    def _lookup_row(self, blob_ref):
        with self.writer_guard():
            with self.store._lock:
                recover_attachment_registry_locked(self.store, self)
                row = super()._lookup_row(blob_ref)
                if row is not None:
                    self._check_ref_locked(MaterialRef.from_dict(row['material']))
                return row


def _attachment_media_lookup_locked(registry, blob_ref):
    row = MaterialRegistry._lookup_row(registry, blob_ref)
    if row is not None:
        registry._check_ref_locked(MaterialRef.from_dict(row['material']))
    return row


def _attachment_media_lookup_row(registry, blob_ref):
    with registry.writer_guard():
        with registry.store._lock:
            recover_attachment_registry_locked(registry.store, registry)
            return _attachment_media_lookup_locked(registry, blob_ref)


def _attachment_media_row(registry, ref):
    from .production import read_json
    with registry.writer_guard():
        with registry.store._lock:
            recover_attachment_registry_locked(registry.store, registry)
            registry._check_ref_locked(ref)
            if registry.canonical_reads:
                row = _attachment_media_lookup_locked(registry, ref.blob_ref)
                if row is None or row['material'] != ref.to_dict():
                    raise PermissionError('material_not_registered')
                return row
            try:
                row = read_json(registry.state.path)[ref.blob_ref]
                filename = row['filename']
                if (row['owner'] != registry.owner or row['material'] != ref.to_dict() or
                        not isinstance(filename, str) or not filename.startswith('original-') or '/' in filename):
                    raise ValueError()
                return row
            except Exception:
                raise PermissionError('material_not_registered') from None


class AttachmentDocumentRegistry(_AttachmentRegistryAuthority, DocumentRegistry):
    pass


@dataclass(frozen=True)
class AttachmentCommit:
    binding: tuple
    key: str
    name: str
    mime: str
    raw: bytes
    ref: MaterialRef
    registry: object


def _remove_journal(path):
    path.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def _register_attachment(registry, ref, content, category):
    if type(registry) is MaterialRegistry:
        return MaterialRegistry.register(registry, ref, content, category=category)
    if type(registry) is AttachmentDocumentRegistry:
        return DocumentRegistry.register(registry, ref, content, category=category)
    raise MaterialsError('invalid_attachment_registry', 403)


def recover_attachment_registry_locked(store, registry):
    from .production import read_json
    for journal in registry.root.glob('.attachment-commit-*.json'):
        data = read_json(journal)
        ref = MaterialRef.from_dict(data['ref'])
        binding = tuple(data['binding'])
        if len(binding) != 3 or registry.owner != _json(list(binding[:2])):
            raise PermissionError('attachment_journal_invalid')
        row = store.conn.execute('SELECT status,material_ref FROM ui26_attachment_uploads WHERE '
            'principal=? AND profile=? AND session_id=? AND request_key=?', (*binding,data['key'])).fetchone()
        committed = row is not None and row['status'] in ('registered','bound') and json.loads(row['material_ref']) == ref.to_dict()
        if committed:
            content = (Path(store.blob_dir)/ref.sha256).read_bytes()
            _register_attachment(registry, ref, content, data['category'])
        else:
            with registry.state.transaction(dict) as rows:
                existing = rows.get(ref.blob_ref)
                if existing and existing.get('material') == ref.to_dict():
                    del rows[ref.blob_ref]
                    (registry.root/existing['filename']).unlink(missing_ok=True)
            if not data['blob_existed'] and store.conn.execute('SELECT 1 FROM blobs WHERE sha256=?', (ref.sha256,)).fetchone() is None:
                (Path(store.blob_dir)/ref.sha256).unlink(missing_ok=True)
                fd = os.open(store.blob_dir, os.O_RDONLY | os.O_DIRECTORY)
                try: os.fsync(fd)
                finally: os.close(fd)
        _remove_journal(journal)


def commit_attachment_locked(store, prepared, submission):
    from assisthub_core.store import PreparedOriginal
    from .production import atomic_json
    if (type(prepared) is not PreparedOriginal or prepared.store is not store or
            type(submission) is not AttachmentCommit or
            type(submission.registry) not in (MaterialRegistry, AttachmentDocumentRegistry) or
            submission.registry.store is not store or submission.registry.owner != _json(list(submission.binding[:2]))):
        raise MaterialsError('invalid_attachment_commit', 403)
    ref = submission.ref
    ref.validate()
    if (ref.sha256 != prepared.sha256 or ref.mime != prepared.media_type or
            len(submission.raw) != prepared.size or hashlib.sha256(submission.raw).hexdigest() != prepared.sha256 or
            ref.source_ref != dict(surface='ui26-attachments', session_id=submission.binding[2], request_key=submission.key)):
        raise MaterialsError('material_adoption_mismatch', 409)
    recover_attachment_registry_locked(store, submission.registry)
    prior = store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? '
        'AND session_id=? AND request_key=?', (*submission.binding, submission.key)).fetchone()
    if prior:
        if (prior['original_name'],prior['declared_mime'],prior['content_sha256']) != (submission.name,submission.mime,prepared.sha256):
            raise MaterialsError('request_key_conflict', 409)
        if prior['status'] in ('registered','bound','cancelled'):
            return AttachmentMaterials._receipt(dict(prior))
        raise MaterialsError('upload_state_conflict', 409)
    category = submission.mime.split('/')[0] if submission.mime.startswith(('image/','audio/','video/')) else 'document'
    journal = submission.registry.root/('.attachment-commit-'+hashlib.sha256(_json([*submission.binding,submission.key]).encode()).hexdigest()+'.json')
    atomic_json(journal, dict(binding=list(submission.binding),key=submission.key,ref=ref.to_dict(),category=category,
        blob_existed=(Path(store.blob_dir)/prepared.sha256).exists()))
    try:
        store.conn.execute('BEGIN IMMEDIATE')
        store._publish_prepared_locked(prepared)
        _register_attachment(submission.registry, ref, submission.raw, category)
        store.conn.execute('INSERT INTO ui26_attachment_uploads '
            '(principal,profile,session_id,request_key,original_name,declared_mime,content_sha256,bytes,status,material_ref) '
            'VALUES (?,?,?,?,?,?,?,?,?,?)', (*submission.binding,submission.key,submission.name,submission.mime,
            prepared.sha256,prepared.size,'registered',_json(ref.to_dict())))
        store.conn.execute('COMMIT')
    except BaseException:
        if store.conn.in_transaction: store.conn.execute('ROLLBACK')
        recover_attachment_registry_locked(store, submission.registry)
        raise
    _remove_journal(journal)
    row = store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? '
        'AND session_id=? AND request_key=?', (*submission.binding,submission.key)).fetchone()
    return AttachmentMaterials._receipt(dict(row))


def _finance_consumed_locked(store, binding, key, row, *, customer_id=None, request_key=None, pages=None):
    """Only an exact verified immutable finance receipt retains a draft source.

    This is provenance, not permission to use or recover any authorization.
    Caller owns Store lock and an explicit SQL transaction.
    """
    if not row['material_ref'] or row['declared_mime'] != 'application/pdf': return False
    ref = json.loads(row['material_ref'])
    if (ref.get('source_ref') != dict(surface='ui26-attachments',session_id=binding[2],request_key=key)
            or ref.get('sha256') != row['content_sha256']): return False
    from assisthub_core.enterprise_finance.repository import SQLiteRepository
    for saved in store.conn.execute('SELECT customer,request_key,intent_json,document_id FROM '
            'finance_initial_import_receipts WHERE principal=? AND profile=?',binding[:2]).fetchall():
        customer, request, encoded, document = saved
        if customer_id is not None and customer != customer_id: continue
        if request_key is not None and request != request_key: continue
        intent = json.loads(encoded)
        if pages is not None and intent.get('pages') != list(pages): continue
        if intent.get('upload_key') != key or intent.get('material') != ref: continue
        stable = json.dumps([customer,*binding[:2],ref],sort_keys=True,separators=(',',':'))
        expected = customer+':upload-'+hashlib.sha256(stable.encode()).hexdigest()[:32]
        if document != expected: raise MaterialsError('finance_receipt_conflict',409)
        receipt = SQLiteRepository(store,caller_owned=True).lookup_initial_import(
            (customer,*binding[:2],request),encoded,document)
        if receipt is not None: return True
    return False


def accepted_finance_metadata(materials, binding, key, customer, *, request_key=None, pages=None):
    """Verify durable SQL provenance only; do not read original bytes or grant access."""
    if not isinstance(customer,str) or not customer: raise PermissionError('finance_source_required')
    store=materials.store
    with store._lock:
        owns_transaction = not store.conn.in_transaction
        if owns_transaction: store.conn.execute('BEGIN')
        try:
            found=store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? '
                'AND session_id=? AND request_key=?',(*binding,key)).fetchone()
            if found is None: raise PermissionError('finance_source_required')
            row=dict(found)
            if row['status'] not in ('registered','bound','cancelled') or not _finance_consumed_locked(
                    store,binding,key,row,customer_id=customer,request_key=request_key,pages=pages):
                raise PermissionError('finance_source_required')
            ref=MaterialRef.from_dict(json.loads(row['material_ref'])); ref.validate()
            blob=store.conn.execute('SELECT media_type,bytes FROM blobs WHERE sha256=?',(ref.sha256,)).fetchone()
            if blob is None or blob[0]!='application/pdf' or blob[1]!=row['bytes']:
                raise PermissionError('finance_source_required')
            if owns_transaction: store.conn.execute('COMMIT')
        except BaseException:
            if owns_transaction: store.conn.execute('ROLLBACK')
            raise
    return row


def accepted_finance_source(materials, binding, key, customer, *, request_key=None, pages=None):
    """Read verified bytes only from an already-authorized host read action."""
    row=accepted_finance_metadata(materials,binding,key,customer,request_key=request_key,pages=pages)
    store=materials.store
    ref=MaterialRef.from_dict(json.loads(row['material_ref'])); ref.validate()
    blob_path=Path(store.blob_dir)/ref.sha256
    fd=os.open(blob_path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode): raise PermissionError('finance_source_required')
        digest=hashlib.sha256(); count=0
        while True:
            part=os.read(fd,1024*1024)
            if not part: break
            count+=len(part)
            if count>row['bytes']: raise PermissionError('finance_source_required')
            digest.update(part)
        after=os.fstat(fd); named=os.stat(blob_path,follow_symlinks=False)
        fp=lambda item:(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)
        if fp(before)!=fp(after) or fp(after)!=fp(named) or count!=row['bytes'] or digest.hexdigest()!=ref.sha256:
            raise PermissionError('finance_source_required')
    finally: os.close(fd)
    owner=_json(list(binding[:2]))
    root=materials.registry_root/hashlib.sha256(owner.encode()).hexdigest()/'documents'
    registry=DocumentRegistry(root,owner)
    if registry.row(ref)['material']!=ref.to_dict(): raise PermissionError('finance_source_required')
    from .intake import _open_controlled, _IntakeError
    try:
        with _open_controlled(registry.resolve(ref),registry.root) as (stream,directory,filename):
            before=os.fstat(stream.fileno()); raw=stream.read(materials.max_bytes+1); after=os.fstat(stream.fileno())
            current=os.stat(filename,dir_fd=directory,follow_symlinks=False)
            fingerprint=lambda item:(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)
            if (fingerprint(before)!=fingerprint(after) or fingerprint(after)!=fingerprint(current) or
                    len(raw)!=row['bytes'] or hashlib.sha256(raw).hexdigest()!=ref.sha256):
                raise PermissionError('finance_source_required')
    except _IntakeError as exc:
        raise PermissionError('finance_source_required') from exc
    return row,registry,raw


def _cancel_attachment_locked(store, binding, key):
    store.conn.execute('BEGIN IMMEDIATE')
    try:
        found=store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? '
            'AND session_id=? AND request_key=?',(*binding,key)).fetchone()
        if found is None: raise MaterialsError('upload_not_found',404)
        row=dict(found)
        if row['status']=='bound': raise MaterialsError('sent_material_retained',409)
        retained = row['status']=='registered' and _finance_consumed_locked(store,binding,key,row)
        if not retained:
            store.conn.execute('UPDATE ui26_attachment_uploads SET status=?,error=NULL WHERE principal=? '
                'AND profile=? AND session_id=? AND request_key=?',('cancelled',*binding,key))
            row['status']='cancelled'; row['error']=None
        store.conn.execute('COMMIT')
    except BaseException:
        store.conn.execute('ROLLBACK'); raise
    result=AttachmentMaterials._receipt(row)
    # A draft cancel remains a cancel to the composer, while a separately
    # accepted consumer's durable source stays registered for reauthorization.
    if retained: result['status']='cancelled'
    return result


@dataclass(frozen=True)
class MaterialsEffect:
    binding: tuple
    operation: str
    key: str = ''
    message_id: str = ''
    keys: tuple = ()
    message_content: str = ''
    original: object = None
    policy: object = None


def materials_effect_locked(store, effect):
    """Fixed SQL operations only; caller already owns and checked C1 fence."""
    binding, op = effect.binding, effect.operation
    if op == 'policy': return dict(effect.policy)
    def get(key):
        row = store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? '
            'AND session_id=? AND request_key=?', (*binding,key)).fetchone()
        if row is None: raise MaterialsError('upload_not_found',404)
        return dict(row)
    if op == 'history':
        rows = store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? '
            'AND session_id=? AND message_id=? AND status=? ORDER BY request_key',
            (*binding,effect.message_id,'bound')).fetchall()
        return dict(session_id=binding[2],message_id=effect.message_id,
                    attachments=[AttachmentMaterials._receipt(dict(row)) for row in rows])
    if op == 'lookup': return AttachmentMaterials._receipt(get(effect.key))
    if op == 'original':
        row = get(effect.key)
        if row['status'] not in ('registered','bound') or not row['material_ref']:
            raise MaterialsError('original_not_available',409)
        value = effect.original
        try:
            raw = base64.b64decode(value['content_base64'],validate=True)
            valid = (value['material_ref'] == json.loads(row['material_ref']) and
                     value['bytes'] == row['bytes'] == len(raw) and
                     hashlib.sha256(raw).hexdigest() == row['content_sha256'])
        except (KeyError,TypeError,ValueError,binascii.Error):
            valid = False
        if not valid: raise MaterialsError('original_integrity_failed',409)
        return value
    if op == 'cancel': return _cancel_attachment_locked(store,binding,effect.key)
    if op == 'bind':
        rows = [get(key) for key in effect.keys]
        if any(row['status'] not in ('registered','bound') or row['message_id'] not in (None,effect.message_id) for row in rows):
            raise MaterialsError('material_binding_conflict',409)
        refs = [json.loads(row['material_ref']) for row in rows]
        try:
            matched = any(json.loads(value) == refs for value in re.findall(r'```mimi-materials\n(.*?)\n```', effect.message_content, re.S))
        except ValueError: matched = False
        if not matched: raise MaterialsError('native_material_reference_missing',409)
        store.conn.execute('BEGIN IMMEDIATE')
        try:
            for key in effect.keys:
                store.conn.execute('UPDATE ui26_attachment_uploads SET status=?,message_id=? WHERE '
                    'principal=? AND profile=? AND session_id=? AND request_key=?',('bound',effect.message_id,*binding,key))
            store.conn.execute('COMMIT')
        except BaseException:
            store.conn.execute('ROLLBACK'); raise
        return dict(session_id=binding[2],message_id=effect.message_id,
                    attachments=[AttachmentMaterials._receipt(get(key)) for key in effect.keys])
    raise MaterialsError('invalid_material_arguments')


class C1MaterialsHost:
    """App-facing fixed attachment operations bound to current C1 authority."""
    def __init__(self, ownership, materials):
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        if type(ownership) is not C1NativeSessionOwnership or type(materials) is not AttachmentMaterials or ownership.store is not materials.store:
            raise ValueError('current_c1_materials_required')
        self.ownership, self.materials, self.store = ownership, materials, materials.store
        self.closed = False
        self._lock = threading.RLock()

    def __getattr__(self, name):
        return getattr(self.materials,name)

    def call(self, operation, payload, identity):
        if operation == 'library':
            if not isinstance(payload, dict) or payload:
                raise MaterialsError('invalid_material_arguments')
            with self._lock:
                if self.closed:
                    raise MaterialsError('materials_host_unavailable', 503)
            return self.materials.call('library', payload, identity)
        shapes = {'policy':{'session_id'},'upload':{'session_id','request_key','original_name','declared_mime','content_base64'},
            'lookup':{'session_id','request_key'},'original':{'session_id','request_key'},
            'cancel':{'session_id','request_key'},'history':{'session_id','message_id'},
            'bind':{'session_id','request_keys','message_id'}}
        if not isinstance(payload,dict) or operation not in shapes or set(payload)!=shapes[operation]:
            raise MaterialsError('invalid_material_arguments')
        binding = identity_session(identity,payload['session_id'])
        with self._lock:
            if self.closed: raise MaterialsError('materials_host_unavailable',503)
            fence = self.ownership.profiles.capture_authority(identity,binding[2])
            if operation == 'upload':
                return self.materials.upload_c1(payload,identity,fence)
            key = _key(payload['request_key']) if operation in ('lookup','original','cancel') else ''
            original = self.materials.call('original',payload,identity) if operation == 'original' else None
            keys = (); content = ''; mid = ''
            if operation in ('bind','history'):
                mid = payload['message_id']
                if not isinstance(mid,(str,int)) or isinstance(mid,bool) or not str(mid):
                    raise MaterialsError('invalid_message_binding')
                mid = str(mid)
            if operation == 'bind':
                items = payload['request_keys']
                if (not isinstance(items,list) or not items or any(not isinstance(item,str) for item in items)
                        or len(set(items))!=len(items)):
                    raise MaterialsError('invalid_message_binding')
                keys = tuple(_key(item) for item in items)
                if self.materials.message_reader is None: raise MaterialsError('native_message_reader_unconfigured',503)
                message = self.materials.message_reader(binding[2],mid)
                if not message or str(message.get('id'))!=mid or message.get('role')!='user' or message.get('session_id')!=binding[2]:
                    raise MaterialsError('native_message_not_confirmed',409)
                content = message.get('content')
                if not isinstance(content,str): raise MaterialsError('native_material_reference_missing',409)
            effect = MaterialsEffect(binding,operation,key,mid,keys,content,original,
                dict(max_bytes=self.materials.max_bytes,allowed_mimes=sorted(self.materials.allowed_mimes)))
            return fence.commit_materials_effect(self.store,identity,binding[2],effect)

    def close(self):
        with self._lock: self.closed = True


def mount_c1_materials(app, *, ownership, materials):
    if app.services.get('attachments') is not materials:
        raise ValueError('existing_attachment_service_required')
    from deploy.mimi_cli.native_import_approval import NativeImportApprovalPort
    port = app.services.get('enterprise.finance_import_port')
    if port is not None and (type(port) is not NativeImportApprovalPort or
            port.materials is not materials or port.materials.store is not ownership.store):
        raise ValueError('same_store_finance_materials_required')
    host = C1MaterialsHost(ownership,materials)
    if port is not None: port.materials = host
    app.services['attachments'] = host
    class Mount:
        def close(self):
            host.close()
            if port is not None and port.materials is host: port.materials = materials
            if app.services.get('attachments') is host:
                app.services['attachments'] = materials
    return Mount()


class ShareIntakeMaterials:
    """Use the real ShareIntake/LinkHost, scoped to a trusted test ingress.

    bindings maps (principal, profile, session_id) to an existing service channel.
    Its normal delivery behavior is preserved: C0 must supply an isolated service
    with test senders before invoking create/apply/dismiss in acceptance.
    """
    def __init__(self, service, *, bindings):
        self.service, self.bindings = service, dict(bindings)
        if len(set(self.bindings.values())) != len(self.bindings):
            raise MaterialsError('link_channel_binding_must_be_unique',503)

    def call(self, operation, payload, identity):
        shapes = {'create':{'session_id','text','requested_outputs'},
                  'apply':{'session_id','snapshot_id','proposal_set_hash','proposal_ids'},
                  'dismiss':{'session_id','snapshot_id','proposal_set_hash'}}
        if operation not in shapes or not isinstance(payload,dict) or set(payload)!=shapes[operation]:
            raise MaterialsError('invalid_link_arguments')
        binding = identity_session(identity,payload['session_id'])
        channel = self.bindings.get(binding)
        if channel is None:
            raise MaterialsError('link_ingress_unconfigured',503)
        if operation == 'create':
            text, outputs = payload['text'], payload['requested_outputs']
            allowed = {'document','transcript','summary','translation','ocr','evidence','frames'}
            if (not isinstance(text,str) or not 0<len(text)<=16384 or not isinstance(outputs,list)
                    or any(not isinstance(x,str) or x not in allowed for x in outputs)
                    or len(outputs)!=len(set(outputs))):
                raise MaterialsError('invalid_link_arguments')
            # No second fetcher, downloader, proposal engine or delivery retry.
            # The trusted binding, not browser display identity, scopes the receipt.
            return dict(self.service.create(text,channel,requested_outputs=outputs),session_id=binding[2])
        snapshot = payload['snapshot_id']
        if not isinstance(snapshot,str) or not re.fullmatch(r'si_[A-Za-z0-9_-]+',snapshot):
            raise MaterialsError('invalid_snapshot_id')
        from adapters.share_intake.cache import SnapshotMissing
        try:
            meta = self.service.store.read_json(snapshot,'meta.json')
        except (FileNotFoundError,ValueError,SnapshotMissing):
            raise MaterialsError('snapshot_unavailable',404) from None
        if meta.get('channel') != channel:
            raise MaterialsError('snapshot_forbidden',403)
        if operation == 'apply':
            ids = payload['proposal_ids']
            if ids is not None and (not isinstance(ids,list) or any(not isinstance(x,str) for x in ids)):
                raise MaterialsError('invalid_proposal_ids')
            return dict(self.service.apply(snapshot,payload['proposal_set_hash'],ids),session_id=binding[2])
        return dict(self.service.dismiss(snapshot,payload['proposal_set_hash']),session_id=binding[2])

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
import threading
import uuid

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

    def _registry(self, principal, profile, mime=None):
        owner = _json([principal, profile])
        root = self.registry_root / hashlib.sha256(owner.encode()).hexdigest()
        root.mkdir(mode=0o700, exist_ok=True)
        from .production import private_root
        private_root(root)
        child = root/('documents' if mime and not mime.startswith(('image/','audio/','video/')) else 'media')
        child.mkdir(mode=0o700, exist_ok=True)
        if mime and not mime.startswith(('image/','audio/','video/')):
            return DocumentRegistry(root/'documents', owner)
        return self._registry_type(root/'media', owner)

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
            'history': {'session_id','message_id'},
        }
        if operation not in shapes or set(payload) != shapes[operation]:
            raise MaterialsError('invalid_material_arguments')
        binding = identity_session(identity, payload['session_id'])
        with self._lock:
            if operation == 'policy':
                return dict(max_bytes=self.max_bytes, allowed_mimes=sorted(self.allowed_mimes))
            if operation == 'upload':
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
                if row['status'] == 'bound':
                    raise MaterialsError('sent_material_retained', 409)
                self._update(binding, key, status='cancelled', error=None)
                return self._receipt(self._row(binding, key))
            if row['status'] not in ('registered', 'bound'):
                raise MaterialsError('original_not_available', 409)
            ref = MaterialRef.from_dict(json.loads(row['material_ref']))
            raw = self._read_original(ref,binding)
            if len(raw) != row['bytes'] or hashlib.sha256(raw).hexdigest() != ref.sha256:
                raise MaterialsError('original_integrity_failed', 409)
            return dict(material_ref=ref.to_dict(), content_base64=base64.b64encode(raw).decode(),
                        bytes=len(raw))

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

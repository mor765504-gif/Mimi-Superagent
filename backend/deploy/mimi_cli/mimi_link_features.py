"""Mimi composition for the existing bounded link-intake pipeline.

This is a host-only factory: authority, Core and owned retention are injected.
It does not mount an HTTP route, synthesize UI delivery, or grant a session.
"""
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.generic_html import GenericHTMLProvider
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry


def build_link_intake(*, stage_root, core, retention, binding, provider_factory,
                      fake_ip_range=None, deadline=None, clock=None, max_bytes=100*1024*1024):
    """Build one scoped intake; caller retains its current authority and lifecycle.

    provider_factory(fetcher, locators) returns the existing platform registry.
    The generic leaf is a last resort and never replaces an existing provider.
    This factory doesn't resolve a browser-provided identity or start work.
    """
    if not callable(provider_factory):
        raise ValueError('platform_provider_factory_required')
    fetcher = SecureFetcher(stage_root, fake_ip_range=fake_ip_range, deadline=deadline,
                            clock=clock, max_bytes=max_bytes)
    locators = EphemeralLocators(binding, clock=clock)
    platforms = provider_factory(fetcher, locators)
    if not isinstance(platforms, ProviderRegistry) or 'generic_html' in platforms.providers:
        raise ValueError('existing_platform_registry_required')
    entries = dict(platforms.providers)
    class GenericFallback(GenericHTMLProvider):
        def can_handle(self, url):
            # Do not reinterpret a platform refusal as a generic success.
            try:
                if any(provider.can_handle(url) is True for provider in platforms.providers.values()):
                    return False
            except Exception:
                return False
            return super().can_handle(url)
    entries['generic_html'] = GenericFallback(locators, clock=clock)
    return LinkIntakeService(ProviderRegistry(entries), fetcher, core, retention, binding,
                             locators, clock=clock)


class LocalLinkFeatures:
    """Durable local preview for a currently-owned C1 session.

    The trusted host supplies a per-request LinkIntakeService and the already
    mounted AttachmentMaterials. This component never creates a chat sender.
    Unknown interrupted operations are not repeated automatically.
    """
    def __init__(self, *, ownership, materials, intake_for):
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        from adapters.multimodal.ui26_materials import AttachmentMaterials
        import threading
        if type(ownership) is not C1NativeSessionOwnership or not isinstance(materials, AttachmentMaterials) or not callable(intake_for):
            raise ValueError('current_c1_link_ports_required')
        self.ownership, self.materials, self.intake_for = ownership, materials, intake_for
        self.lock = threading.RLock()
        self.closed = False
        db = ownership.stores[ownership.scope]
        def setup(conn):
            conn.execute('CREATE TABLE IF NOT EXISTS mimi_local_links ('
                'principal TEXT NOT NULL, profile TEXT NOT NULL, session_id TEXT NOT NULL, '
                'request_key TEXT NOT NULL, generation INTEGER NOT NULL, intent TEXT NOT NULL, '
                'state TEXT NOT NULL, receipt TEXT, PRIMARY KEY(principal,profile,session_id,request_key))')
        db._execute_write(setup)

    def _db(self, identity):
        return self.ownership._store(identity)[0]

    def _access(self, identity, sid, generation=None):
        return self.ownership.hold(identity, sid, generation)

    @staticmethod
    def _json(value):
        import json
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

    def _read(self, identity, sid, key):
        db = self._db(identity)
        with self._access(identity, sid):
            rows = db._read_all('SELECT * FROM mimi_local_links WHERE principal=? AND profile=? AND session_id=? AND request_key=?',
                                (identity['principal'], identity['profile'], sid, key))
            if not rows:
                return None
            row = dict(rows[0])
            self.ownership.validate_locked(sid, row['generation'])
            return row

    def _save(self, identity, sid, key, generation, state, receipt):
        db = self._db(identity)
        with self._access(identity, sid, generation):
            db._execute_write(lambda c: c.execute(
                'UPDATE mimi_local_links SET state=?,receipt=? WHERE principal=? AND profile=? AND session_id=? AND request_key=? AND generation=?',
                (state, self._json(receipt), identity['principal'], identity['profile'], sid, key, generation)))

    def call(self, operation, payload, identity):
        import base64
        import hashlib
        import json
        from adapters.multimodal.ui26_materials import identity_session, _key, MaterialsError
        if not isinstance(payload, dict) or operation not in ('create', 'apply', 'dismiss', 'lookup'):
            raise MaterialsError('invalid_link_arguments')
        allowed = {'create': {'session_id','request_key','text','requested_outputs'},
                   'lookup': {'session_id','request_key'},
                   'apply': {'session_id','request_key'}, 'dismiss': {'session_id','request_key'}}
        if set(payload) != allowed[operation]:
            raise MaterialsError('invalid_link_arguments')
        sid = payload['session_id']; identity_session(identity, sid)
        key = _key(payload['request_key'])
        with self.lock:
            if self.closed:
                raise MaterialsError('link_ingress_closed', 503)
            row = self._read(identity, sid, key)
            if operation == 'create' and row:
                incoming = self._json(dict(text=payload['text'], requested_outputs=payload['requested_outputs']))
                if row['intent'] != incoming:
                    raise MaterialsError('request_key_conflict', 409)
            if row and row['state'] == 'adopting' and row['receipt']:
                receipt = json.loads(row['receipt'])
                try:
                    found = self.materials.call('lookup', dict(session_id=sid,
                        request_key=receipt['upload_request_key']), identity)
                except MaterialsError as exc:
                    if exc.status != 404: raise
                    found = None
                if found and found.get('status') in ('registered', 'bound') and found.get('material_ref'):
                    receipt['material_ref'] = found['material_ref']
                    self._save(identity, sid, key, row['generation'], 'preview', receipt)
                    row = self._read(identity, sid, key)
                else:
                    return dict(session_id=sid, request_key=key, status='unknown')
            if operation != 'create':
                if row is None: raise MaterialsError('link_not_found', 404)
                if not row['receipt']:
                    return dict(session_id=sid, request_key=key, status='unknown')
                receipt = json.loads(row['receipt'])
                if operation != 'lookup':
                    if row['state'] not in ('preview', 'applied' if operation == 'apply' else 'dismissed'):
                        raise MaterialsError('link_state_conflict', 409)
                    state = 'applied' if operation == 'apply' else 'dismissed'
                    receipt['status'] = state
                    self._save(identity, sid, key, row['generation'], state, receipt)
                return receipt
            if (not isinstance(payload['text'], str) or not payload['text'].strip() or len(payload['text']) > 16384
                    or payload['requested_outputs'] != []):
                raise MaterialsError('invalid_link_arguments')
            intent = self._json(dict(text=payload['text'], requested_outputs=payload['requested_outputs']))
            if row:
                if row['intent'] != intent: raise MaterialsError('request_key_conflict', 409)
                if row['receipt']: return json.loads(row['receipt'])
                # Do not dispatch an uncertain acquisition twice.
                return dict(session_id=sid, request_key=key, status='unknown')
            generation = self.ownership.generation(identity, sid)
            db = self._db(identity)
            with self._access(identity, sid, generation):
                db._execute_write(lambda c: c.execute('INSERT INTO mimi_local_links VALUES (?,?,?,?,?,?,?,?)',
                    (identity['principal'],identity['profile'],sid,key,generation,intent,'pending',None)))
            intake = self.intake_for(identity, sid, key)
            resolved = intake.resolve(payload['text'])
            if resolved.status != 'ok':
                receipt = dict(session_id=sid,request_key=key,status=resolved.status,reason=resolved.reason)
                self._save(identity,sid,key,generation,'failed',receipt); return receipt
            fetched = intake.fetch(resolved.result, [resolved.result.candidates[0].candidate_id])[0]
            if fetched.status != 'ok':
                receipt = dict(session_id=sid,request_key=key,status=fetched.status,reason=fetched.reason)
                self._save(identity,sid,key,generation,'failed',receipt); return receipt
            stage = intake._staged[fetched.result]['stage']
            candidate = intake._staged[fetched.result]['candidate']
            try:
                intake.fetcher.verify(stage)
                import os
                root_fd = intake.fetcher._root_fd()
                try:
                    fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root_fd)
                    with os.fdopen(fd, 'rb') as stream:
                        raw = stream.read(self.materials.max_bytes + 1)
                finally:
                    os.close(root_fd)
                if len(raw) > self.materials.max_bytes:
                    raise MaterialsError('material_size_limit', 413)
                intake.fetcher.verify(stage)
                if len(raw) != stage.bytes or hashlib.sha256(raw).hexdigest() != stage.sha256:
                    raise ValueError('link_stage_changed')
                upload_key = 'link-' + hashlib.sha256(key.encode()).hexdigest()
                # Local preview is inert text; original HTML is never embedded.
                from html.parser import HTMLParser
                class Text(HTMLParser):
                    def __init__(self): super().__init__(); self.parts=[]; self.hidden=0
                    def handle_starttag(self, tag, attrs):
                        if tag in ('script','style','noscript'): self.hidden += 1
                    def handle_endtag(self, tag):
                        if tag in ('script','style','noscript') and self.hidden: self.hidden -= 1
                    def handle_data(self, data):
                        if not self.hidden: self.parts.append(data)
                parser = Text()
                if candidate.mime == 'text/html': parser.feed(raw[:262144].decode('utf-8','replace'))
                preview = ' '.join(' '.join(parser.parts).split())[:4000]
                receipt = dict(session_id=sid,request_key=key,status='preview',delivery='local',
                    source_url=resolved.result.canonical_url,preview=preview,material_ref=None,
                    upload_request_key=upload_key,filename=candidate.original_name or 'link-original')
                self._save(identity,sid,key,generation,'adopting',receipt)
                fence = self.ownership.profiles.capture_authority(identity, sid)
                if fence._route[2] != generation:
                    raise PermissionError('c1_generation_changed')
                uploaded = self.materials.upload_c1(dict(session_id=sid,request_key=upload_key,
                    original_name=candidate.original_name or 'link-original',declared_mime=candidate.mime,
                    content_base64=base64.b64encode(raw).decode('ascii')), identity, fence)
                with self._access(identity, sid, generation):
                    pass
                if uploaded['status'] != 'registered':
                    raise MaterialsError(uploaded.get('error') or 'link_adoption_failed', 503)
                receipt['material_ref'] = uploaded['material_ref']
                self._save(identity,sid,key,generation,'preview',receipt)
                return receipt
            finally:
                intake.discard_unadopted(fetched.result)


class _LocalLinkAuthority:
    """Bound to the host's current C1 session, never a browser-supplied grant."""
    def __init__(self, ownership, identity, sid, generation, binding):
        self.ownership, self.identity, self.sid = ownership, dict(identity), sid
        self.generation, self.binding = generation, binding

    def authorize(self, selector, *, owner, task, resource, action):
        if (selector, owner, task) != (self.binding.selector, self.binding.owner, self.binding.task):
            return False
        if action not in ('resolve', 'fetch') or not isinstance(resource, dict):
            return False
        try:
            return self.ownership.generation(self.identity, self.sid) == self.generation
        except Exception:
            return False


class LocalLinkMount:
    """Owns only the service registration; caller retains its Core and roots."""
    def __init__(self, app, service):
        self.app, self.service = app, service

    def close(self):
        with self.service.lock:
            self.service.closed = True
            if self.app.services.get('attachment_links') is self.service:
                del self.app.services['attachment_links']


def mount_local_links(app, *, ownership, materials, stage_root, retention_root,
                      existing_records=None, fake_ip_range=None, deadline=None, clock=None):
    """Mount real C1/attachment and all existing platform providers on an App.

    Roots and Core are caller owned. Routes must already be registered by the
    attachment feature. close() waits for in-flight calls and removes only this
    service; it never closes the caller's Store or deletes persistent receipts.
    """
    from adapters.link_intake.retention import HostBinding, Retention
    from adapters.share_intake.link_host import provider_registry
    import hashlib
    import json
    import os
    from pathlib import Path
    from adapters.link_intake.fetch import private_root
    if app.services.get('attachment_links') is not None:
        raise ValueError('link_ingress_already_mounted')
    if getattr(app.services.get('attachments'), 'materials', app.services.get('attachments')) is not materials or materials.store is not ownership.store:
        raise ValueError('same_store_attachment_mount_required')
    expected = {('POST', '/api/features/attachments/links/'+name) for name in ('create','apply','dismiss','lookup')}
    if not expected.issubset({(method,path) for method,path,*_ in app.routes}):
        raise ValueError('attachment_routes_required')
    stage_root = Path(stage_root).absolute()
    stage_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(private_root(stage_root))
    def intake_for(identity, sid, key):
        generation = ownership.generation(identity, sid)
        scope = json.dumps([identity['principal'],identity['profile'],sid,key],separators=(',',':'))
        digest = hashlib.sha256(scope.encode()).hexdigest()
        binding = HostBinding('local:'+digest, 'link:'+digest, 'c1:'+digest)
        authority = _LocalLinkAuthority(ownership, identity, sid, generation, binding)
        retention = Retention(retention_root, authority, existing_records=existing_records)
        return build_link_intake(stage_root=stage_root, core=materials.host, retention=retention,
            binding=binding, provider_factory=provider_registry, fake_ip_range=fake_ip_range,
            deadline=deadline, clock=clock, max_bytes=materials.max_bytes)
    service = LocalLinkFeatures(ownership=ownership, materials=materials, intake_for=intake_for)
    app.services['attachment_links'] = service
    return LocalLinkMount(app, service)

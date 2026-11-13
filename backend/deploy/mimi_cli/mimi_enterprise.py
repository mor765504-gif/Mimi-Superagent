"""Owned context lifecycle over the existing Core and native session store."""
import os
from pathlib import Path
import stat
import uuid
import hashlib
import re
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .mimi_enterprise_source import MimiTurnVerifier


class MimiEnterprise:
    def __init__(self, state_root, principal, profile, account):
        root = Path(state_root).expanduser().resolve(strict=True)
        info = root.stat()
        if not root.is_dir() or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError('private_owned_state_root_required')
        if any(type(x) is not str or not x or x != x.strip() for x in (principal, profile)):
            raise ValueError('enterprise_owner_scope_required')
        self.account = str(uuid.UUID(account))
        self.root, self.principal, self.profile = root, principal, profile
        auth = root / 'authority'
        auth.mkdir(mode=0o700, exist_ok=True)
        st = auth.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) & 0o077:
            raise ValueError('private_owned_authority_required')
        key_path = auth / 'enterprise-turn.key'
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'wb') as out:
                out.write(os.urandom(32)); out.flush(); os.fsync(out.fileno())
        from adapters.secretary_school.turn_auth import load_key
        self.material_turn_verifier = MimiTurnVerifier(load_key(key_path), owner=principal, profile=profile)
        self.core = self.bindings = None
        self.app = self.ownership = self.source = self.access = None
        self._session = self._native = self._authority = None
        self._retired_imports = {}
        self._meeting_asr_bindings = {}
        self._meeting_asr_current = {}
        self._meeting_asr_actions = {}
        self._lock = threading.RLock()

    def bind_core(self, core, *, media_verifier=None):
        verifier = core.services.material_authority.verifier
        if media_verifier is None:
            valid = verifier is self.material_turn_verifier
        else:
            from .mimi_media_features import MimiMediaVerifier
            valid = (type(media_verifier) is MimiMediaVerifier and verifier is media_verifier
                     and media_verifier.enterprise_verifier is self.material_turn_verifier)
        if self.core is not None or not valid:
            raise ValueError('enterprise_core_verifier_mismatch')
        self.bindings = core.install_native_enterprise_bindings()
        self.core = core
        return self

    def _identity(self):
        if self.app is None:
            raise PermissionError('enterprise_application_not_bound')
        current = self._current_identity()
        if (current != self._expected_identity or current is None or
                (current.principal, current.profile, current.account) !=
                (self.principal, self.profile, self.account)):
            raise PermissionError('enterprise_current_identity_required')
        facts = self.app.services['mimi_profiles'].identity_for('live-owner')
        if not facts or facts.get('authenticated') is not True or (facts.get('principal'),facts.get('profile')) != (self.principal,self.profile):
            raise PermissionError('enterprise_current_identity_required')
        return facts

    def _select(self, auth):
        facts = self._identity()
        if (not isinstance(auth, dict) or auth.get('authenticated') is not True or
                (auth.get('principal'),auth.get('profile')) != (facts['principal'],facts['profile'])):
            raise PermissionError('enterprise_identity_mismatch')
        with self._lock:
            if self._native is None:
                raise PermissionError('enterprise_source_not_activated')
            self.ownership.generation(facts,self._native['chat'])
            return self._native['selector']

    def application_options(self, kernel, invocation, current_identity):
        if self.core is None or self.core._thread is None or not callable(current_identity) or self.ownership is not None:
            raise ValueError('enterprise_started_core_and_identity_required')
        self._current_identity = current_identity
        self._expected_identity = current_identity()
        if (self._expected_identity is None or
                (self._expected_identity.principal,self._expected_identity.profile,self._expected_identity.account) !=
                (self.principal,self.profile,self.account)):
            raise PermissionError('enterprise_current_identity_required')
        native = getattr(getattr(kernel, 'runner', None), '_session_db', None)
        native = getattr(native, '_db', native)
        from .mimi_enterprise_ownership import C1NativeSessionOwnership
        self.ownership = C1NativeSessionOwnership(None,native,self.principal,self.profile)
        from assisthub_core.core_protocol import CoreClient, EnterpriseWatchClient
        from server.features.enterprise_access.feature import HostAccess
        host = self.core._host_sock_server.server_address
        self.client = CoreClient(host)
        owner = self
        class LocalAccess(HostAccess):
            def read_context(self, auth):
                context = super().read_context(auth)
                context['operations'] = dict(context['operations'], **owner._import_operations())
                return context
        self.access = LocalAccess(self.client.call, self._select,
            watch_factory=lambda selector: EnterpriseWatchClient(host,selector,timeout=310))
        def generation(selector,sid):
            if selector != 'live-owner': raise PermissionError('enterprise_identity_mismatch')
            return self.ownership.generation(self._identity(),sid)
        def message(identity,sid,event_id):
            self._identity()
            return self.ownership.message(identity,sid,event_id)
        from .ui26_finance_action_journal import NativeFinanceActionJournal, NativeFinanceActionHost
        from .ui26_finance_approval import UI26FinanceTypedApprovalProvider
        from .mimi_enterprise_finance import LocalFinance
        from .mimi_enterprise_source import select_sourced_facts
        self.journal = NativeFinanceActionJournal(self.ownership)
        def session_for(native):
            selector = native if isinstance(native, str) else native.get('selector')
            if self._native is None or selector != self._native['selector'] or self._session is None:
                raise PermissionError('enterprise_source_changed')
            return self._session
        def signer_for(identity):
            self._identity()
            if self._native is None: raise PermissionError('enterprise_source_unavailable')
            return self.material_turn_verifier.signer(self._native['chat'])
        actions=NativeFinanceActionHost(core=self.client,journal=self.journal,session_for=session_for,signer_for=signer_for)
        self.finance=LocalFinance(self,actions)
        def provider(source):
            return UI26FinanceTypedApprovalProvider(source=source,session_for=session_for,signer_for=signer_for,
                host_for=lambda native:'mimi-'+self.account,store_epoch_for=lambda native:self.core.services.material_authority.epoch)
        def key(customer,document):
            if customer != self.account or type(document) is not str or not document.startswith('upload-'):
                raise PermissionError('enterprise_document_scope_required')
            return self.account+':'+document
        def select(customer,principal,question,revision):
            if (customer,principal) != (self.account,self.principal):
                raise PermissionError('enterprise_identity_mismatch')
            service = self.app.services['enterprise']
            selector = self._native['selector'] if self._native else None
            matches = [document for sel,document,rev in service._revision_sources if sel == selector and rev == revision]
            if len(matches) != 1: raise ValueError('finance_document_ambiguous')
            from assisthub_core.enterprise_finance.repository import SQLiteRepository
            repository = SQLiteRepository(self.core.store,caller_owned=True)
            internal = key(customer,matches[0])
            evidence = repository.read_completed_evidence(internal,revision)
            if question.strip().lower() in ('show sourced facts','显示来源数据'):
                selected = evidence['facts']
            else:
                cells = repository.read_revision(internal,revision)
                normalized = question.casefold()
                selected = []
                for fact in evidence['facts']:
                    refs = fact['sources']
                    if any(c['text'].strip() and len(c['text'].strip()) >= 3 and c['text'].strip().casefold() in normalized
                           and any((c['page'],c['table'],c['row']) == (r['page'],r['table'],r['row']) and c['column'] != r['column'] for r in refs)
                           for c in cells):
                        selected.append(fact)
                if not selected: raise ValueError('finance_question_needs_input')
            return dict(document_id=matches[0],fact_ids=[f['id'] for f in selected])
        def answer(question,evidence):
            values = [str(f['payload']['value'])+' '+str(f['payload']['currency'])+' '+str(f['payload']['unit'])+' '+str(f['payload']['period']) for f in evidence['facts']]
            result = '; '.join(values)
            if not result or len(result)>4096: raise ValueError('finance_answer_too_large')
            return result
        return dict(finance_import=dict(native_provider_factory=provider,native_action_journal=self.journal,
                        finance_key=key,finance_revision_selector=select_sourced_facts,finance_selector=select,finance_answerer=answer),
                    native_ui26_source=dict(ownership=self.ownership,generation_for=generation,message_for=message),
                    services={'enterprise_access':self.access,'enterprise_finance':self.finance})

    def _import_operations(self):
        service = self.app.services['enterprise']
        port = service.native_import_port
        ready = (port is not None and port.bindings is self.bindings and port.materials is self.app.services.get('attachments'))
        result = {}
        for name in ('import_prepare','import_status','import_approve_read','import_approve_processing','import_commit'):
            configured = ready
            if name.startswith('import_approve_'):
                configured = configured and port.provider is not None and port.action_verifier is not None
            if name == 'import_commit': configured = configured and callable(service.finance_revision_selector)
            result[name] = service._lifecycle('finance',name) or ('available' if configured else 'unconfigured')
        return result

    def bind_application(self, app):
        if self.app is not None or self.ownership is None:
            raise ValueError('enterprise_application_binding_invalid')
        self.ownership.bind_profiles(app.services['mimi_profiles'])
        self.app = app
        self.journal.install(self._identity())
        self.source = app.services['ui26.native_material_source']
        if self.source.ownership is not self.ownership:
            raise ValueError('enterprise_source_owner_mismatch')
        self.source.identity_for = lambda selector: self._identity() if selector == 'live-owner' else None
        @app.route('POST','/api/features/enterprise_access/activate')
        def activate(request):
            from server.shared.transport import ApiError
            body = request.json
            if request.query or type(body) is not dict or set(body) not in ({'session_id','event_id'}, {'request_key'}):
                raise ApiError(400,'INVALID_ACCESS_REQUEST','A finance action or owned user event is required')
            try:
                if 'request_key' in body:
                    self.activate_action(request.auth,body['request_key'])
                else:
                    self.activate(request.auth,body['session_id'],body['event_id'])
            except (PermissionError, ValueError, KeyError) as exc:
                raise ApiError(403,'ACCESS_DENIED','Owned current user event required') from exc
            return {'activated':True}
        return self

    def activate_action(self, auth, request_key):
        if (type(auth) is not dict or auth.get('authenticated') is not True or
                (auth.get('principal'),auth.get('profile')) != (self.principal,self.profile) or
                type(request_key) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,160}',request_key) is None):
            raise PermissionError('authenticated_finance_action_required')
        facts = self._identity()
        profiles = self.app.services['mimi_profiles']
        route = profiles.provision(facts,'mimi',request_key,bootstrap=True)
        sid = route.get('native_sid')
        if route.get('state') != 'active' or not sid:
            raise PermissionError('current_finance_session_required')
        db,_ = self.ownership._store(facts)
        marker = 'mimi-finance:' + hashlib.sha256((self.account+'\0'+sid+'\0'+request_key).encode()).hexdigest()
        text = 'Open finance workspace'
        with self._lock, self.ownership.hold(facts,sid):
            rows = db._read_all('SELECT id,role,content FROM messages WHERE session_id=? AND platform_message_id=?', (sid,marker))
            if len(rows)>1 or (rows and (rows[0]['role']!='user' or rows[0]['content']!=text)):
                raise PermissionError('finance_action_conflict')
            event_id = str(rows[0]['id']) if rows else str(db.append_message(sid,'user',text,platform_message_id=marker))
        self.activate(auth,sid,event_id)

    def grant_meeting_asr(self, identity, row, action, source_binding, journal):
        """Grant the exact meeting effect from a durable current C1 action."""
        from assisthub_core.enterprise_auth.grants import Grant, AuthoritySnapshot, FencedAuthorityPort
        facts = self._identity()
        if ((identity.get('principal'), identity.get('profile')) != (facts['principal'], facts['profile']) or
                journal.ownership is not self.ownership):
            raise PermissionError('current_meeting_identity_required')
        journal.verify(identity, action)
        target = journal.verify_meeting(identity, row)
        generation = self.ownership.generation(identity, row['session_id'])
        if generation != action['generation'] or source_binding['chat'] != row['session_id']:
            raise PermissionError('current_meeting_session_required')
        expires = datetime.now(timezone.utc) + timedelta(minutes=5)
        grants = tuple(Grant(self.account, self.principal, 'owner', kind, obj, verb, expires, False)
            for kind, obj, verb in (('enterprise','context','read'),
                ('enterprise_meetings','asr_archive_commit','execute'),
                ('enterprise_meetings','load_transcript','execute'),
                ('transcript',target['transcript_id'],'read'), ('transcript',target['transcript_id'],'write')))
        current = self._meeting_asr_current.get(row['session_id'])
        if current is None:
            provider = FencedAuthorityPort(AuthoritySnapshot(self.principal, True, grants), self.core.notification_fence)
            self.bindings.register(source_binding, customer=self.account, principal=self.principal,
                session=row['session_id'], generation=generation, role='owner', authority=provider)
        else:
            previous, old_generation, provider = current
            if old_generation != generation:
                raise PermissionError('current_meeting_generation_changed')
            is_resume = self._meeting_asr_actions.get(row['session_id']) == action['action_id']
            if is_resume:
                # Resume is not a new user approval. Never regenerate revoked
                # or expired grants and never extend their original lifetime.
                snapshot = provider.current()
                now = datetime.now(timezone.utc)
                required = {(g.object_kind, g.object_id, g.action) for g in grants}
                present = {(g.object_kind, g.object_id, g.action) for g in snapshot.grants
                           if (g.domain,g.principal,g.role)==(self.account,self.principal,'owner')
                           and not g.revoked and g.expires_at > now} if snapshot is not None and snapshot.active else set()
                if not required <= present:
                    raise PermissionError('current_meeting_authority_required')
            self.bindings.renew(source_binding, previous_selector=previous, customer=self.account,
                principal=self.principal, session=row['session_id'], generation=generation, authority=provider)
            if not is_resume:
                provider.replace(AuthoritySnapshot(self.principal, True, grants))
            self._meeting_asr_bindings.pop(previous, None)
        self._meeting_asr_bindings[source_binding['selector']] = provider
        self._meeting_asr_current[row['session_id']] = (source_binding['selector'], generation, provider)
        self._meeting_asr_actions[row['session_id']] = action['action_id']
        return source_binding['selector']

    def revoke_meeting_asr(self, selector):
        if self._meeting_asr_bindings.pop(selector, None) is not None:
            self.bindings.revoke(selector)
        for sid, current in tuple(self._meeting_asr_current.items()):
            if current[0] == selector:
                self._meeting_asr_current.pop(sid, None)
                self._meeting_asr_actions.pop(sid, None)

    def grant_import(self, auth, args, *, require_existing=False):
        from .mimi_enterprise_finance import admit_import
        return admit_import(self,auth,args,require_existing=require_existing)

    def activate(self, auth, session_id, event_id):
        from assisthub_core.core_protocol import CoreSession
        from assisthub_core.enterprise_auth.grants import Grant,AuthoritySnapshot,FencedAuthorityPort
        facts = self._identity()
        if (type(auth) is not dict or auth.get('authenticated') is not True or
                (auth.get('principal'),auth.get('profile')) != (self.principal,self.profile)):
            raise PermissionError('enterprise_identity_mismatch')
        if type(session_id) is not str or type(event_id) is not str:
            raise ValueError('native_event_required')
        with self._lock:
            previous = self._native
            if previous is not None and previous['chat'] != session_id:
                raise PermissionError('enterprise_renewal_session_changed')
            generation = self.ownership.generation(facts,session_id)
            message = self.ownership.message(facts,session_id,event_id)
            selection = dict(selector='live-owner',session_id=session_id,generation=generation,event_id=event_id)
            event = dict(sender=self.principal,profile=self.profile,chat=session_id,event_id=event_id,text=message['content'])
            session = CoreSession(self.core._host_sock_server.server_address).connect()
            try:
                challenge = session.material_authority('challenge',{})
                payload = dict(challenge=challenge,selection=selection)
                credential = self.material_turn_verifier.signer(session_id).issue(event,'ui26_source_issue',payload)
                native = session.material_authority('ui26_source_issue',dict(payload=payload,credential=credential))
                expiry = datetime.now(timezone.utc)+timedelta(minutes=5)
                grant = Grant(self.account,self.principal,'owner','enterprise','context','read',expiry,False)
                if previous is None:
                    from .enterprise_service import FINANCE
                    coarse = tuple(Grant(self.account,self.principal,'owner','enterprise_finance',op,'execute',expiry,False) for op in FINANCE)
                    authority = FencedAuthorityPort(AuthoritySnapshot(self.principal,True,(grant,)+coarse),self.core.notification_fence)
                    from .mimi_enterprise_finance import install_revocation_journal
                    install_revocation_journal(self,authority)
                    self.bindings.register(native,customer=self.account,principal=self.principal,session=session_id,
                        generation=generation,role='owner',authority=authority)
                    old_session = None
                else:
                    authority = self._authority
                    with self.core.notification_fence.hold():
                        snapshot = authority.current()
                        grants = [g for g in snapshot.grants if (g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action) ==
                                  (self.account,self.principal,'owner','enterprise','context','read')]
                        if not snapshot.active or len(grants) != 1 or grants[0].revoked:
                            raise PermissionError('enterprise_authority_revoked')
                        self.bindings.renew(native,previous_selector=previous['selector'],customer=self.account,
                            principal=self.principal,session=session_id,generation=generation,authority=authority)
                        from .enterprise_service import FINANCE
                        def renewed(g):
                            if g.revoked or (g.domain,g.principal,g.role) != (self.account,self.principal,'owner'):
                                return g
                            if ((g.object_kind,g.object_id,g.action)==('enterprise','context','read') or
                                (g.object_kind=='enterprise_finance' and g.object_id in FINANCE and g.action=='execute') or
                                (g.object_kind=='financial_document' and g.object_id.startswith('upload-') and g.action in ('read','write','export'))):
                                return replace(g,expires_at=expiry)
                            return g
                        authority.replace(AuthoritySnapshot(self.principal,True,tuple(renewed(g) for g in snapshot.grants)))
                    old_session = self._session
                self._session,self._native,self._authority = session,native,authority
                if old_session is not None:
                    old_session.close()
                    from .mimi_enterprise_finance import retire_completed_requests
                    retire_completed_requests(self,previous['selector'])
            except BaseException:
                session.close()
                raise

    def close(self):
        meeting = self.app.services.get('meeting_asr') if self.app is not None else None
        if meeting is not None and getattr(meeting, 'enterprise', None) is self:
            meeting.close()
        for selector in tuple(self._meeting_asr_bindings):
            self.revoke_meeting_asr(selector)
        if self.access is not None:
            self.access.close()
        with self._lock:
            if self._session is not None:
                self._session.close()
                self._session = None
            self._native = None

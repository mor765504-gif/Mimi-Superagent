"""Trusted UI26 session bootstrap; never accept browser-provided identity."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from time import monotonic
from uuid import uuid4

from adapters.capability_contracts import MaterialRef
from assisthub_core.material_authority import canonical, fields

class UI26NativeSource:
    def __init__(self, core_host, materials, *, identity_for, ownership, generation_for, message_for):
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        if (not isinstance(ownership, NativeSessionOwnership) or materials.store is not core_host.store
            or not all(callable(x) for x in (identity_for, generation_for, message_for))):
            raise ValueError('trusted_ui26_source_ports_required')
        self.authority, self.materials = core_host.material_authority, materials
        self.identity_for, self.ownership, self.generation_for, self.message_for = identity_for, ownership, generation_for, message_for
        self.bindings = core_host.native_enterprise_bindings
        self.finance_journal = None
        if self.bindings is None or self.bindings.material_authority is not self.authority:
            raise ValueError('native_enterprise_bindings_required')

    def current(self, selection):
        fields(selection, ('selector','session_id','generation','event_id'))
        if (any(type(selection[k]) is not str or not selection[k] or selection[k] != selection[k].strip()
                for k in ('selector','session_id','event_id')) or
                type(selection['generation']) is not int or not 1 <= selection['generation'] <= 9007199254740991):
            raise PermissionError('current_ui26_native_session_required')
        try:
            identity = self.identity_for(selection['selector'])
            generation = self.generation_for(selection['selector'], selection['session_id'])
            sessions = self.ownership.sessions(identity) if isinstance(identity, dict) else ()
        except Exception as exc:
            raise PermissionError('current_ui26_native_session_required') from exc
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True or
                type(generation) is not int or generation != selection['generation'] or
                selection['session_id'] not in sessions):
            raise PermissionError('current_ui26_native_session_required')
        if not all(type(identity.get(k)) is str and identity[k].strip() == identity[k] and identity[k] for k in ('principal','profile')):
            raise PermissionError('current_ui26_native_identity_required')
        try:
            event = self.message_for(identity, selection['session_id'], selection['event_id'])
        except Exception as exc:
            raise PermissionError('current_ui26_native_event_required') from exc
        if (not isinstance(event, dict) or str(event.get('id')) != selection['event_id'] or
                event.get('role') != 'user' or event.get('session_id') != selection['session_id'] or
                not isinstance(event.get('content'), str) or not event['content'].strip()):
            raise PermissionError('current_ui26_native_event_required')
        return identity, event

    def event(self, selection, event):
        if isinstance(event, dict) and str(event.get('event_id', '')).startswith('ui26-action:'):
            row, identity, _ = self.finance_action(selection, event)
            return identity
        identity, message = self.current(selection)
        if (event.get('sender') != identity['principal'] or event.get('profile') != identity['profile'] or
            event.get('chat') != selection['session_id'] or event.get('event_id') != selection['event_id'] or
            event.get('text') != message['content'] or event['text'].lstrip().startswith('/')):
            raise PermissionError('exact_ui26_native_event_required')
        return identity

    def finance_action(self, selection, event):
        from deploy.mimi_cli.ui26_finance_action_journal import NativeFinanceActionJournal, _canonical
        if type(self.finance_journal) is not NativeFinanceActionJournal:
            raise PermissionError('native_finance_journal_unconfigured')
        candidates = [row for row in self.authority.grants.values() if 'ui26_native' in row and
            all(row['ui26_native']['selection'].get(k) == selection.get(k)
                for k in ('selector', 'session_id', 'generation'))]
        if len(candidates) != 1 or selection.get('event_id') != event.get('event_id'):
            raise PermissionError('current_finance_action_source_required')
        row = candidates[0]
        identity, _ = self.current(row['ui26_native']['selection'])
        action_id = event['event_id'].removeprefix('ui26-action:')
        record = self.finance_journal.read(identity, session_id=selection['session_id'], action_id=action_id)
        intent = record['intent']
        if (intent['principal'] != identity['principal'] or intent['profile'] != identity['profile'] or
                intent['session_id'] != selection['session_id'] or intent['generation'] != selection['generation'] or
                event != dict(sender=identity['principal'],chat=selection['session_id'],profile=identity['profile'],
                              event_id='ui26-action:'+action_id,text=_canonical(intent))):
            raise PermissionError('current_finance_action_scope_required')
        self.check_policy(row)
        from deploy.mimi_cli.enterprise_native_context import _decode_projection
        from assisthub_core.enterprise_auth.policy import Policy
        projection = _decode_projection(self.bindings.read(row))
        if (projection is None or projection.binding.customer != intent['customer'] or
                projection.binding.principal != intent['principal'] or
                projection.binding.session != intent['session_id'] or
                projection.binding.generation != intent['generation'] or
                not Policy(type('A', (), {'current':lambda _: projection.authority})()).authorize(
                    domain=intent['customer'], role=projection.role, object_kind='financial_document',
                    object_id=intent['document_id'], action='write', now=datetime.now(timezone.utc)).allowed):
            raise PermissionError('current_finance_action_policy_required')
        return row, identity, intent

    def source_issue(self, packet, connection):
        parent = self.authority
        event = parent._verify(packet, 'ui26_source_issue')
        fields(packet['payload'], ('challenge','selection'))
        selection = packet['payload']['selection']
        identity = self.event(selection, event)
        if (parent.sources.get(connection) != packet['payload']['challenge'] or not parent._alive(connection) or
                any(row['connection'] is connection for row in parent.grants.values())):
            raise PermissionError('held_ui26_source_required')
        binding = dict(selector=uuid4().hex, owner=identity['principal'], chat=selection['session_id'],
            profile=identity['profile'], event_id=event['event_id'], task='native-ui26:'+uuid4().hex,
            epoch=parent.epoch, generation=selection['generation'])
        claims = packet['credential']['claims']
        lifetime = claims['expires'] - parent.verifier.clock()
        if not 0 < lifetime <= 300:
            raise PermissionError('current_ui26_source_consent_required')
        parent.grants[binding['selector']] = dict(binding=binding, connection=connection, event=deepcopy(event),
            refs=[], active=True, generation=binding['generation'], ui26_native=dict(selection=deepcopy(selection),
                ref=None, issued=claims['issued'], expires=claims['expires'], deadline=monotonic()+lifetime))
        return dict(binding)

    def validate_ref(self, row, ref, *, finance_approval=None):
        selection = row['ui26_native']['selection']
        identity, _ = self.current(selection)
        try:
            obj = MaterialRef.from_dict(ref); obj.validate()
            key = obj.revision
            scope = (identity['principal'], identity['profile'], selection['session_id'])
            with self.materials._lock:
                upload = self.materials._row(scope, key)
                if (obj.kind != 'original' or obj.mime != 'application/pdf' or
                    obj.source_ref != dict(surface='ui26-attachments',session_id=selection['session_id'],request_key=key) or
                    upload['status'] not in ('registered','bound','cancelled') or json.loads(upload['material_ref']) != ref or
                    upload['content_sha256'] != obj.sha256):
                    raise ValueError('attachment_mismatch')
                if upload['status']=='cancelled':
                    # Only signed current source/approval callers reach here;
                    # the receipt establishes provenance, never permission.
                    self.check_policy(row)
                    approval=finance_approval or row['ui26_native'].get('approval_event')
                    if not isinstance(approval,dict) or not str(approval.get('event_id','')).startswith('ui26-action:'):
                        raise PermissionError('current_finance_read_scope_required')
                    selected=dict(selection,event_id=approval['event_id'])
                    _,_,intent=self.finance_action(selected,approval)
                    if intent['action']!='read' or intent['material_ref']!=ref:
                        raise PermissionError('current_finance_read_scope_required')
                    from deploy.mimi_cli.enterprise_native_context import _decode_projection
                    from assisthub_core.enterprise_auth.policy import Policy
                    from adapters.multimodal.ui26_materials import accepted_finance_source
                    projection=_decode_projection(self.bindings.read(row))
                    if projection is None or not Policy(type('A',(),{'current':lambda _:projection.authority})()).authorize(
                            domain=projection.binding.customer,role=projection.role,object_kind='financial_document',
                            object_id=intent['document_id'],action='read',now=datetime.now(timezone.utc)).allowed:
                        raise PermissionError('current_finance_read_scope_required')
                    _,_,raw=accepted_finance_source(self.materials,scope,key,projection.binding.customer,pages=intent['pages'])
                else:
                    raw = self.materials._read_original(obj, scope)
                if len(raw) != upload['bytes'] or hashlib.sha256(raw).hexdigest() != obj.sha256:
                    raise ValueError('attachment_bytes_mismatch')
        except Exception as error:
            raise PermissionError('current_ui26_original_required') from error

    def revalidate(self, row):
        state = row['ui26_native']
        if (monotonic() >= state['deadline'] or
                not state['issued'] <= self.authority.verifier.clock() < state['expires']):
            raise PermissionError('current_ui26_source_consent_required')
        identity = self.event(state['selection'], row['event'])
        if (identity['principal'] != row['binding']['owner'] or
                identity['profile'] != row['binding']['profile']):
            raise PermissionError('current_ui26_native_identity_required')
        ref = state['ref']
        if ref is not None:
            self.event(state['approval'], state['approval_event'])
            self.validate_ref(row, ref)
            self.check_policy(row)

    def processing_event(self, row, event, binding=None):
        selection = dict(row['ui26_native']['selection'], event_id=event['event_id'])
        if event['event_id'].startswith('ui26-action:'):
            _, _, intent = self.finance_action(selection, event)
            if intent['action'] != 'processing' or binding is None or intent['material_ref'] != binding['material_ref']:
                raise PermissionError('current_finance_processing_scope_required')
            args = dict(material_ref=intent['material_ref'],pages=intent['pages'],document_id=intent['document_id'])
            digest = hashlib.sha256(json.dumps(args,sort_keys=True,separators=(',', ':'),ensure_ascii=False).encode()).hexdigest()
            if digest != binding['arguments_sha256']:
                raise PermissionError('current_finance_processing_scope_required')
            return
        self.event(selection, event)

    def check_policy(self, row):
        from deploy.mimi_cli.enterprise_native_context import _decode_projection
        from assisthub_core.enterprise_auth.policy import Policy
        binding = row['binding']
        old = row['ui26_native']['selection']
        projection = _decode_projection(self.bindings.read(row))
        if (projection is None or projection.binding.principal != binding['owner'] or
            projection.binding.session != binding['chat'] or projection.binding.generation != old['generation'] or
            not Policy(type('A', (), {'current':lambda _: projection.authority})()).authorize(
                domain=projection.binding.customer, role=projection.role, object_kind='enterprise', object_id='context',
                action='read', now=datetime.now(timezone.utc)).allowed):
            raise PermissionError('current_enterprise_context_denied')

    def original_issue(self, packet, connection):
        parent = self.authority
        event = parent._verify(packet, 'material_issue')
        fields(packet['payload'], ('binding','material','selection'))
        binding, ref, selection = (packet['payload'][k] for k in ('binding','material','selection'))
        fields(selection, ('selector','session_id','generation','event_id'))
        row = parent._grant(binding)
        if 'ui26_native' not in row or row['connection'] is not connection:
            raise PermissionError('held_ui26_source_required')
        old = row['ui26_native']['selection']
        if any(selection[k] != old[k] for k in ('selector','session_id','generation')) or selection['event_id'] == old['event_id']:
            raise PermissionError('distinct_ui26_read_approval_required')
        self.event(selection, event)
        if event['event_id'].startswith('ui26-action:'):
            _, _, intent = self.finance_action(selection, event)
            if intent['action'] != 'read' or intent['material_ref'] != ref:
                raise PermissionError('current_finance_read_scope_required')
        self.validate_ref(row, ref, finance_approval=event)
        self.check_policy(row)
        if row['ui26_native']['ref'] not in (None, ref):
            raise PermissionError('ui26_original_already_selected')
        row['ui26_native']['ref'] = deepcopy(ref)
        row['ui26_native']['approval'] = deepcopy(selection)
        row['ui26_native']['approval_event'] = deepcopy(event)
        row['refs'] = [canonical(ref)]
        return {'binding':dict(binding),'material':deepcopy(ref)}

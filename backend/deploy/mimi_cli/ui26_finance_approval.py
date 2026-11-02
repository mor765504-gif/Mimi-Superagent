"""Trusted UI26 finance approval adapter over current native host callbacks.

The host supplies the held source session, scope signer and a callback resolving
an actual user approval event for each action. The callback must never create a
message or infer consent; UI26NativeSource and Core independently recheck it.
"""
from copy import deepcopy
import hashlib
import json
from uuid import uuid4


class UI26FinanceApprovalProvider:
    def __init__(self, *, source, session_for, signer_for, selection_for, host_for, store_epoch_for):
        from deploy.mimi_cli.ui26_native_material import UI26NativeSource
        if not isinstance(source, UI26NativeSource) or not all(callable(x) for x in
                (session_for, signer_for, selection_for, host_for, store_epoch_for)):
            raise ValueError('trusted_finance_approval_callbacks_required')
        self.source, self.session_for, self.signer_for = source, session_for, signer_for
        self.selection_for, self.host_for, self.store_epoch_for = selection_for, host_for, store_epoch_for

    def _approval(self, action, native, material, pages=None, document=None, authenticated_action=None):
        # selection_for is a host-only lookup of a distinct, explicit, current
        # native user event. Browser data never supplies a signer or ticket.
        selection = self.selection_for(action, deepcopy(native), deepcopy(material), pages, document)
        identity, message = self.source.current(selection)
        if (identity['principal'] != native['owner'] or identity['profile'] != native['profile'] or
                selection['session_id'] != native['chat'] or selection['generation'] != native['generation'] or
                selection['event_id'] == native['event_id']):
            raise PermissionError('current_finance_approval_event_required')
        event = dict(sender=identity['principal'], chat=selection['session_id'], profile=identity['profile'],
                     event_id=selection['event_id'], text=message['content'])
        session = self.session_for(deepcopy(native))
        signer = self.signer_for(deepcopy(identity))
        if not callable(getattr(session, 'material_authority', None)) or not callable(getattr(signer, 'issue', None)):
            raise RuntimeError('native_finance_approval_unconfigured')
        return selection, event, session, signer

    @staticmethod
    def _packet(signer, event, tool, payload):
        return dict(payload=payload, credential=signer.issue(event, tool, payload))

    @staticmethod
    def _call(session, operation, payload):
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        try:
            return session.material_authority(operation, payload)
        except CoreError as exc:
            if exc.code == 'SERVICE_REJECTED':
                raise PermissionError('native_finance_approval_denied') from exc
            raise RuntimeError('native_finance_approval_unavailable') from exc
        except CoreUnavailable as exc:
            raise RuntimeError('native_finance_approval_unavailable') from exc

    def request_read(self, *, native_binding, material_ref, pages, document_id, authenticated_action=None):
        if (type(pages) is not tuple or not pages or any(type(p) is not int or p < 1 for p in pages) or
                type(document_id) is not str or not document_id):
            raise ValueError('invalid_finance_read_scope')
        selection, event, session, signer = self._approval('read', native_binding, material_ref, pages, document_id, authenticated_action)
        payload = dict(binding=native_binding, material=material_ref, selection=selection)
        self._call(session, 'ui26_original_issue', self._packet(signer, event, 'material_issue', payload))
        payload = dict(binding=native_binding, material=material_ref, action='read', tool='parse_document',
                       arguments={'material_ref': material_ref})
        issued = self._call(session, 'begin', self._packet(signer, event, 'material_read', payload))
        return dict(ticket=issued['ticket'], binding=native_binding, material=material_ref, action='read')

    def request_processing(self, *, native_binding, material_ref, pages, document_id, authenticated_action=None):
        if (type(pages) is not tuple or not pages or any(type(p) is not int or p < 1 for p in pages) or
                type(document_id) is not str or not document_id):
            raise ValueError('invalid_finance_processing_scope')
        selection, event, session, signer = self._approval('processing', native_binding, material_ref, pages, document_id, authenticated_action)
        host = self.host_for(deepcopy(native_binding))
        epoch = self.store_epoch_for(deepcopy(native_binding))
        if not all(type(x) is str and x and x == x.strip() for x in (host, epoch)):
            raise RuntimeError('native_finance_processing_scope_unconfigured')
        principal = {k: native_binding[k] for k in ('owner', 'chat', 'profile', 'task')}
        principal['host'] = host
        args = dict(material_ref=material_ref, pages=list(pages), document_id=document_id)
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        binding = dict(contract='MM-PROCESS/1', principal=principal, material_ref=material_ref,
                       operation='parse_document', arguments_sha256=digest, attempt_id=uuid4().hex, store_epoch=epoch)
        payload = dict(binding=binding, allowed_actions=['release'], consent=dict(
            kind='explicit_processing_approval', event_id=selection['event_id'], action='parse_document'))
        issued = self._call(session, 'processing_begin', dict(binding=binding,
            envelope=self._packet(signer, event, 'processing_issue', payload)))
        return dict(ticket=issued['ticket'], binding=binding, action='release')


class UI26FinanceTypedApprovalProvider(UI26FinanceApprovalProvider):
    """Issue material tickets only for a Core-verified native action record."""
    def __init__(self, *, source, session_for, signer_for, host_for, store_epoch_for):
        super().__init__(source=source,session_for=session_for,signer_for=signer_for,
            selection_for=lambda *args: None,host_for=host_for,store_epoch_for=store_epoch_for)

    def _approval(self, action, native, material, pages=None, document=None, authenticated_action=None):
        from deploy.mimi_cli.ui26_finance_action_journal import _canonical
        if type(authenticated_action) is not dict or type(authenticated_action.get('payload')) is not dict:
            raise PermissionError('native_finance_action_required')
        payload=authenticated_action['payload']; intent=payload.get('intent'); action_id=payload.get('action_id')
        if (type(intent) is not dict or intent.get('action') != action or intent.get('material_ref') != material or
                intent.get('pages') != list(pages) or intent.get('document_id') != document or
                type(action_id) is not str):
            raise PermissionError('native_finance_action_scope_required')
        authority=self.source.authority
        with authority._fence(), authority.lock:
            row=authority._grant(native)
            selection=dict(row['ui26_native']['selection'],event_id='ui26-action:'+action_id)
            event=dict(sender=native['owner'],chat=native['chat'],profile=native['profile'],
                       event_id=selection['event_id'],text=_canonical(intent))
            _, identity, actual=self.source.finance_action(selection,event)
            if actual != intent:
                raise PermissionError('native_finance_action_scope_required')
        session=self.session_for(deepcopy(native));signer=self.signer_for(deepcopy(identity))
        if not callable(getattr(session,'material_authority',None)) or not callable(getattr(signer,'issue',None)):
            raise RuntimeError('native_finance_approval_unconfigured')
        return selection,event,session,signer

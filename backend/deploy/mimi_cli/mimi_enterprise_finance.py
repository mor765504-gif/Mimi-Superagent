"""Current-scope admission of an authenticated local original for import."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from server.features.enterprise_finance.feature import HostFinance


class LocalFinance(HostFinance):
    def __init__(self, owner, actions):
        super().__init__(owner.client.call, owner._select, approval_actions=actions)
        self.owner = owner

    def call(self, operation, args, auth):
        if operation == 'import_prepare':
            self.owner.grant_import(auth,args)
        return super().call(operation,args,auth)


def admit_import(owner, auth, args):
    from adapters.capability_contracts import MaterialRef
    from assisthub_core.enterprise_auth.grants import Grant, AuthoritySnapshot
    if (type(args) is not dict or set(args) != {'upload_key','request_key','pages'} or
            any(type(args[k]) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',args[k])
                for k in ('upload_key','request_key')) or type(args['pages']) is not list or
            not 1 <= len(args['pages']) <= 10 or any(type(p) is not int or p < 1 for p in args['pages']) or
            args['pages'] != sorted(set(args['pages']))):
        raise ValueError('invalid_import_request')
    owner._select(auth)
    facts = owner._identity()
    with owner._lock:
        native = owner._native
        with owner.bindings.session_context(native['selector']) as context:
            if (context is None or context[1].customer != owner.account or
                    context[1].principal != owner.principal or context[1].session != native['chat'] or
                    context[1].generation != native['generation']):
                raise PermissionError('current_enterprise_source_required')
            with owner.ownership.hold(facts,native['chat'],native['generation']):
                if owner._identity() != facts: raise PermissionError('enterprise_identity_changed')
                row = owner.app.services['attachments']._row((owner.principal,owner.profile,native['chat']),args['upload_key'])
                if row['status'] not in ('registered','bound') or not row['material_ref']:
                    raise PermissionError('current_original_unavailable')
                ref = json.loads(row['material_ref']); material = MaterialRef.from_dict(ref); material.validate()
                if (material.kind != 'original' or material.mime != 'application/pdf' or
                        material.source_ref != dict(surface='ui26-attachments',session_id=native['chat'],request_key=args['upload_key']) or
                        material.sha256 != row['content_sha256']):
                    raise PermissionError('current_original_unavailable')
                stable=json.dumps([owner.account,owner.principal,owner.profile,ref],sort_keys=True,separators=(',',':'))
                document='upload-'+hashlib.sha256(stable.encode()).hexdigest()[:32]
                snapshot=owner._authority.current()
                if snapshot is None or not snapshot.active: raise PermissionError('enterprise_authority_revoked')
                now=datetime.now(timezone.utc); expiry=now+timedelta(minutes=5)
                grants=list(snapshot.grants)
                for action in ('read','write','export'):
                    matches=[g for g in grants if (g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action)==
                             (owner.account,owner.principal,'owner','financial_document',document,action)]
                    if any(g.revoked for g in matches): raise PermissionError('enterprise_document_revoked')
                    if not matches:
                        grants.append(Grant(owner.account,owner.principal,'owner','financial_document',document,action,expiry,False))
                if tuple(grants) != snapshot.grants:
                    owner._authority.replace(AuthoritySnapshot(owner.principal,True,tuple(grants)))


def retire_completed_requests(owner, old_selector):
    """Keep pending intents and release exact completed receipts for rebind."""
    port = owner.app.services['enterprise.finance_import_port']
    with port._lock, owner.core.store._lock:
        for request_id, row in tuple(port._requests.items()):
            if row['selector'] != old_selector:
                continue
            receipt=owner.core.store.conn.execute(
                'SELECT intent_json,document_id FROM finance_initial_import_receipts WHERE customer=? AND principal=? AND profile=? AND request_key=?',
                (owner.account,owner.principal,owner.profile,row['request_key'])).fetchone()
            if receipt is None:
                # Preserve accepted volatile state for audit/recovery; a new
                # source must obtain fresh, distinct approvals before effects.
                owner._retired_imports[request_id] = row
                del port._requests[request_id]
                continue
            intent=json.loads(receipt[0])
            expected=dict(upload_key=row['upload_key'],material=row['ref'],pages=list(row['pages']))
            if intent != expected or receipt[1] != owner.account+':'+row['document_id']:
                raise ValueError('enterprise_import_receipt_conflict')
            del port._requests[request_id]

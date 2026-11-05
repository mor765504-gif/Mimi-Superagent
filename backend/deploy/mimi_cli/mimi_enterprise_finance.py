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
        # Renewal/switch cannot retire the source while an admitted operation
        # is using it. No Core socket call occurs while holding the Core fence.
        with self.owner._lock:
            if operation in ('import_prepare','import_status') and type(args) is dict and 'upload_key' in args:
                with self.owner.core.notification_fence.hold():
                    precheck_import_policy(self.owner,auth,operation,args)
                    require_coarse_import(self.owner,auth,operation)
                    self.owner._select(auth)
                    native = self.owner._native
                    with self.owner.bindings.session_context(native['selector']) as context:
                        if context is None:
                            raise PermissionError('current_enterprise_source_required')
                    authority = self.owner.core.services.material_authority
                    with authority.lock:
                        source = authority.grants.get(native['selector'])
                        ref = source.get('ui26_native',{}).get('ref') if source else None
                if ref is not None and ref.get('revision') != args.get('upload_key'):
                    self.owner.activate(auth,native['chat'],native['event_id'])
                self.owner.grant_import(auth,args,require_existing=operation == 'import_status')
            elif operation in ('import_approve_read', 'import_approve_processing') and type(args) is dict and set(args) == {'request_id'}:
                # Recovery only establishes document grants on an explicit
                # approval, after validating the current operation policy.
                selector = self.owner._select(auth)
                port = self.owner.app.services['enterprise.finance_import_port']
                with port._lock:
                    row = port._record(selector,args['request_id'])
                    recovered = bool(row.get('status_rebound'))
                    intent = dict(upload_key=row['upload_key'],request_key=row['request_key'],pages=list(row['pages']))
                if recovered:
                    from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
                    from assisthub_core.enterprise_auth.policy import Policy
                    with self.owner.bindings.session_context(selector) as context:
                        if context is None or not CurrentPolicyProjection(context[0],context[1],Policy,self.owner.app.services['enterprise'].clock)('enterprise_finance',operation,'execute'):
                            raise PermissionError('current_finance_operation_denied')
                    admit_import(self.owner,auth,intent,require_existing=True,issue_grants=True)
            elif operation == 'import_commit':
                preflight_metadata(self.owner,auth,args)
            result = super().call(operation,args,auth)
            if operation == 'list_materials' and result.get('outcome') == 'success':
                return catalog(self.owner,auth,result)
            return result


def precheck_import_policy(owner, auth, operation, args):
    """Deny current coarse and explicit document revocations before source reads.

    This first local snapshot check is not a grant; admission subsequently
    revalidates the live bound source and C1 at the effect boundary.
    """
    from assisthub_core.enterprise_auth.policy import Policy
    if operation not in ('import_prepare','import_status'):
        raise PermissionError('current_finance_operation_denied')
    with owner._lock:
        owner._select(auth)
        authority=owner._authority
        snapshot=authority.current() if authority is not None else None
        if snapshot is None or not snapshot.active:
            raise PermissionError('enterprise_authority_revoked')
        policy=Policy(authority); now=owner.app.services['enterprise'].clock()
        for kind,key,action in (('enterprise','context','read'),('enterprise_finance',operation,'execute')):
            if not policy.authorize(domain=owner.account,role='owner',object_kind=kind,object_id=key,action=action,now=now).allowed:
                raise PermissionError('current_finance_operation_denied')
        if type(args) is not dict or not isinstance(args.get('upload_key'),str): return
        try:
            row=owner.app.services['attachments']._row((owner.principal,owner.profile,owner._native['chat']),args['upload_key'])
            ref=json.loads(row['material_ref'])
        except (KeyError,TypeError,ValueError):
            return
        if (ref.get('source_ref') != dict(surface='ui26-attachments',session_id=owner._native['chat'],request_key=args['upload_key'])
                or ref.get('sha256') != row['content_sha256']):
            return
        stable=json.dumps([owner.account,owner.principal,owner.profile,ref],sort_keys=True,separators=(',',':'))
        document='upload-'+hashlib.sha256(stable.encode()).hexdigest()[:32]
        for action in ('read','write','export'):
            if any(g.revoked and (g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action)==
                    (owner.account,owner.principal,'owner','financial_document',document,action) for g in snapshot.grants):
                raise PermissionError('enterprise_document_revoked')
            if is_revoked(owner,document,action):
                raise PermissionError('enterprise_document_revoked')


def require_coarse_import(owner, auth, operation):
    """Current C1 and enterprise operation policy, before any admission effect."""
    from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
    from assisthub_core.enterprise_auth.policy import Policy
    if operation not in ('import_prepare','import_status'):
        raise PermissionError('current_finance_operation_denied')
    selector=owner._select(auth)
    with owner.bindings.session_context(selector) as context:
        if context is None: raise PermissionError('current_enterprise_source_required')
        source,binding=context
        facts=owner._identity()
        if (binding.customer != owner.account or binding.principal != owner.principal or
                binding.session != owner._native['chat'] or binding.generation != owner._native['generation'] or
                owner.ownership.generation(facts,binding.session) != binding.generation):
            raise PermissionError('current_enterprise_source_required')
        check=CurrentPolicyProjection(source,binding,Policy,owner.app.services['enterprise'].clock)
        if not check('enterprise','context','read') or not check('enterprise_finance',operation,'execute'):
            raise PermissionError('current_finance_operation_denied')


def _revocation_event(owner, document, action):
    return 'mimi-finance-revoke-' + hashlib.sha256(json.dumps(
        [owner.account,owner.principal,owner.profile,document,action],separators=(',',':')).encode()).hexdigest()


def is_revoked(owner, document, action):
    key='hermes:'+_revocation_event(owner,document,action)
    with owner.core.store._lock:
        return owner.core.store.conn.execute(
            "SELECT 1 FROM source_events WHERE idempotency_key=? AND kind='finance_document_revoked' LIMIT 1",(key,)).fetchone() is not None


def install_revocation_journal(owner, authority):
    """Persist host-policy revocations before publishing a changed snapshot."""
    from assisthub_core.enterprise_auth.grants import _validated_snapshot
    from assisthub_core.contracts import make_envelope
    original=authority.replace
    def replace_snapshot(snapshot):
        snapshot=_validated_snapshot(snapshot)
        if snapshot is None:
            return original(snapshot)
        with owner.core.notification_fence.hold():
            for grant in snapshot.grants:
                if ((grant.domain,grant.principal,grant.role,grant.object_kind)==
                        (owner.account,owner.principal,'owner','financial_document') and
                        grant.action in ('read','write','export')):
                    already=is_revoked(owner,grant.object_id,grant.action)
                    if already and not grant.revoked:
                        raise PermissionError('enterprise_document_revoked')
                    if grant.revoked and not already:
                        payload=dict(customer=owner.account,principal=owner.principal,profile=owner.profile,
                                     document_id=grant.object_id,action=grant.action)
                        event=make_envelope('hermes',_revocation_event(owner,grant.object_id,grant.action),
                                            'finance_document_revoked',payload,datetime.now(timezone.utc).isoformat())
                        result=owner.core.store.ingest(event)
                        if result['status'] not in ('accepted','duplicate'):
                            raise ValueError('enterprise_revocation_journal_conflict')
            return original(snapshot)
    authority.replace=replace_snapshot



def catalog(owner, auth, result):
    """Project owned immutable receipts; a listing is not document authority."""
    from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
    from assisthub_core.enterprise_auth.policy import Policy
    selector = owner._select(auth)
    facts = owner._identity()
    with owner.bindings.session_context(selector) as context:
        if context is None or context[1].customer != owner.account:
            raise PermissionError('current_enterprise_source_required')
        source,binding = context
        check = CurrentPolicyProjection(source,binding,Policy,owner.app.services['enterprise'].clock)
        with owner.ownership.hold(facts,binding.session,binding.generation):
            if not check('enterprise','context','read') or not check('enterprise_finance','list_materials','execute'):
                raise PermissionError('current_finance_operation_denied')
            rows = owner.core.store.conn.execute(
                'SELECT request_key,intent_json,document_id,revision FROM finance_initial_import_receipts WHERE customer=? AND principal=? AND profile=?',
                (owner.account,owner.principal,owner.profile)).fetchall()
            snapshot = owner._authority.current()
            if snapshot is None or not snapshot.active:
                raise PermissionError('enterprise_authority_revoked')
            items = {row['document_id']:dict(row) for row in result['payload']
                     if check('financial_document',row['document_id'],'read')}
            active = owner.app.services['enterprise']._revision_sources
            for request_key, encoded, internal, revision in rows:
                intent = json.loads(encoded)
                material = intent.get('material',{})
                if (not internal.startswith(owner.account+':upload-') or
                    material.get('source_ref') != {'surface':'ui26-attachments','session_id':binding.session,'request_key':intent.get('upload_key')} or
                    type(intent.get('pages')) is not list or not intent['pages'] or
                    type(material.get('original_name')) is not str or not material['original_name']):
                    continue
                document = internal[len(owner.account)+1:]
                revoked = any(g.revoked and (g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action) ==
                    (owner.account,owner.principal,'owner','financial_document',document,'read') for g in snapshot.grants)
                if revoked or is_revoked(owner,document,'read'): continue
                item = items.setdefault(document,dict(document_id=document,revision=revision,title=material['original_name']))
                if item['revision'] == revision and (selector,document,revision) not in active:
                    item['reauthorize'] = dict(upload_key=intent['upload_key'],request_key=request_key,pages=intent['pages'])
            if owner._identity() != facts or not check('enterprise','context','read') or not check('enterprise_finance','list_materials','execute'):
                raise PermissionError('current_finance_operation_denied')
            return dict(result,payload=list(items.values()))




def preflight_metadata(owner, auth, args):
    """Surface ambiguous metadata after current read/processing approval."""
    from adapters.capability_contracts import MaterialRef
    from adapters.enterprise_finance.pdf_parser import PDFFinancialParser, PDFSource
    from deploy.mimi_cli.finance_first_import import _facts, _read_original
    from deploy.mimi_cli.mimi_enterprise_source import FinanceMetadataNeedsInput, select_sourced_facts
    from server.shared.transport import ApiError
    if type(args) is not dict or set(args) != {'request_id'} or type(args['request_id']) is not str:
        raise ValueError('invalid_import_request')
    selector = owner._select(auth)
    port = owner.app.services['enterprise.finance_import_port']
    with port.effect_context(selector,request_id=args['request_id']) as context:
        ref = MaterialRef.from_dict(context.material_ref); ref.validate()
        registry = port.materials._registry(context.binding.principal,context.native_binding['profile'],ref.mime)
        raw = _read_original(owner.app.services['enterprise'],registry,ref)
        parsed = PDFFinancialParser().parse(context.document_id,'metadata-preflight',PDFSource(raw,context.pages))
        try:
            _facts([cell.to_cf_cell() for cell in parsed.cells],select_sourced_facts)
        except FinanceMetadataNeedsInput as exc:
            raise ApiError(422,'FINANCE_METADATA_NEEDS_INPUT',
                           '请确认财报中明确标明币种、单位和会计期间后重试。') from exc

def admit_import(owner, auth, args, *, require_existing=False, issue_grants=None):
    with owner._lock, owner.core.notification_fence.hold():
        return _admit_import_fenced(owner,auth,args,require_existing=require_existing,issue_grants=issue_grants)


def _admit_import_fenced(owner, auth, args, *, require_existing=False, issue_grants=None):
    from adapters.capability_contracts import MaterialRef
    from assisthub_core.enterprise_auth.grants import Grant, AuthoritySnapshot
    if (type(args) is not dict or set(args) != {'upload_key','request_key','pages'} or
            any(type(args[k]) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',args[k])
                for k in ('upload_key','request_key')) or type(args['pages']) is not list or
            not 1 <= len(args['pages']) <= 10 or any(type(p) is not int or p < 1 for p in args['pages']) or
            args['pages'] != sorted(set(args['pages']))):
        raise ValueError('invalid_import_request')
    precheck_import_policy(owner,auth,'import_status' if require_existing else 'import_prepare',args)
    require_coarse_import(owner,auth,'import_status' if require_existing else 'import_prepare')
    facts = owner._identity()
    # Exact immutable receipt is provenance only. No read/processing grant is
    # reissued here; those still require separate native user actions.
    preverified = None
    if require_existing and owner.app.services['attachments']._row((owner.principal,owner.profile,owner._native['chat']),args['upload_key'])['status'] == 'cancelled':
        from adapters.multimodal.ui26_materials import accepted_finance_metadata
        preverified=accepted_finance_metadata(owner.app.services['attachments'],
            (owner.principal,owner.profile,owner._native['chat']),args['upload_key'],owner.account,
            request_key=args['request_key'],pages=args['pages'])
    with owner._lock:
        native = owner._native
        with owner.bindings.session_context(native['selector']) as context:
            if (context is None or context[1].customer != owner.account or
                    context[1].principal != owner.principal or context[1].session != native['chat'] or
                    context[1].generation != native['generation']):
                raise PermissionError('current_enterprise_source_required')
            with owner.ownership.hold(facts,native['chat'],native['generation']):
                if owner._identity() != facts: raise PermissionError('enterprise_identity_changed')
                from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
                from assisthub_core.enterprise_auth.policy import Policy
                coarse=CurrentPolicyProjection(context[0],context[1],Policy,owner.app.services['enterprise'].clock)
                operation='import_status' if require_existing else 'import_prepare'
                if not coarse('enterprise','context','read') or not coarse('enterprise_finance',operation,'execute'):
                    raise PermissionError('current_finance_operation_denied')
                found=owner.core.store.conn.execute('SELECT * FROM ui26_attachment_uploads WHERE principal=? AND profile=? AND session_id=? AND request_key=?',
                    (owner.principal,owner.profile,native['chat'],args['upload_key'])).fetchone()
                if found is None: raise PermissionError('current_original_unavailable')
                row=dict(found)
                if (row['status'] not in ('registered','bound') and not (require_existing and row['status']=='cancelled' and
                        preverified is not None and row['material_ref']==preverified['material_ref'])) or not row['material_ref']:
                    raise PermissionError('current_original_unavailable')
                ref = json.loads(row['material_ref']); material = MaterialRef.from_dict(ref); material.validate()
                if (material.kind != 'original' or material.mime != 'application/pdf' or
                        material.source_ref != dict(surface='ui26-attachments',session_id=native['chat'],request_key=args['upload_key']) or
                        material.sha256 != row['content_sha256']):
                    raise PermissionError('current_original_unavailable')
                stable=json.dumps([owner.account,owner.principal,owner.profile,ref],sort_keys=True,separators=(',',':'))
                document='upload-'+hashlib.sha256(stable.encode()).hexdigest()[:32]
                # Existing Core source-event/receipt ledger records the exact
                # accepted user intent. It is evidence, never an authorization.
                from assisthub_core.contracts import make_envelope
                event_id = 'mimi-finance-' + hashlib.sha256(json.dumps(
                    [owner.account,owner.principal,owner.profile,args['request_key']],
                    separators=(',',':')).encode()).hexdigest()
                journal = dict(customer=owner.account,principal=owner.principal,profile=owner.profile,
                               session=native['chat'],upload_key=args['upload_key'],request_key=args['request_key'],
                               pages=list(args['pages']),material=ref,document_id=document)
                previous=owner.core.store.conn.execute(
                    "SELECT payload_json FROM source_events WHERE idempotency_key=? ORDER BY version",
                    ('hermes:'+event_id,)).fetchall()
                if previous and any(json.loads(item[0]) != journal for item in previous):
                    raise ValueError('request_key_conflict')
                if require_existing and not previous:
                    saved=owner.core.store.conn.execute(
                        'SELECT intent_json,document_id FROM finance_initial_import_receipts WHERE customer=? AND principal=? AND profile=? AND request_key=?',
                        (owner.account,owner.principal,owner.profile,args['request_key'])).fetchone()
                    if saved is None or json.loads(saved[0]) != dict(upload_key=args['upload_key'],material=ref,pages=args['pages']) or saved[1] != owner.account+':'+document:
                        raise PermissionError('finance_intent_unavailable')
                if not previous and not require_existing:
                    envelope=make_envelope('hermes',event_id,'finance_import_intent',journal,
                                           datetime.now(timezone.utc).isoformat())
                    receipt=owner.core.store.ingest(envelope)
                    if receipt['status'] not in ('accepted','duplicate'):
                        raise ValueError('finance_intent_conflict')
                if issue_grants is None:
                    issue_grants = not require_existing
                if not issue_grants:
                    return
                snapshot=owner._authority.current()
                if snapshot is None or not snapshot.active: raise PermissionError('enterprise_authority_revoked')
                now=datetime.now(timezone.utc); expiry=now+timedelta(minutes=5)
                grants=list(snapshot.grants)
                for action in ('read','write','export'):
                    if is_revoked(owner,document,action): raise PermissionError('enterprise_document_revoked')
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

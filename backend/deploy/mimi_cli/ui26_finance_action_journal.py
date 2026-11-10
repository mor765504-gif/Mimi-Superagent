"""Private candidate: immutable non-transcript actions in existing SessionDB.

Host-only methods. A record is evidence, never a grant. Caller must derive the
intent from authenticated current UI/source/enterprise scope; browser JSON may
not supply an identity, action id or signed proof.
"""
from datetime import datetime, timedelta, timezone
from contextlib import nullcontext
import hashlib
import json
import re
import uuid

_TABLE = '''CREATE TABLE IF NOT EXISTS ui26_finance_actions (
 action_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 principal TEXT NOT NULL, profile TEXT NOT NULL, action TEXT NOT NULL,
 intent_json TEXT NOT NULL, scope_sha256 TEXT NOT NULL, issued_at TEXT NOT NULL,
 expires_at TEXT NOT NULL)'''
_TRIGGERS = (
    "CREATE TRIGGER IF NOT EXISTS ui26_finance_actions_immutable_update BEFORE UPDATE ON ui26_finance_actions BEGIN SELECT RAISE(ABORT, 'immutable_finance_action'); END",
    "CREATE TRIGGER IF NOT EXISTS ui26_finance_actions_immutable_delete BEFORE DELETE ON ui26_finance_actions WHEN EXISTS (SELECT 1 FROM sessions WHERE id=OLD.session_id) BEGIN SELECT RAISE(ABORT, 'immutable_finance_action'); END",
    "CREATE TRIGGER IF NOT EXISTS ui26_finance_actions_immutable_insert BEFORE INSERT ON ui26_finance_actions WHEN EXISTS (SELECT 1 FROM ui26_finance_actions WHERE action_id=NEW.action_id) BEGIN SELECT RAISE(ABORT, 'immutable_finance_action'); END",
)


def _normalize_sql(value):
    return re.sub(r'\s+', '', value.lower().replace('if not exists','')).rstrip(';')


def _canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',', ':'),allow_nan=False)


class NativeFinanceActionJournal:
    def __init__(self, ownership):
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        if type(ownership) not in (NativeSessionOwnership, C1NativeSessionOwnership):
            raise ValueError('native_ownership_required')
        self.ownership=ownership

    def _db(self, identity):
        if (type(identity) is not dict or identity.get('authenticated') is not True or
                any(type(identity.get(k)) is not str or not identity[k] or identity[k] != identity[k].strip()
                    for k in ('principal','profile'))):
            raise PermissionError('native_identity_required')
        return self.ownership._store(identity)[0]

    def install(self, identity):
        """Explicit native-owner migration; never invoked on feature mount."""
        db=self._db(identity)
        def migrate(conn):
            definitions=[('table','ui26_finance_actions',_TABLE),
                         ('trigger','ui26_finance_actions_immutable_update',_TRIGGERS[0]),
                         ('trigger','ui26_finance_actions_immutable_delete',_TRIGGERS[1]),
                         ('trigger','ui26_finance_actions_immutable_insert',_TRIGGERS[2])]
            for typ,name,sql in definitions:
                existing=conn.execute('SELECT type,sql FROM sqlite_master WHERE name=?',(name,)).fetchone()
                if existing is not None and (existing['type']!=typ or _normalize_sql(existing['sql'])!=_normalize_sql(sql)):
                    raise ValueError('native_finance_action_schema_conflict')
            conn.execute(_TABLE)
            for statement in _TRIGGERS: conn.execute(statement)
        db._execute_write(migrate)

    @staticmethod
    def _intent(identity, session_id, action, request_id, customer, generation, material, pages, document_id):
        if (action not in ('read','processing') or
                any(type(x) is not str or not x or x!=x.strip() for x in (session_id,request_id,customer,document_id)) or
                type(generation) is not int or generation<1 or type(pages) not in (tuple,list) or
                not 1<=len(pages)<=10 or any(type(x) is not int or x<1 for x in pages) or list(pages)!=sorted(set(pages))):
            raise ValueError('invalid_finance_action_intent')
        from adapters.capability_contracts import MaterialRef
        ref=MaterialRef.from_dict(material);ref.validate()
        if (ref.to_dict()!=material or ref.kind!='original' or ref.mime!='application/pdf' or
                ref.source_ref != {'surface':'ui26-attachments','session_id':session_id,'request_key':ref.revision}):
            raise ValueError('invalid_finance_action_material')
        return dict(version='ui26-finance-action/1',action=action,request_id=request_id,customer=customer,
                    principal=identity['principal'],profile=identity['profile'],session_id=session_id,
                    generation=generation,material_ref=material,pages=list(pages),document_id=document_id)

    @staticmethod
    def _owner(conn,identity,session_id):
        row=conn.execute('SELECT source,user_id,profile_name FROM sessions WHERE id=?',(session_id,)).fetchone()
        if row is None or (row['source'],row['user_id'],row['profile_name']) != ('api_server',identity['principal'],identity['profile']):
            raise PermissionError('native_session_owner_changed')

    def _guard(self, identity, session_id, generation=None):
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        if type(self.ownership) is C1NativeSessionOwnership:
            return self.ownership.hold(identity, session_id, generation)
        return nullcontext()

    def _check_owner(self, conn, identity, session_id):
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        if type(self.ownership) is C1NativeSessionOwnership:
            row = conn.execute("SELECT source FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None or row['source'] != 'api_server':
                raise PermissionError('native_session_owner_changed')
        else:
            self._owner(conn, identity, session_id)

    def record(self, identity, *, session_id, action, request_id, customer, generation, material, pages, document_id, now=None):
        db=self._db(identity)
        intent=self._intent(identity,session_id,action,request_id,customer,generation,material,pages,document_id)
        encoded=_canonical(intent);digest=hashlib.sha256(encoded.encode()).hexdigest();action_id=uuid.uuid4().hex
        now=now or datetime.now(timezone.utc)
        if now.tzinfo is None or now.utcoffset() is None: raise ValueError('aware_clock_required')
        issued=now.isoformat();expires=(now+timedelta(minutes=5)).isoformat()
        def write(conn):
            self._check_owner(conn,identity,session_id)
            conn.execute('INSERT INTO ui26_finance_actions VALUES (?,?,?,?,?,?,?,?,?)',
                (action_id,session_id,identity['principal'],identity['profile'],action,encoded,digest,issued,expires))
        with self._guard(identity, session_id, generation):
            db._execute_write(write)
        return action_id

    def read(self, identity, *, session_id, action_id, now=None):
        db=self._db(identity)
        if type(action_id) is not str or re.fullmatch('[a-f0-9]{32}',action_id) is None:
            raise PermissionError('finance_action_invalid')
        def get(conn):
            self._check_owner(conn,identity,session_id)
            row=conn.execute('SELECT * FROM ui26_finance_actions WHERE action_id=? AND session_id=?',
                             (action_id,session_id)).fetchone()
            if row is None:raise PermissionError('finance_action_not_found')
            return dict(row)
        # Owner and action read in same native writer transaction.
        with self._guard(identity, session_id):
            row=db._execute_write(get)
            from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
            if type(self.ownership) is C1NativeSessionOwnership:
                try:
                    generation = json.loads(row['intent_json'])['generation']
                    self.ownership.validate_locked(session_id, generation)
                except (ValueError, TypeError, KeyError) as exc:
                    raise PermissionError('finance_action_scope_changed') from exc
        now=now or datetime.now(timezone.utc)
        try:
            issued=datetime.fromisoformat(row['issued_at']);expires=datetime.fromisoformat(row['expires_at'])
            intent=json.loads(row['intent_json'])
            if not issued <= now < expires or hashlib.sha256(_canonical(intent).encode()).hexdigest()!=row['scope_sha256']:
                raise ValueError()
        except (TypeError,ValueError,KeyError) as exc:
            raise PermissionError('finance_action_expired_or_invalid') from exc
        return dict(action_id=action_id,intent=intent,issued_at=row['issued_at'],expires_at=row['expires_at'])

    def issue_envelope(self, identity, *, session, signer, session_id, action, request_id,
                       customer, generation, material, pages, document_id, now=None):
        """Trusted UI host only: record before signing; never sends a message.

        A caller must already have authenticated the explicit UI action and
        resolved the scope from the current host source. This method does not
        itself admit browser input or create an authorization grant.
        """
        from assisthub_core.core_protocol import CoreSession
        from adapters.secretary_school.turn_auth import TurnSigner
        if not isinstance(session,CoreSession) or not isinstance(signer,TurnSigner):
            raise PermissionError('native_signer_or_session_unavailable')
        challenge=session.material_authority('challenge',{})
        if type(challenge) is not dict or set(challenge)!={'epoch','nonce'}:
            raise PermissionError('native_challenge_unavailable')
        action_id=self.record(identity,session_id=session_id,action=action,request_id=request_id,
            customer=customer,generation=generation,material=material,pages=pages,document_id=document_id,now=now)
        row=self.read(identity,session_id=session_id,action_id=action_id,now=now)
        event=dict(sender=identity['principal'],chat=session_id,profile=identity['profile'],
                   event_id='ui26-action:'+action_id,text=_canonical(row['intent']))
        payload=dict(challenge=challenge,action_id=action_id,intent=row['intent'],
                     issued_at=row['issued_at'],expires_at=row['expires_at'])
        return dict(payload=payload,credential=signer.issue(event,'ui26_finance_action',payload))

    def verify_envelope(self, identity, *, session, verifier, envelope, expected_intent, now=None):
        """Host-side readback of the same record, challenge and HMAC."""
        from assisthub_core.core_protocol import CoreSession
        from adapters.secretary_school.turn_auth import TurnVerifier
        if not isinstance(session,CoreSession) or not isinstance(verifier,TurnVerifier):
            raise PermissionError('native_verifier_or_session_unavailable')
        if type(envelope) is not dict or set(envelope)!={'payload','credential'}:
            raise PermissionError('finance_action_envelope_invalid')
        payload=envelope['payload']
        if type(payload) is not dict or set(payload)!={'challenge','action_id','intent','issued_at','expires_at'}:
            raise PermissionError('finance_action_envelope_invalid')
        if payload['challenge']!=session.material_authority('challenge',{}):
            raise PermissionError('finance_action_challenge_changed')
        row=self.read(identity,session_id=expected_intent['session_id'],action_id=payload['action_id'],now=now)
        if (row['intent']!=expected_intent or payload['intent']!=row['intent'] or
                payload['issued_at']!=row['issued_at'] or payload['expires_at']!=row['expires_at']):
            raise PermissionError('finance_action_scope_changed')
        event=verifier.verify(envelope['credential'],'ui26_finance_action',payload)
        if event!=dict(sender=identity['principal'],chat=expected_intent['session_id'],profile=identity['profile'],
                       event_id='ui26-action:'+row['action_id'],text=_canonical(row['intent'])):
            raise PermissionError('finance_action_event_changed')
        return row


class NativeFinanceActionHost:
    """Host-only action admission; the caller must authenticate the UI action."""
    def __init__(self, *, core, journal, session_for, signer_for):
        from assisthub_core.core_protocol import CoreClient
        if (not isinstance(core, CoreClient) or type(journal) is not NativeFinanceActionJournal or
                not callable(session_for) or not callable(signer_for)):
            raise ValueError('native_finance_action_host_unconfigured')
        self.core, self.journal = core, journal
        self.session_for, self.signer_for = session_for, signer_for

    def admit(self, *, selector, operation, request_id, identity):
        action = {'import_approve_read':'read', 'import_approve_processing':'processing'}.get(operation)
        if action is None or type(identity) is not dict or identity.get('authenticated') is not True:
            raise PermissionError('authenticated_finance_action_required')
        result = self.core.call('enterprise_finance', dict(selector=selector,
            operation='import_action_scope', args=dict(request_id=request_id,action=action)))
        scope = result['payload']
        if (scope['request_id'] != request_id or scope['action'] != action or
                identity.get('principal') != scope['principal'] or identity.get('profile') != scope['profile'] or
                scope['session_id'] not in self.journal.ownership.sessions(identity)):
            raise PermissionError('current_finance_action_identity_required')
        return self.journal.issue_envelope(identity, session=self.session_for(selector), signer=self.signer_for(identity),
            session_id=scope['session_id'], action=action, request_id=request_id, customer=scope['customer'],
            generation=scope['generation'], material=scope['material_ref'], pages=scope['pages'],
            document_id=scope['document_id'])


class NativeFinanceActionVerifier:
    """Core-side validation under the existing material/enterprise fence."""
    def __init__(self, *, journal, authority):
        from assisthub_core.material_authority import MaterialAuthority
        if type(journal) is not NativeFinanceActionJournal or type(authority) is not MaterialAuthority:
            raise ValueError('native_finance_action_verifier_unconfigured')
        self.journal, self.authority = journal, authority

    def verify(self, source_row, scope, envelope):
        authority = self.authority
        if ('ui26_native' not in source_row or authority._grant(source_row['binding']) is not source_row or
                type(envelope) is not dict or set(envelope) != {'payload','credential'}):
            raise PermissionError('current_finance_action_required')
        payload = envelope['payload']
        if type(payload) is not dict or set(payload) != {'challenge','action_id','intent','issued_at','expires_at'}:
            raise PermissionError('finance_action_envelope_invalid')
        if payload['challenge'] != authority.sources.get(source_row['connection']):
            raise PermissionError('finance_action_challenge_changed')
        identity = dict(authenticated=True,principal=scope['principal'],profile=scope['profile'])
        row = self.journal.read(identity, session_id=scope['session_id'],action_id=payload['action_id'])
        expected = dict(version='ui26-finance-action/1', **scope)
        if (row['intent'] != expected or payload['intent'] != expected or
                payload['issued_at'] != row['issued_at'] or payload['expires_at'] != row['expires_at']):
            raise PermissionError('finance_action_scope_changed')
        event = authority._verify(envelope, 'ui26_finance_action')
        if event != dict(sender=scope['principal'],chat=scope['session_id'],profile=scope['profile'],
                         event_id='ui26-action:'+row['action_id'],text=_canonical(expected)):
            raise PermissionError('finance_action_event_changed')
        return row

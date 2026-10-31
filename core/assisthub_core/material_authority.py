"""Volatile exact-original task grants on the existing private Core host.

Consent comes from the injected native turn verifier, never socket possession.
The actual held source connection owns each grant. No database/restored grants.
"""
from copy import deepcopy
from contextlib import nullcontext
import json
import re
import socket
import threading
from uuid import uuid4

from .contracts import ContractError


class AuthorityUnavailable(Exception):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False)


def fields(value, names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise ContractError('material_authority_fields')


class BrokerRegistryProxy:
    """Host-configured broker registry; match must not call back into Core."""
    def __init__(self, path):
        from pathlib import Path
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError('extraction_registry_socket_required')
        self.path = path

    def matches(self, token, payload):
        from adapters.secretary_school.broker import BrokerClient
        try:
            return BrokerClient(self.path, timeout=2).call_sync('native_extraction_matches',
                dict(token=token, payload=payload), {}) == {'status':'ok','data':{'allowed':True}}
        except Exception:
            return False


class MaterialAuthority:
    def __init__(self, verifier):
        self.verifier = verifier
        self.epoch = uuid4().hex
        self.lock = threading.RLock()
        self.effect_fence = None
        self.sources = {}; self.grants = {}; self.tickets = {}
        self.closed = False
        self.ui26_asr = None
        self.ui26_native_source = None
        self.derivations = None
        self.extraction_capability = None
        self.enterprise_watch_listener = None
        from .manual_authority import ManualAuthority
        self.manual = ManualAuthority(self)
        from .processing_authority import ProcessingAuthority
        self.processing = ProcessingAuthority(self)

    def register_ui26_native_source(self, delegate):
        with self._fence(), self.lock:
            if self.closed or self.ui26_native_source is not None or delegate.authority is not self:
                raise ValueError('ui26_native_source_invalid_or_bound')
            self.ui26_native_source = delegate

    def register_ui26_asr(self, delegate):
        """Trusted host construction only; never a socket/model operation."""
        with self._fence(), self.lock:
            if self.closed or self.ui26_asr is not None or delegate.authority is not self:
                raise ValueError('ui26_asr_authority_already_bound_or_closed')
            self.ui26_asr = delegate

    def register_extraction_capability(self, delegate):
        """Trusted host composition only; absent registration fails closed."""
        with self.lock:
            if self.closed or self.extraction_capability is not None or not callable(getattr(delegate, 'matches', None)):
                raise ValueError('extraction_capability_already_bound_or_invalid')
            self.extraction_capability = delegate

    def disconnect(self, connection):
        with self._fence(), self.lock:
            for selector, grant in list(self.grants.items()):
                if grant['connection'] is connection:
                    self._notify_enterprise_watch(selector, 'source_eof')
            self.sources.pop(connection, None)
            self.manual.disconnect(connection)
            self.processing.disconnect(connection)
            for grant in self.grants.values():
                if grant['connection'] is connection:
                    grant['active'] = False; grant['generation'] += 1
            for ticket, row in list(self.tickets.items()):
                if row['connection'] is connection: self.tickets.pop(ticket)
            for selector, grant in list(self.grants.items()):
                if grant['connection'] is connection: self.grants.pop(selector)

    def close(self):
        with self._fence(), self.lock:
            self._notify_enterprise_watch(None, 'server_closing')
            self.closed = True
            self.manual.close()
            self.processing.close()
            self.sources.clear(); self.grants.clear(); self.tickets.clear()

    def _notify_enterprise_watch(self, selector, reason):
        if self.enterprise_watch_listener is not None:
            self.enterprise_watch_listener(selector, reason)

    @staticmethod
    def _alive(connection):
        # The handler also revokes on EOF. Peek closes the gap before its finally.
        try:
            return connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) != b''
        except BlockingIOError:
            return True
        except OSError:
            return False

    def _fence(self):
        return self.effect_fence.mutation() if self.effect_fence is not None else nullcontext()

    def _verify(self, packet, tool):
        fields(packet, ('payload','credential'))
        try:
            return self.verifier.verify(packet['credential'], tool, packet['payload'])
        except (ValueError, TypeError, KeyError):
            raise PermissionError('material_native_signature_required') from None

    def _grant(self, binding):
        fields(binding, ('selector','owner','chat','profile','event_id','task','epoch','generation'))
        if (any(type(binding[k]) is not str or not binding[k].strip() or
                binding[k] != binding[k].strip() for k in binding if k != 'generation') or
                type(binding['generation']) is not int or binding['epoch'] != self.epoch):
            raise PermissionError('current_material_authority_required')
        row = self.grants.get(binding['selector'])
        if (row is None or row['binding'] != binding or not row['active'] or
                row['generation'] != binding['generation'] or not self._alive(row['connection'])):
            raise PermissionError('current_material_authority_required')
        if 'ui26_native' in row:
            if self.ui26_native_source is None:
                raise PermissionError('ui26_native_source_unconfigured')
            self.ui26_native_source.revalidate(row)
        if 'ui26_asr' in row:
            self.ui26_asr.current(row)
        return row

    def call(self, operation, args, connection):
        with self._fence(), self.lock:
            if self.closed or self.verifier is None:
                raise AuthorityUnavailable('material_authority_unavailable')
            if operation in ('derived_register', 'derived_check'):
                if self.derivations is None:
                    raise AuthorityUnavailable('derived_authority_unconfigured')
                if operation == 'derived_register':
                    fields(args, ('payload', 'credential'))
                    event = self._verify(args, 'material_derived_register')
                    payload = args['payload']
                    fields(payload, ('capability', 'original_query', 'processing_query', 'relation'))
                    content = {k:payload[k] for k in ('original_query', 'processing_query', 'relation')}
                    if self.extraction_capability is None or not self.extraction_capability.matches(payload['capability'], content):
                        raise PermissionError('current_extraction_capability_required')
                    source = self._grant(payload['original_query']['binding'])
                    if any(event[k] != source['event'][k] for k in ('sender', 'chat', 'profile')):
                        raise PermissionError('extractor_identity_mismatch')
                    self.derivations.record(payload['original_query'], payload['processing_query'], payload['relation'])
                    return {'registered': True}
                fields(args, ('original_query', 'processing_query', 'relation', 'action'))
                self.derivations.check(args['original_query'], args['processing_query'], args['relation'], action=args['action'])
                return {'allowed': True}
            if operation in ('ui26_source_issue','ui26_original_issue'):
                if self.ui26_native_source is None:
                    raise AuthorityUnavailable('ui26_native_source_unconfigured')
                return (self.ui26_native_source.source_issue(args, connection) if operation == 'ui26_source_issue'
                        else self.ui26_native_source.original_issue(args, connection))
            if operation == 'ui26_asr_issue' and self.ui26_asr is not None:
                return self.ui26_asr.issue(args, connection)
            if (operation == 'begin' and self.ui26_asr is not None and
                    isinstance(args.get('payload'), dict) and
                    args['payload'].get('tool') == 'transcribe_audio'):
                # Route from the held, validated Core source row, never from a
                # caller-supplied marker. The selected branch verifies the turn.
                source = self._grant(args['payload'].get('binding'))
                if 'ui26_asr' in source:
                    return self.ui26_asr.begin(args, connection)
            if operation in ('manual_issue', 'manual_check', 'manual_release', 'manual_revoke'):
                return self.manual.call(operation, args, connection)
            if operation in ('processing_begin', 'processing_check', 'processing_release', 'processing_revoke'):
                if operation == 'processing_begin' and self.ui26_asr is not None:
                    self.ui26_asr.validate_processing(args)
                payload = args.get('payload') if operation == 'processing_revoke' else None
                ticket = payload.get('ticket') if isinstance(payload, dict) else None
                previous = self.processing.tickets.get(ticket) if isinstance(ticket, str) else None
                result = self.processing.call(operation, args, connection)
                if operation == 'processing_begin':
                    previous = self.processing.tickets.get(result.get('ticket'))
                if operation in ('processing_begin','processing_revoke') and previous is not None:
                    self._notify_enterprise_watch(previous['source_binding']['selector'], 'authority_changed')
                if operation == 'processing_revoke' and self.ui26_asr is not None:
                    self.ui26_asr.processing_revoked(args)
                return result
            if operation == 'challenge':
                fields(args, ())
                if connection not in self.sources:
                    if len(self.sources) >= 128: raise AuthorityUnavailable('material_sources_full')
                    self.sources[connection] = {'epoch':self.epoch, 'nonce':uuid4().hex}
                return dict(self.sources[connection])
            if operation == 'issue':
                event = self._verify(args, 'material_issue'); payload = args['payload']
                fields(payload, ('challenge','materials','actions'))
                if (payload['challenge'] != self.sources.get(connection) or
                        payload['challenge'].get('epoch') != self.epoch):
                    raise PermissionError('material_source_epoch_required')
                if not event['text'].strip() or event['text'].lstrip().startswith('/'):
                    raise PermissionError('explicit_native_request_required')
                refs = payload['materials']
                if (not isinstance(refs, list) or not 1 <= len(refs) <= 16 or payload['actions'] != ['read']):
                    raise PermissionError('material_read_scope_required')
                encoded = []
                for ref in refs:
                    fields(ref, ('source_ref','revision','sha256','mime','original_name','blob_ref','fetched_at','locators','kind'))
                    if (ref['source_ref'] != {'surface':'school-lark','event_id':event['event_id']} or
                            ref['revision'] != event['event_id'] or ref['kind'] != 'original' or
                            not isinstance(ref['sha256'], str) or not re.fullmatch('[0-9a-f]{64}',ref['sha256'])):
                        raise PermissionError('exact_current_original_required')
                    encoded.append(canonical(ref))
                if len(set(encoded)) != len(encoded): raise PermissionError('duplicate_selected_original')
                for row in self.grants.values():
                    if row['connection'] is connection:
                        if row['event'] != event or row['refs'] != encoded or not row['active']:
                            raise PermissionError('material_task_conflict')
                        return dict(row['binding'])
                selector = uuid4().hex
                binding = dict(selector=selector, owner=event['sender'], chat=event['chat'],
                    profile=event['profile'], event_id=event['event_id'], task='native-material:'+uuid4().hex,
                    epoch=self.epoch, generation=1)
                self.grants[selector] = dict(binding=binding, connection=connection,
                    event=deepcopy(event), refs=encoded, active=True, generation=1)
                return dict(binding)
            if operation == 'begin':
                event = self._verify(args, 'material_read'); payload = args['payload']
                fields(payload, ('binding','material','action','tool','arguments'))
                row = self._grant(payload['binding'])
                if 'ui26_native' in row:
                    self.ui26_native_source.event(row['ui26_native'].get('approval', {}), event)
                if (('ui26_native' not in row and event != row['event']) or payload['action'] != 'read' or
                        payload['tool'] not in ('inspect_media','parse_document','transcribe_audio') or
                        not isinstance(payload['arguments'],dict) or
                        payload['arguments'].get('material_ref') != payload['material'] or
                        canonical(payload['material']) not in row['refs']):
                    raise PermissionError('native_material_invocation_mismatch')
                if len(self.tickets) >= 256: raise AuthorityUnavailable('material_invocations_full')
                ticket = uuid4().hex
                self.tickets[ticket] = dict(connection=row['connection'], binding=dict(row['binding']),
                    material=canonical(payload['material']), action='read')
                if 'ui26_native' in row:
                    self.tickets[ticket]['ui26_approval'] = deepcopy(row['ui26_native']['approval'])
                    self.tickets[ticket]['ui26_event'] = deepcopy(event)
                return {'ticket':ticket, 'binding':dict(row['binding'])}
            if operation in ('check','release'):
                fields(args, ('ticket','binding','material','action'))
                ticket = self.tickets.get(args['ticket'])
                allowed = False
                if ticket is not None:
                    try:
                        source = self._grant(args['binding'])
                        if 'ui26_native' in source:
                            if ticket.get('ui26_approval') != source['ui26_native']['approval']:
                                raise PermissionError('ui26_read_approval_changed')
                            self.ui26_native_source.event(ticket['ui26_approval'], ticket['ui26_event'])
                        allowed = (ticket['binding'] == args['binding'] and
                            ticket['material'] == canonical(args['material']) and args['action'] == ticket['action'])
                    except PermissionError:
                        pass
                if operation == 'release': self.tickets.pop(args['ticket'], None)
                return {'allowed':allowed}
            if operation == 'revoke':
                event = self._verify(args, 'material_revoke'); payload = args['payload']
                fields(payload, ('binding',)); row = self._grant(payload['binding'])
                if (event['text'].strip() != '/stop' or any(event[k] != row['event'][k]
                        for k in ('sender','chat','profile'))):
                    raise PermissionError('native_material_stop_required')
                row['active'] = False; row['generation'] += 1
                self._notify_enterprise_watch(payload['binding']['selector'], 'stopped')
                return {'revoked':True, 'generation':row['generation']}
            raise ContractError('unknown_material_authority_operation')

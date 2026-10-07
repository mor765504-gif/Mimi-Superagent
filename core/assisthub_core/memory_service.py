"""Finite privileged memory service; selectors are host configuration, not identity arguments."""
from . import context
from .contracts import ContractError
from .store import open_reader
from .tasks import parse_due


READ_OPERATIONS = frozenset(('get_context', 'get_memory_snapshot'))
WRITE_OPERATIONS = frozenset(context.COMMANDS)
OPERATIONS = READ_OPERATIONS | WRITE_OPERATIONS


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def validate_memory_bindings(bindings):
    """Validate the entire trusted configuration before opening any data store."""
    if bindings is None:
        return {}
    if not isinstance(bindings, dict):
        raise ValueError('memory_bindings_invalid')
    result = {}
    for selector, grant in bindings.items():
        if (not _text(selector) or len(selector) > 256 or not isinstance(grant, dict)
                or set(grant) != {'owner_ref', 'scope', 'read', 'write'}
                or not _text(grant['owner_ref']) or not _text(grant['scope'])
                or type(grant['read']) is not bool or type(grant['write']) is not bool
                or not (grant['read'] or grant['write'])):
            raise ValueError('memory_grant_invalid')
        result[selector] = dict(grant)
    return result


def _validate_arguments(operation, args):
    fields = {
        'get_context': {'include_historical'}, 'get_memory_snapshot': set(),
        'upsert_context': {'subject_key', 'summary', 'domain', 'lifecycle', 'importance',
                           'valid_until', 'request_key', 'expected_version', 'source', 'source_ref'},
        'close_context': {'subject_key', 'request_key', 'expected_version'},
        'withdraw_context': {'subject_key', 'request_key', 'expected_version'},
    }
    if set(args) - fields[operation]:
        raise ContractError('invalid_memory_arguments')
    if operation == 'get_context':
        if 'include_historical' in args and type(args['include_historical']) is not bool:
            raise ContractError('invalid_memory_arguments')
        return
    if operation == 'get_memory_snapshot':
        return
    if not isinstance(args.get('subject_key'), str) or not args['subject_key'].strip():
        raise ContractError('memory_subject_required')
    for field in ('domain', 'request_key', 'source', 'source_ref', 'valid_until'):
        value = args.get(field)
        if value is not None and not _text(value):
            raise ContractError('invalid_memory_arguments')
    expected = args.get('expected_version')
    if operation == 'withdraw_context' and expected is None:
        raise ContractError('expected_version_required')
    minimum = 0 if operation == 'upsert_context' else 1
    if expected is not None and (type(expected) is not int or expected < minimum):
        raise ContractError('invalid_memory_version')
    if operation == 'upsert_context':
        summary = args.get('summary')
        if not isinstance(summary, str) or not 0 < len(' '.join(summary.split())) <= context.MAX_SUMMARY:
            raise ContractError('invalid_memory_summary')
        if args.get('lifecycle', 'active') not in ('active', 'stable', 'temporary', 'historical'):
            raise ContractError('invalid_memory_lifecycle')
        if args.get('importance', 'medium') not in context.IMPORTANCE:
            raise ContractError('invalid_memory_importance')
        try:
            parse_due(args.get('valid_until'))
        except ValueError as exc:
            raise ContractError('invalid_memory_expiry') from exc


class MemoryService:
    def __init__(self, store, bindings, clock):
        self.store = store
        self.bindings = validate_memory_bindings(bindings)
        self.clock = clock

    def call(self, operation, args, selector):
        from .service_host import ServiceRejected, ServiceUnavailable
        if operation not in OPERATIONS:
            raise ContractError('unknown_memory_operation')
        if not isinstance(selector, str) or selector not in self.bindings:
            raise ServiceUnavailable('memory_selector_unconfigured')
        grant = self.bindings[selector]
        if not grant['read' if operation in READ_OPERATIONS else 'write']:
            raise ServiceRejected('memory_grant_denied')
        _validate_arguments(operation, args)
        binding = {'owner_ref': grant['owner_ref'], 'scope': grant['scope']}
        now = self.clock()
        if operation in WRITE_OPERATIONS:
            return self.store.command(operation, args, now, **binding)
        reader = open_reader(self.store.db_path)
        try:
            if operation == 'get_memory_snapshot':
                return context.get_memory_snapshot(reader, now=now, **binding)
            return context.get_context(reader, args.get('include_historical', False), **binding)
        finally:
            reader.close()

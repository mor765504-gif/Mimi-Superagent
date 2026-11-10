"""Worker-only learning IPC. Identity is selected by Core's configured scope."""
from assisthub_core.core_protocol import CoreClient


STUDENT_ADMIN_OPERATIONS = frozenset(('read_admin_case', 'create_admin_case',
    'set_admin_phase', 'request_admin_supplement', 'decide_admin_case', 'close_admin_case'))


def validate_student_grant(grant, *, school=False):
    """Explicit operator config only; a selector/profile never supplies a grant."""
    from assisthub_core import contracts as c
    fields = {'owner_ref', 'scope', 'operations'} | ({'site_ref', 'account_ref'} if school else {'mail_account_ref'})
    if not isinstance(grant, dict) or set(grant) != fields:
        raise ValueError('student_grant_fields_mismatch')
    c.validate_host_binding(grant['owner_ref'], grant['scope'])
    for key in fields - {'operations'}:
        c._nonblank(grant[key], key, 256)
    ops = grant['operations']
    allowed = {'submit_student_deadline'} if school else STUDENT_ADMIN_OPERATIONS
    if (not isinstance(ops, list) or not all(isinstance(op, str) for op in ops)
            or len(ops) != len(set(ops)) or not set(ops) <= allowed):
        raise ValueError('student_grant_operations_invalid')
    return __import__('copy').deepcopy(grant)


def student_deadline_request_key(owner_ref, scope, refs, task_id):
    import hashlib
    from assisthub_core import contracts as c
    c.validate_host_binding(owner_ref, scope)
    identity = {'binding': [owner_ref, scope], 'observation_refs': sorted(refs, key=c.canonical_json),
                'task_id': task_id}
    return 'student-deadline:' + hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()


def student_create_request_key(owner_ref, scope, event, kind, subject):
    import hashlib
    from assisthub_core import contracts as c
    c.validate_host_binding(owner_ref, scope)
    c._nonblank(event['event_id'], 'event_id', 256)
    identity = {'binding': [owner_ref, scope], 'operation': 'create_admin_case',
                'principal': [event['sender'], event['chat'], event['profile']],
                'event_id': event['event_id'], 'intent': {'kind': kind, 'subject': subject}}
    return 'student-admin:' + hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()


class StudentDeadlineCorePort:
    """Finite privileged Unix transport. No Core routing is installed here."""
    def __init__(self, socket_path, selector, grant, *, client=None):
        if not socket_path or not isinstance(selector, str) or not selector.strip():
            raise ValueError('student_host_transport_unconfigured')
        self.grant = validate_student_grant(grant, school=True)
        self.selector = selector
        self.client = client if client is not None else CoreClient(socket_path)

    def submit(self, proposal):
        from assisthub_core import contracts as c
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        from assisthub_core.tasks import parse_due
        if 'submit_student_deadline' not in self.grant['operations']:
            return {'applied': False, 'reason': 'student_grant_denied'}
        if (self.grant['owner_ref'], self.grant['scope']) != ('legacy', 'shared'):
            return {'applied': False, 'reason': 'task_authority_unavailable'}
        proposal = c.validate_interpretation_proposal(proposal)
        if len(proposal['effects']) != 1 or proposal['effects'][0]['type'] != 'reschedule_task':
            raise ValueError('student_deadline_effect_invalid')
        args = proposal['effects'][0]['args']
        if set(args) != {'task_id', 'due', 'expected_version'}:
            raise ValueError('student_deadline_arguments_invalid')
        c._nonblank(args['task_id'], 'task_id'); c._positive_version(args['expected_version'])
        if parse_due(args['due'])[0] is None or proposal['expected_versions'] != [
                {'object_kind': 'task', 'object_id': args['task_id'], 'version': args['expected_version']}]:
            raise ValueError('student_deadline_version_invalid')
        if not proposal['observation_refs'] or any(r['source'] != 'moodle' for r in proposal['observation_refs']):
            return {'applied': False, 'reason': 'student_source_unconfigured'}
        if proposal['request_key'] != student_deadline_request_key(self.grant['owner_ref'],
                self.grant['scope'], proposal['observation_refs'], args['task_id']):
            raise ValueError('student_deadline_key_mismatch')
        try:
            return self.client.service('state_interpretation', 'submit_student_deadline', proposal, scope=self.selector)
        except (CoreError, CoreUnavailable):
            return {'applied': False, 'reason': 'student_interpretation_unconfigured'}


class StudentAdminCorePort:
    """Six finite host operations, using independent explicit admin grants."""
    def __init__(self, socket_path, selector, grant, *, client=None):
        if not socket_path or not isinstance(selector, str) or not selector.strip():
            raise ValueError('student_host_transport_unconfigured')
        self.grant = validate_student_grant(grant)
        self.selector = selector
        self.client = client if client is not None else CoreClient(socket_path)

    def command(self, operation, args):
        from assisthub_core import contracts as c
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        if operation not in STUDENT_ADMIN_OPERATIONS or not isinstance(args, dict):
            raise ValueError('admin_operation_invalid')
        c._json_structure(args, reject_authority=True)
        common = {'case_id', 'expected_case_version', 'expected_phase_version', 'receipt_id'}
        fields = {'read_admin_case': {'case_id'}, 'create_admin_case': {'kind', 'subject', 'credential'},
                  'set_admin_phase': common | {'phase'}, 'request_admin_supplement': common,
                  'decide_admin_case': common | {'outcome'}, 'close_admin_case': common}[operation]
        optional = {'task_id', 'expected_task_version', 'waiting_id', 'expected_waiting_version'} if operation == 'request_admin_supplement' else set()
        if not fields <= set(args) <= fields | optional:
            raise ValueError('admin_wire_fields_mismatch')
        for field in ('case_id', 'receipt_id', 'kind', 'subject', 'task_id', 'waiting_id'):
            if field in args: c._nonblank(args[field], field, 500)
        for field in ('expected_case_version', 'expected_task_version', 'expected_waiting_version'):
            if field in args: c._positive_version(args[field])
        if 'expected_phase_version' in args and (type(args['expected_phase_version']) is not int or args['expected_phase_version'] < 0):
            raise ValueError('admin_phase_version_required')
        if operation == 'set_admin_phase' and args['phase'] not in ('preparing','submitted','acknowledged','processing'):
            raise ValueError('admin_phase_invalid')
        if operation == 'decide_admin_case' and args['outcome'] not in ('granted','rejected'):
            raise ValueError('admin_outcome_invalid')
        for prefix in ('task', 'waiting'):
            if (prefix+'_id' in args) != ('expected_'+prefix+'_version' in args):
                raise ValueError('admin_step_version_required')
        if operation not in self.grant['operations']:
            return {'applied': False, 'reason': 'student_grant_denied'}
        try:
            return self.client.service('student_admin', operation, args, scope=self.selector)
        except (CoreError, CoreUnavailable):
            return {'applied': False, 'status': 'unavailable', 'reason': 'student_admin_unconfigured'}

    def read_admin_case(self, case_id):
        from assisthub_core.contracts import _nonblank
        _nonblank(case_id, 'case_id')
        return self.command('read_admin_case', {'case_id': case_id})


class LearningCorePort:
    def __init__(self, socket_path):
        if not socket_path:
            raise ValueError('school_worker_socket_unconfigured')
        self.client = CoreClient(socket_path)

    def call(self, operation, args):
        return self.client.learning(operation, args, scope='secretary-school')


class MoodleCorePort:
    """Core-process-only P0 dispatch. No socket, selectable owner or write port."""
    def __init__(self, core, *, owner, binding_ref=None):
        if not owner or core.moodle_gateway_owner_ref != owner:
            raise ValueError('school_moodle_owner_mismatch')
        self.core, self.owner, self.binding_ref = core, owner, binding_ref

    def call(self, name, args):
        from .mcp_server import MOODLE_TOOLS, TOOLS, _validate
        from assisthub_core import contracts, store
        from assisthub_core.tools import registry
        if name not in MOODLE_TOOLS:
            raise ValueError('unknown_school_moodle_tool')
        _validate(TOOLS[name], args)
        identity = self.core.tool_authority.require_tool(self.binding_ref, name)
        host = self.core.moodle_gateway.host
        if (identity.principal != self.owner or identity.task_scope != self.core.tool_scope or
                identity.account != host.get('account_ref') or identity.profile != 'secretary-school'):
            raise PermissionError('school_moodle_binding_mismatch')
        ctx = registry.ToolContext(authority=self.core.tool_authority, binding_ref=self.binding_ref, reader=lambda: store.open_reader(self.core.store.db_path),
            env={}, owner_ref=self.owner, scope=self.core.tool_scope,
            moodle_gateway=self.core.moodle_gateway)
        response = registry.call_tool(name, args, ctx)
        contracts.validate_tool_response(response)
        return response

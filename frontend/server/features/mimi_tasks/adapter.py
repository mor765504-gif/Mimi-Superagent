"""Thin U04 projection and validation; domain persistence remains in Core."""
from server.shared.transport import ApiError

BASE = '/api/features/mimi_tasks'
FIELDS = {
    'record_task': {'title', 'due', 'notes', 'origin', 'request_key'},
    'complete_task': {'task_id', 'expected_version', 'request_key'},
    'reopen_task': {'task_id', 'expected_version', 'request_key'},
    'snooze': {'task_id', 'until', 'expected_version', 'request_key'},
    'reschedule_task': {'task_id', 'due', 'expected_version', 'request_key'},
    'update_task': {'task_id', 'title', 'notes', 'estimate_minutes', 'kind', 'earliest_start', 'expected_version', 'request_key'},
    'record_waiting': {'subject', 'counterparty', 'channel', 'since', 'expect_by', 'notes', 'origin', 'request_key'},
    'update_waiting': {'waiting_id', 'status', 'note', 'expected_version', 'request_key'},
    'manage_subscription_reminder': {'action', 'asset_id', 'reminder_id', 'reminder_type', 'lead_days', 'threshold_value', 'currency', 'expected_version', 'request_key'},
    'manage_event_tracking': {'event_id', 'handled', 'expected_version', 'expected_revision', 'request_key'},
}
GROUPS = ('overdue', 'quiet', 'waiting', 'needs_more', 'received')


def identity_key(identity):
    principal, profile = identity.get('principal'), identity.get('profile')
    if identity.get('authenticated') is not True or not isinstance(principal, str) or not principal.strip():
        raise ApiError(401, 'AUTH_REQUIRED', 'Trusted principal required')
    if profile is not None and not isinstance(profile, str):
        raise ApiError(403, 'INVALID_PROFILE', 'Trusted profile must be a stable identifier')
    return principal, profile


class SocketCoreTasks:
    """Native CoreClient tool adapter; new tool registration is an I0 patch.

    Existing commands use the actual Core socket tool API. There is no invented
    HTTP upstream. Each client must point at that principal/profile's Core store.
    """
    def __init__(self, clients):
        self.clients = dict(clients)

    def call(self, operation, payload, identity):
        client = self.clients.get(identity_key(identity))
        if client is None:
            raise ApiError(403, 'CORE_SCOPE_DENIED', 'No authorized Core socket binding')
        response = client.tool(operation, payload)
        if response.get('status') not in ('ok', 'empty'):
            raise ApiError(503, 'CORE_UNAVAILABLE', response.get('error') or 'Core unavailable', response)
        return response['data']


def project(data):
    items = []
    def item(kind, original_id, record, title, done, **extra):
        items.append(dict(id=kind + ':' + str(original_id), domain=kind, original_id=original_id,
                          title=title, done=done, version=record['version'], record=record, **extra))
    for task in data['tasks']:
        item('task', task['task_id'], task, task['title'], task['status'] == 'done',
             due_at=task['due_at'], due_kind=task['due_kind'], updated_at=task['updated_at'])
    groups = {w['waiting_id']: group for group in GROUPS for w in data['waiting_groups'][group]}
    for waiting in data['waiting']:
        item('waiting', waiting['waiting_id'], waiting, waiting['subject'], waiting['status'] == 'done',
             group=groups.get(waiting['waiting_id']), restore_status=waiting.get('restore_status', 'waiting'),
             updated_at=waiting['updated_at'])
    for event in data['events']:
        item('event', event['event_id'], event, event['title'], event['tracking']['handled'],
             state_revision=event['tracking']['state_revision'], updated_at=event['updated_at'])
    assets = {a['asset_id']: a for a in data['subscriptions']['assets']}
    for reminder in data['reminders']:
        if reminder['reminder_type'] != 'renewal' or reminder['status'] == 'cancelled':
            continue
        asset = assets.get(reminder['asset_id'])
        if asset is None:
            raise ApiError(502, 'INVALID_CORE_RESPONSE', 'Reminder asset is missing')
        item('subscription', reminder['reminder_id'], reminder, asset['service_name'] + ' 续费提醒',
             reminder['status'] == 'paused', asset_id=asset['asset_id'], renewal_at=asset['renewal_at'],
             asset_version=asset['version'], updated_at=reminder['updated_at'])
    # Closed entries stay available for reopening after a full page reload.
    items.sort(key=lambda row: (row['domain'], row['original_id']))
    return {'items': items, 'waiting_groups': data['waiting_groups'], 'as_of': data['as_of']}


class TasksAdapter:
    def __init__(self, core=None):
        self.core = core

    def call(self, operation, payload, identity):
        identity_key(identity)
        if self.core is None:
            raise ApiError(503, 'CORE_UNAVAILABLE', 'Trusted Core task binding is unavailable')
        try:
            result = self.core.call(operation, payload, identity)
        except PermissionError as error:
            raise ApiError(403, 'CORE_SCOPE_DENIED', str(error)) from error
        except ValueError as error:
            raise ApiError(400, 'INVALID_COMMAND', str(error)) from error
        if not isinstance(result, dict):
            raise ApiError(502, 'INVALID_CORE_RESPONSE', 'Expected an authoritative Core receipt')
        return result

    def read(self, identity):
        return project(self.call('get_task_tracking', {}, identity))

    def command(self, operation, payload, identity):
        identity_key(identity)
        task_session = None
        if isinstance(payload, dict) and 'session_id' in payload:
            if operation not in ('record_task', 'complete_task', 'reopen_task', 'snooze', 'reschedule_task', 'update_task') or not getattr(self.core, '_c1_inbox_enabled', False):
                raise ApiError(400, 'INVALID_COMMAND', 'Session binding is unavailable')
            payload = dict(payload)
            task_session = payload.pop('session_id')
            if not isinstance(task_session, str) or not task_session:
                raise ApiError(400, 'INVALID_COMMAND', 'Session binding must be a nonempty string')
        if operation not in FIELDS or not isinstance(payload, dict) or set(payload) - FIELDS[operation]:
            raise ApiError(400, 'INVALID_COMMAND', 'Unknown command/fields; identity is host-bound')
        if task_session is not None:
            identity = dict(identity, _c1_task_session=task_session)
        if not isinstance(payload.get('request_key'), str) or not payload['request_key'].strip():
            raise ApiError(400, 'REQUEST_KEY_REQUIRED', 'Stable request_key required')
        changing = operation not in ('record_task', 'record_waiting') and not (
            operation == 'manage_subscription_reminder' and payload.get('action') == 'create')
        if changing and (type(payload.get('expected_version')) is not int or payload['expected_version'] < 1):
            raise ApiError(400, 'VERSION_REQUIRED', 'expected_version required')
        if operation == 'manage_subscription_reminder' and payload.get('action') == 'list':
            raise ApiError(400, 'INVALID_COMMAND', 'Use the items read for reminder policies')
        # Keep applied=False, reason, current record/version intact.
        return self.call(operation, payload, identity)

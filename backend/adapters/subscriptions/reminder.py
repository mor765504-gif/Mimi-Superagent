"""One iteration using Core's existing jobs queue and a caller-authorized notifier.

`call` is CoreClient.subscriptions (or an in-process local test service).
`notify(payload)` must use payload.event_key as its idempotency key and return
{status: sent|failed|unknown, message_id?: str}. Exceptions/timeouts are unknown,
not a definite failure. Transport authorization/configuration belongs to the caller;
this module has no default external transport or credential reader.
"""


def run_once(call, notify):
    job = call('lease', {})
    if job is None:
        return {'status': 'idle'}
    token = {'job_id': job['id'], 'attempt_id': job['attempt_id']}
    prepared = call('prepare', token)
    if not prepared['send']:
        return {'status': 'skipped', 'reason': prepared['reason']}
    try:
        result = notify(prepared['notification'])
    except Exception:
        result = {'status': 'unknown'}
    return call('finish', dict(token, result=result))


def _display(value):
    return ' '.join(str(value).split()) if value is not None else '未知'


def _project_task(core_port, payload):
    """Persist an internal reminder, using the worker event key as task idempotency."""
    reminder, asset = payload['reminder'], payload['asset']
    service = _display(asset['service_name'])
    if reminder['reminder_type'] == 'renewal':
        title = '订阅续订提醒：' + service
        notes = '续订日期：%s；提前提醒：%s 天。' % (
            _display(asset.get('renewal_at')), reminder['lead_days'])
    elif reminder['reminder_type'] == 'balance':
        balance = payload['balance']
        title = '订阅余额提醒：' + service
        notes = '当前余额：%s %s；提醒阈值：%s %s。' % (
            balance['original_value'], balance['original_currency'],
            reminder['threshold_value'], reminder['currency'])
    else:
        raise ValueError('unsupported subscription reminder type')
    response = core_port.tool('record_task', {
        'title': title,
        # Show it in the existing today/overdue brief at the reminder boundary,
        # rather than delaying visibility until the future renewal date.
        'due': reminder['due_at'],
        'notes': notes + '\n这是一条内部提醒；不会自动续费、购买或付款。\n' + payload['event_key'],
        'origin': 'subscription_reminder',
        'request_key': payload['event_key'],
    })
    # Core can return unavailable even after a command ran (e.g. response
    # validation failed). Absence of a durable task receipt is not definite failure.
    if not isinstance(response, dict) or response.get('status') != 'ok':
        return {'status': 'unknown'}
    data = response.get('data')
    if not isinstance(data, dict):
        return {'status': 'unknown'}
    accepted = data.get('applied') is True or (
        data.get('applied') is False and data.get('reason') == 'already_recorded')
    task = data.get('task')
    task_id = task.get('task_id') if isinstance(task, dict) else None
    if not (accepted and isinstance(task_id, str) and task_id.strip()
            and task.get('origin') == 'subscription_reminder'):
        return {'status': 'unknown'}
    # Core record_task defaults to MOVABLE. Internal reminders must not consume
    # assumed 60-minute work or generate planner overloads. Only modify our own
    # projection, and fence against concurrent user changes with expected_version.
    if task.get('kind') != 'FIXED' and task.get('status') == 'open':
        updated = core_port.tool('update_task', {
            'task_id': task_id, 'expected_version': task['version'], 'kind': 'FIXED',
        })
        if not isinstance(updated, dict) or updated.get('status') != 'ok':
            return {'status': 'unknown'}
        receipt = updated.get('data')
        fixed = receipt.get('task') if isinstance(receipt, dict) else None
        if not (isinstance(fixed, dict) and receipt.get('applied') is True
                and fixed.get('task_id') == task_id and fixed.get('kind') == 'FIXED'
                and fixed.get('origin') == 'subscription_reminder'):
            return {'status': 'unknown'}
    elif task.get('kind') != 'FIXED' and task.get('status') != 'done':
        return {'status': 'unknown'}
    # A previously completed projection is already durable and must stay done.
    # This is an internal projection receipt, never a Lark/phone send receipt.
    return {'status': 'sent', 'message_id': 'core-task:' + task_id}


def project_due_reminders(core_port):
    """Project at most one due reminder to Core tasks; no credentials or sends.

    Core owns the due clock, leases, version fences and notification receipts.
    The worker's ``sent`` status means persisted task projection for this entry;
    callers see ``projected`` to distinguish it from external delivery. Unknown
    outcomes are not automatically resent, matching the existing worker policy.
    """
    try:
        if not callable(getattr(core_port, 'tool', None)):
            return {'status': 'unavailable', 'reason': 'task_port_required'}
        result = run_once(core_port.subscriptions, lambda payload: _project_task(core_port, payload))
        if result['status'] == 'sent':
            return dict(result, status='projected')
        return result
    except Exception as exc:
        # No private exception text or payload in the tick summary.
        return {'status': 'error', 'error': type(exc).__name__}

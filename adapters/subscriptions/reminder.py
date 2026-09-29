"""One iteration using Core's existing jobs queue and an authorized notifier.

`call` is CoreClient.subscriptions (or an in-process local test service).
`notify(payload)` must use payload.event_key as its idempotency key and return
{status: sent|failed|unknown, message_id?: str}. Exceptions/timeouts are unknown,
not a definite failure. The caller owns transport authorization/configuration;
this module has no default external transport or credentials.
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

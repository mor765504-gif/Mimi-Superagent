"""Local socket wire format and agy stream-json event interpretation.

Socket: one JSON object per line in each direction. A connection owns at most one
agy process; closing the connection ends it. Requests:

    {"op": "session_start", "model": <allowlisted id>, "schema": <object>}
    {"op": "session_turn", "prompt": <text>, "timeout": <seconds>}
    {"op": "session_close"}
    {"op": "infer_once", "model": ..., "schema": ..., "prompt": ..., "timeout": ...}

Replies are {"ok": true, ...} or {"ok": false, "error": <ERRORS member>}. The
caller never supplies argv, cwd, tools, agent or environment.

agy event field names below come from the 1.1.8+ release notes (`init`,
`step_update`, terminal `result`, `cache_read_tokens`) and the 1.2.10 note
(exit code 3 + `AGY_ERROR` line). Exact key spellings are UNACCEPTED until a
live `selftest` capture; all interpretation is kept in this module.
"""
import json

MAX_LINE = 1024 * 1024
ERRORS = ('invalid_request', 'model_not_allowed', 'busy', 'no_session', 'session_exists',
          'region', 'quota', 'auth', 'timeout', 'agent_error', 'process_exited')

# Gemini's location refusal ("User location is not supported for the API use."; agy 1.2.17:
# "... not eligible for Gemini Code Assist ... not currently available in your location.") and
# similar wording. Nothing ran, so the gateway may retry through region_proxy.
REGION_MARKERS = ('location is not supported', 'available in your location', 'unsupported location',
                  'not available in your country',
                  'not available in your region', 'region is not supported', 'unsupported_country',
                  'unsupported region')
QUOTA_MARKERS = ('resource_exhausted', 'quota', 'usage limit', 'rate limit', '429')
AUTH_MARKERS = ('unauthenticated', 'not logged in', 'not signed in', 'sign in', 'login required',
                'keyring', 'secret service', 'credential', '401')


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False) + '\n').encode()


def decode(line):
    if len(line) > MAX_LINE:
        raise ValueError('line too large')
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError('object required')
    return value


def classify(text):
    """Map provider error text to a fixed reason; never echo the text itself."""
    lowered = (text or '').lower()
    if any(m in lowered for m in REGION_MARKERS):
        return 'region'
    if any(m in lowered for m in QUOTA_MARKERS):
        return 'quota'
    if any(m in lowered for m in AUTH_MARKERS):
        return 'auth'
    return 'agent_error'


def _count(value):
    return value if type(value) is int and value >= 0 else None


def usage(event):
    raw = next((event[k] for k in ('usage', 'stats', 'token_usage') if isinstance(event.get(k), dict)), {})
    pick = lambda *keys: next((_count(raw.get(k)) for k in keys if _count(raw.get(k)) is not None), None)
    return {'input_tokens': pick('input_tokens', 'prompt_tokens'),
            'output_tokens': pick('output_tokens', 'completion_tokens'),
            'cache_read_tokens': pick('cache_read_tokens', 'cached_tokens')}


def is_result(event):
    return event.get('event') == 'result'


def result_reply(event, model):
    """Terminal `result` event -> socket reply. Errors carry only a fixed reason.

    agy 1.2.17 (verified live): {"event": "result", "result": {"status": "SUCCESS"|"ERROR",
    "response": str, "error": str, "usage": {...}}}.
    """
    event = event.get('result') if isinstance(event.get('result'), dict) else {}
    if event.get('status') not in (None, 'SUCCESS'):
        event = dict(event, is_error=True)
    error = event.get('error')
    failed = (event.get('is_error') is True or error not in (None, '', {})
              or event.get('subtype') not in (None, 'success'))
    if failed:
        detail = json.dumps(error) if not isinstance(error, str) else error
        return {'ok': False, 'error': classify(detail + ' ' + str(event.get('subtype') or ''))}
    text = next((event[k] for k in ('result', 'response', 'text', 'output') if isinstance(event.get(k), str)), None)
    structured = next((event[k] for k in ('structured_output', 'structured', 'json')
                       if isinstance(event.get(k), dict)), None)
    if text is None and structured is None:
        return {'ok': False, 'error': 'agent_error'}
    return {'ok': True, 'text': text, 'structured': structured, 'usage': usage(event),
            'model': event.get('model') if isinstance(event.get('model'), str) else model}

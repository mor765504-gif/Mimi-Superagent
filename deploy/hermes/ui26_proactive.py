"""Daily-limited suggestions through the existing Hermes session chat API.

The trusted scheduler provides proposal_id, prompt and an allowed session. The
native session API has no POST idempotency; Core reserves before the call and
retains uncertain outcomes across restarts. No model/run/session authority here.
"""
import json
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


class HermesSessionClient:
    def __init__(self, base_url, *, headers=None, opener=urlopen):
        parsed = urlsplit(base_url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.query or parsed.fragment or parsed.username:
            raise ValueError('Configured Hermes HTTP base URL required')
        self.base_url, self.headers, self._open = base_url.rstrip('/'), headers or {}, opener

    def suggest(self, session_id, prompt):
        request = Request(self.base_url + '/api/sessions/' + quote(session_id, safe='') + '/chat',
                          data=json.dumps({'message': prompt}, ensure_ascii=False).encode(),
                          headers={**self.headers, 'Content-Type': 'application/json'}, method='POST')
        with self._open(request, timeout=120) as response:
            result = json.load(response)
        # Native _run_agent may rotate sessions; validate the effective ID's
        # shape, not equality with the requested ID (pinned api_server:3344-3352).
        if (not isinstance(result, dict) or result.get('object') != 'hermes.session.chat.completion'
                or not isinstance(result.get('session_id'), str) or not result['session_id'].strip()
                or not isinstance(result.get('message'), dict)
                or result['message'].get('role') != 'assistant'
                or not isinstance(result['message'].get('content'), str) or not result['message']['content'].strip()):
            raise ValueError('Hermes did not return a completed nonempty suggestion')
        return result


class ProactiveConsumer:
    def __init__(self, preferences, hermes):
        self.preferences, self.hermes = preferences, hermes

    def propose(self, identity, *, proposal_id, session_id, prompt):
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True
                or not isinstance(identity.get('principal'), str)
                or session_id not in identity.get('allowed_sessions', [])):
            raise PermissionError('Trusted principal and allowed Hermes session required')
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError('Actual suggestion prompt required')
        principal = identity['principal']
        decision = self.preferences.begin_effect(principal, identity.get('profile'), 'proactive', proposal_id,
                                                  {'session_id': session_id, 'prompt': prompt})
        if not decision['allowed']:
            return decision
        try:
            receipt = self.hermes.suggest(session_id, prompt)
        except Exception:
            self.preferences.finish_effect(principal, 'proactive', proposal_id, 'unknown',
                                            {'code': 'HERMES_OUTCOME_UNKNOWN'})
            raise
        self.preferences.finish_effect(principal, 'proactive', proposal_id, 'succeeded', receipt)
        return {**decision, 'status': 'succeeded', 'proposal_id': proposal_id, 'hermes_receipt': receipt}

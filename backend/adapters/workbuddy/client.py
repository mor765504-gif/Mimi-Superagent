"""Injected transport and host codecs; all wire names are host-owned."""
from dataclasses import dataclass, field
from collections.abc import Mapping
from typing import Callable, Protocol

from adapters.capability_contracts import CapabilityResult
from .auth import AuthorizationError, SCOPE_READ, SCOPE_INVOKE, _https_url


@dataclass(frozen=True, repr=False)
class Endpoint:
    method: str
    url: str
    encode: Callable
    decode: Callable
    # Host-owned inverse projection of encoded send data to text/target/workdir_ref.
    # None means the request already uses the internal semantic representation.
    request_effect: Callable | None = None

    def __repr__(self):
        return 'Endpoint(<host-owned>)'


@dataclass(frozen=True)
class TransportResponse:
    status_code: int
    body: object = field(repr=False)


class TransportPort(Protocol):
    def request(self, method, url, *, headers, data) -> TransportResponse: ...


def _result(status, data=None, gap=None):
    return CapabilityResult(status, data, (), (gap,) if gap else (), (), None)


class WorkBuddyClient:
    def __init__(self, binding, *, token_manager, transport):
        if token_manager.binding is not binding and token_manager.binding != binding:
            raise ValueError('token manager binding mismatch')
        self.binding = binding
        self._tokens, self._transport = token_manager, transport

    def __repr__(self):
        return 'WorkBuddyClient(<host-owned>)'

    def preflight(self, operation):
        if (not _https_url(self.binding.redirect_uri) or not self.binding.client_id
                or not _https_url(self.binding.authorize_url) or not _https_url(self.binding.token_url)):
            return _result('unavailable', gap='host_binding_unconfigured')
        endpoint = self.binding.endpoints.get(operation)
        if endpoint is None or not _https_url(endpoint.url):
            return _result('unavailable', gap='endpoint_unconfigured')
        scope = SCOPE_INVOKE if operation in ('send', 'cancel') else SCOPE_READ
        try:
            self._tokens.access_token(scope)
        except AuthorizationError:
            return _result('needs_authorization', gap='scope_authorization_required')
        return _result('ok')

    def _call(self, operation, parameters, *, before_send=None):
        if operation == 'send' and before_send is None:
            return _result('needs_authorization', gap='approval_unavailable')
        ready = self.preflight(operation)
        if ready.status != 'ok':
            return ready
        endpoint = self.binding.endpoints[operation]
        scope = SCOPE_INVOKE if operation in ('send', 'cancel') else SCOPE_READ
        try:
            token = self._tokens.access_token(scope)
            headers = {'Authorization': 'Bearer ' + token}
            data = endpoint.encode(parameters)
            # Token locks, refresh and host encoding must finish before approval is checked.
            if operation == 'send':
                project_effect = getattr(endpoint, 'request_effect', None)
                effect = project_effect(data) if project_effect is not None else data
                denied = before_send(effect)
                if denied is not None:
                    return denied
            response = self._transport.request(endpoint.method, endpoint.url,
                                               headers=headers, data=data)
            if response.status_code >= 500:
                return _result('unknown', gap='provider_response_unknown')
            data = endpoint.decode(response.body)
            if not isinstance(data, Mapping):
                return _result('unknown', gap='invalid_provider_response')
            data = self._tokens.public_projection(data)
            gap = data.get('gap')
            known_gaps = ('device_offline', 'query_unsupported', 'app_not_approved', 'task_not_found',
                          'local_permission_required')
            if gap in known_gaps:
                return _result('unknown' if gap == 'task_not_found' else 'unavailable', gap=gap)
            if response.status_code in (401,):
                return _result('needs_authorization', gap='provider_authorization_required')
            if not 200 <= response.status_code < 300:
                return _result('unknown', gap='provider_request_failed')
            if gap:
                return _result('unknown', gap='unrecognized_provider_gap')
            return _result('ok', data=data)
        except AuthorizationError:
            return _result('needs_authorization', gap='scope_authorization_required')
        except Exception:
            return _result('unknown', gap='provider_response_unknown')
        # BaseException, including asyncio.CancelledError, intentionally propagates.

    def get_assistant_status(self):
        return self._call('status', {})

    def list_history(self, cursor=None):
        return self._call('history', {'cursor': cursor})

    def get_task(self, provider_job_id):
        return self._call('task', {'provider_job_id': provider_job_id})

    def list_artifacts(self, provider_job_id):
        return self._call('artifacts', {'provider_job_id': provider_job_id})

    def _send_message(self, text, *, target, workdir_ref):
        return self._call('send', {'text': text, 'target': target, 'workdir_ref': workdir_ref})

    def _send_approved_message(self, text, *, target, workdir_ref, before_send):
        return self._call('send', {'text': text, 'target': target, 'workdir_ref': workdir_ref},
                          before_send=before_send)

    def _request_cancel(self, provider_job_id):
        return self._call('cancel', {'provider_job_id': provider_job_id})

"""Bailian protocol boundary; all I/O goes through a required injected transport.

The host supplies a scoped secret_reader(ref) -> {key, provider, region,
workspace_id}. A key string alone cannot prove regional/account binding.
workspace_id=None explicitly binds the default workspace and omits its header.
usage_sink.reserve(...) must be idempotent by attempt_id, return a reservation
reference, and reject an unauthorized/exhausted budget. No default paid budget.
Endpoint/model capabilities must still be verified by AUTH-2 before live use.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field
import json
import time
import re
import uuid
from urllib.parse import urlsplit
import httpx

from adapters.capability_contracts import HOST_BINDING_FIELDS
from adapters.multimodal.intake import is_safe_fetch_target

_REGION_HOSTS = {
    'cn-beijing': 'dashscope.aliyuncs.com',
    'ap-southeast-1': 'dashscope-intl.aliyuncs.com',
    'us-east-1': 'dashscope-us.aliyuncs.com',
}
_HOST_FIELDS = HOST_BINDING_FIELDS | {
    'provider', 'region', 'workspace_id', 'openai_base_url', 'dashscope_base_url',
    'allowed_model_ids', 'data_policy', 'budget_ref', 'binding', 'api_key',
    'DASHSCOPE_API_KEY', 'base_url', 'endpoint', 'headers', 'model', 'model_id',
}


@dataclass(frozen=True)
class BailianBinding:
    provider: str
    region: str
    workspace_id: str | None
    openai_base_url: str
    dashscope_base_url: str
    allowed_model_ids: tuple[str, ...]
    credential_ref: str = field(repr=False)
    data_policy: tuple[str, ...]
    budget_ref: str = field(repr=False)

    def __post_init__(self):
        # Host-owned category/model allowlists; no wildcard/fallback policy.
        object.__setattr__(self, 'allowed_model_ids', tuple(self.allowed_model_ids))
        object.__setattr__(self, 'data_policy', tuple(self.data_policy))


class BailianError(Exception):
    """Only fixed error codes, never provider bodies, request objects or keys."""
    def __init__(self, gap, status='unavailable', *, ambiguous=False, sent=False):
        self.gap, self.status, self.ambiguous, self.sent = gap, status, ambiguous, sent
        super().__init__(gap)


def _validate_binding(binding):
    if not isinstance(binding, BailianBinding) or binding.provider != 'bailian':
        raise BailianError('invalid_provider_binding')
    if ((binding.workspace_id is not None and
         not (isinstance(binding.workspace_id, str) and binding.workspace_id.strip()))
            or not all(isinstance(value, str) and value.strip() for value in
                       (binding.credential_ref, binding.budget_ref))):
        raise BailianError('incomplete_host_binding', 'needs_authorization')
    expected = _REGION_HOSTS.get(binding.region)
    for base, path in ((binding.openai_base_url, '/compatible-mode/v1'),
                       (binding.dashscope_base_url, '')):
        try:
            parsed = urlsplit(base)
            valid = (expected is not None and parsed.scheme == 'https' and parsed.hostname == expected
                     and parsed.port in (None, 443) and parsed.username is None and parsed.password is None
                     and parsed.path.rstrip('/') == path and not parsed.query and not parsed.fragment
                     and not any(ord(char) <= 32 for char in base))
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise BailianError('region_endpoint_mismatch', 'needs_authorization')
    for values in (binding.allowed_model_ids, binding.data_policy):
        if not values or not all(isinstance(value, str) and value.strip() for value in values):
            raise BailianError('incomplete_host_binding', 'needs_authorization')


def _has_binding(value):
    if isinstance(value, Mapping):
        return bool(set(value) & _HOST_FIELDS) or any(_has_binding(child) for child in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_binding(child) for child in value)
    return False


def _redact(value, key):
    if isinstance(value, str):
        return value.replace(key, '[redacted]')
    if isinstance(value, dict):
        return {str(name).replace(key, '[redacted]'): _redact(child, key) for name, child in value.items()}
    if isinstance(value, list):
        return [_redact(child, key) for child in value]
    return value


def _reject_constant(value):
    raise ValueError('nonfinite_json')


def quota_exhausted(value):
    """Classify bounded provider diagnostics; never return their private text."""
    if not isinstance(value, Mapping):
        return False
    error = value.get('error')
    fields = [value.get('code'), value.get('message')]
    if isinstance(error, Mapping):
        fields += [error.get('code'), error.get('message'), error.get('type')]
    elif isinstance(error, str):
        fields.append(error)
    text = ' '.join(v for v in fields if isinstance(v, str)).lower()
    # AllocationQuota/Throttling quota codes are treated conservatively as an
    # exhausted free allowance, even if the diagnostic lacks "exceeded".
    return bool(re.search(r'quota|arrearage|insufficient[ _-]?(?:quota|balance)|'
                          r'quota.*(?:exceed|exhaust|deplet)|(?:exceed|exhaust).*quota|'
                          r'payment[ _-]?required|balance.*insufficient', text))


def is_bailian_oss_target(url):
    """Beijing official OSS only, without userinfo, alternate ports or redirects.

    Confirm exact bucket/region and DNS/connected-IP behavior in C0 canary.
    Never allow arbitrary user-provided hosting domains.
    """
    try:
        parsed = urlsplit(url)
        return (is_safe_fetch_target(url) and parsed.scheme == 'https'
                and parsed.port in (None,443) and parsed.username is None and parsed.password is None
                and bool(re.fullmatch(r'[a-z0-9][a-z0-9-]*\.oss-cn-beijing\.aliyuncs\.com',parsed.hostname or '')))
    except (ValueError,TypeError):
        return False


class BailianClient:
    def __init__(self, binding, transport, secret_reader, usage_sink):
        if transport is None:
            raise BailianError('injected_transport_required')
        self.binding, self.secret_reader, self.usage_sink = binding, secret_reader, usage_sink
        self._transport = transport

    def close(self):
        self._transport.close()

    def _exchange(self, method, url, *, headers=None, body=None, deadline=None, clock=time.monotonic):
        # httpx.Client emits the full URL at INFO, including signed query args.
        # Use its transport API directly, without ambient auth/proxy defaults,
        # automatic redirects/retries or URL logging. Host transports must keep
        # logging credential-free and enforce DNS/connected-IP egress policy.
        timeout = 30.0
        if deadline is not None:
            remaining = deadline-clock()
            if remaining <= 0: raise TimeoutError('asr_wait_timeout')
            timeout = min(timeout, remaining/4)
        request = httpx.Request(method, url, headers=headers, json=body,
            extensions={'timeout': dict.fromkeys(('connect','read','write','pool'),timeout)})
        return self._transport.handle_request(request)

    def _binding(self, binding):
        _validate_binding(binding)
        if binding != self.binding:
            raise BailianError('host_binding_mismatch', 'needs_authorization')

    def _validate_task(self, task, binding, asynchronous):
        self._binding(binding)
        if not isinstance(task, Mapping):
            raise BailianError('invalid_provider_task')
        model = task.get('model_id')
        if model not in binding.allowed_model_ids:
            raise BailianError('model_not_allowed')
        if asynchronous != (model == 'qwen3-asr-flash-filetrans'):
            raise BailianError('model_protocol_mismatch')
        if task.get('data_category') not in binding.data_policy:
            raise BailianError('data_policy_denied', 'needs_authorization')
        if not all(isinstance(task.get(name), str) and task[name].strip() for name in ('task_ref', 'attempt_id')):
            raise BailianError('trusted_task_binding_required', 'needs_authorization')
        payload = task.get('payload')
        if not isinstance(payload, Mapping):
            raise BailianError('invalid_provider_payload')
        if _has_binding(payload):
            raise BailianError('host_binding_in_payload', 'needs_authorization')
        # JSON round-trip validates ordinary wire values before reserving/key access.
        error = None
        try:
            body = json.loads(json.dumps(dict(payload), allow_nan=False))
        except (ValueError, TypeError):
            error = BailianError('invalid_provider_payload')
        if error:
            raise error
        body['model'] = model
        return body

    def validate(self, task, binding, *, asynchronous=False):
        """No I/O, secret reading or budget reservation; safe before hosting audio."""
        self._validate_task(task, binding, asynchronous)

    def _prepare(self, task, binding, asynchronous):
        body = self._validate_task(task, binding, asynchronous)
        guard = getattr(self._transport, 'authorize_request', None)
        if callable(guard):
            guard()  # Free-only policy is checked before reserving or reading a key.
        reservation = None
        try:
            reserve = self.usage_sink.reserve
            kwargs = dict(task_ref=task['task_ref'], attempt_id=task['attempt_id'],
                          budget_ref=binding.budget_ref, model_id=task['model_id'])
            if 'audio_seconds' in task and callable(getattr(self.usage_sink, 'reserve_audio', None)):
                reserve = self.usage_sink.reserve_audio
                kwargs['audio_seconds'] = task['audio_seconds']
            reservation = reserve(**kwargs)
        except BailianError:
            raise
        except Exception:
            pass
        if not isinstance(reservation, str) or not reservation:
            raise BailianError('budget_unavailable', 'needs_authorization')
        claim = getattr(self.usage_sink, 'claim_dispatch', None)
        if callable(claim):
            claim(task['attempt_id'])
        return body

    def _credential(self, binding):
        credential = None
        try:
            credential = self.secret_reader(binding.credential_ref)
        except Exception:
            pass
        if not isinstance(credential, Mapping):
            raise BailianError('scoped_credential_required', 'needs_authorization')
        if any(name not in credential or credential[name] != getattr(binding, name)
               for name in ('provider', 'region', 'workspace_id')):
            raise BailianError('credential_binding_mismatch', 'needs_authorization')
        key = credential.get('key')
        if not isinstance(key, str) or not key or any(ord(char) <= 32 or ord(char) >= 127 for char in key):
            raise BailianError('credential_unavailable', 'needs_authorization')
        return key

    def _send(self, method, url, binding, *, body=None, asynchronous=False, deadline=None, clock=time.monotonic):
        key = self._credential(binding)
        headers = {'Authorization': 'Bearer ' + key}
        if binding.workspace_id is not None:
            headers['X-DashScope-WorkSpace'] = binding.workspace_id
        if asynchronous:
            headers['X-DashScope-Async'] = 'enable'
            if str((body or {}).get('input', {}).get('file_url', '')).startswith('oss://'):
                headers['X-DashScope-OssResourceResolve'] = 'enable'
        error, result, response = None, None, None
        try:
            response = self._exchange(method, url, headers=headers, body=body, deadline=deadline, clock=clock)
            code = response.status_code
            diagnostic = None
            if not 200 <= code < 300:
                content = bytearray()
                for chunk in response.iter_bytes(chunk_size=4096):
                    if deadline is not None and clock() >= deadline: raise TimeoutError('asr_wait_timeout')
                    content.extend(chunk)
                    if len(content) > 65536:
                        break
                if len(content) <= 65536:
                    try:
                        diagnostic = json.loads(content)
                    except (ValueError, UnicodeError):
                        diagnostic = {'message': content.decode('utf-8', errors='replace')}
            if code == 402 or quota_exhausted(diagnostic):
                error = BailianError('budget_exhausted', 'needs_authorization')
            elif code in (401, 403, 404):
                error = BailianError('credential_unavailable' if code == 401 else 'model_permission_denied',
                                     'needs_authorization' if code == 401 else 'unavailable')
            elif code >= 500 or code in (408,):
                error = BailianError('provider_response_unknown', 'unknown', ambiguous=True)
            elif not 200 <= code < 300:
                error = BailianError('provider_request_rejected', 'failed')
            else:
                content = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if deadline is not None and clock() >= deadline: raise TimeoutError('asr_wait_timeout')
                    content.extend(chunk)
                    if len(content) > 8 * 1024 * 1024:
                        raise ValueError('provider_response_too_large')
                result = json.loads(content, parse_constant=_reject_constant)
                if not isinstance(result, dict):
                    error = BailianError('provider_response_invalid', 'unknown', ambiguous=True)
                else:
                    result = _redact(result, key)
                    rejection = result.get('error') or result.get('code')
                    if quota_exhausted(result) or quota_exhausted(result.get('output')):
                        error = BailianError('budget_exhausted', 'needs_authorization')
                    elif rejection:
                        code = rejection.get('code') if isinstance(rejection, dict) else rejection
                        if code in ('ModelNotFound', 'InvalidModel', 'AccessDenied', 'ModelAccessDenied'):
                            error = BailianError('model_permission_denied')
                        elif code in ('InvalidApiKey', 'Unauthorized'):
                            error = BailianError('credential_unavailable', 'needs_authorization')
                        else:
                            error = BailianError('provider_request_rejected', 'failed')
        except BailianError as caught:
            error = caught
        except Exception:
            error = BailianError('provider_response_unknown', 'unknown', ambiguous=True)
        finally:
            # No persisted key or exception chaining to a transport request/body.
            key = None
            headers.clear()
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
        if error:
            error.sent = error.gap not in ('free_quota_guard_unverified', 'provider_target_denied')
            if error.gap == 'budget_exhausted' and callable(getattr(self.usage_sink, 'block_quota', None)):
                try:
                    self.usage_sink.block_quota()
                except Exception:
                    pass  # A damaged ledger also denies future reservations.
            raise error
        return result

    def request(self, task, binding):
        """Synchronous OpenAI-compatible request; returns sanitized provider JSON."""
        body = self._prepare(task, binding, False)
        return self._send('POST', binding.openai_base_url.rstrip('/') + '/chat/completions', binding, body=body)

    def upload_temporary(self, source, binding):
        """DashScope policy -> private temporary OSS object; caller reserves first.

        Protocol candidate follows the official temporary-file upload flow. No
        cached official upload snapshot exists here; C0 must confirm these fields,
        expiry, billing and qwen filetrans support before production acceptance.
        No automatic retries, redirect following, public bucket or third-party host.
        """
        self._binding(binding)
        if binding.region != 'cn-beijing':
            raise BailianError('temporary_upload_region_unverified', 'needs_authorization')
        if (not isinstance(source, Mapping) or not isinstance(source.get('content'),bytes)
                or not source['content'] or len(source['content']) > 100*1024*1024
                or source.get('mime') not in ('audio/wav','audio/mpeg','audio/flac','audio/ogg','application/ogg')
                or not re.fullmatch(r'[A-Za-z0-9_-]+\.(wav|mp3|flac|ogg)',source.get('filename',''))):
            raise BailianError('authorized_upload_source_invalid', 'needs_authorization')
        policy = self._send('GET', binding.dashscope_base_url.rstrip('/') +
            '/api/v1/uploads?action=getPolicy&model=qwen3-asr-flash-filetrans', binding)
        data = policy.get('data')
        if (not isinstance(data,dict) or not is_bailian_oss_target(data.get('upload_host'))
                or not isinstance(data.get('upload_dir'),str)
                or not re.fullmatch(r'[A-Za-z0-9_/-]+',data['upload_dir'])
                or any(p in ('','..','.') for p in data['upload_dir'].split('/'))
                or data.get('x_oss_object_acl') != 'private'
                or data.get('x_oss_forbid_overwrite') not in ('true',True)
                or any(not isinstance(data.get(k),str) or not data[k] for k in
                       ('policy','signature','oss_access_key_id'))):
            raise BailianError('temporary_upload_policy_invalid','needs_authorization')
        key = data['upload_dir'] + '/' + uuid.uuid4().hex + '.' + source['filename'].rsplit('.',1)[1]
        fields = {'OSSAccessKeyId':data['oss_access_key_id'], 'Signature':data['signature'],
            'policy':data['policy'], 'key':key, 'x-oss-object-acl':'private',
            'x-oss-forbid-overwrite':'true', 'success_action_status':'200'}
        response = None
        error = None
        try:
            request = httpx.Request('POST',data['upload_host'],data=fields,
                files={'file':(source['filename'],source['content'],source['mime'])},
                extensions={'timeout':{'connect':30.0,'read':60.0,'write':300.0,'pool':30.0}})
            response = self._transport.handle_request(request)
            if not 200 <= response.status_code < 300:
                diagnostic = bytearray()
                for chunk in response.iter_bytes(chunk_size=4096):
                    diagnostic.extend(chunk)
                    if len(diagnostic)>65536: break
                try:
                    parsed = json.loads(diagnostic) if len(diagnostic)<=65536 else None
                except (ValueError,UnicodeError): parsed = None
                if response.status_code==402 or quota_exhausted(parsed):
                    error = BailianError('budget_exhausted','needs_authorization',sent=True)
                    block = getattr(self.usage_sink,'block_quota',None)
                    if callable(block):
                        try: block()
                        except Exception: pass
                else:
                    error = BailianError('temporary_upload_failed','failed',sent=True)
        except Exception:
            error = BailianError('temporary_upload_unknown','unknown',ambiguous=True,sent=True)
        finally:
            if response is not None: response.close()
            fields.clear()
        if error: raise error
        return 'oss://' + key

    def submit(self, task, binding):
        """Reserve once for upload + submit; polls/download never reserve again."""
        body = self._prepare(task, binding, True)
        source_reader = task.get('upload_source')
        if source_reader is not None:
            if not callable(source_reader):
                raise BailianError('authorized_upload_source_invalid','needs_authorization')
            try:
                source = source_reader()
            except Exception:
                raise BailianError('authorized_upload_source_unavailable','needs_authorization') from None
            body['input'] = {'file_url': self.upload_temporary(source, binding)}
        return self._send('POST', binding.dashscope_base_url.rstrip('/') +
                          '/api/v1/services/audio/asr/transcription', binding, body=body, asynchronous=True)

    def poll(self, provider_job_id, binding, *, deadline=None, clock=time.monotonic):
        """GET the same provider task; never reserve/submit another model call."""
        self._binding(binding)
        if not isinstance(provider_job_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', provider_job_id):
            raise BailianError('invalid_provider_job_id')
        return self._send('GET', binding.dashscope_base_url.rstrip('/') + '/api/v1/tasks/' + provider_job_id, binding, deadline=deadline, clock=clock)

    def fetch_result(self, result_url, binding, *, max_bytes=8 * 1024 * 1024,
                     expected_mime='application/json', deadline=None, clock=time.monotonic):
        """Bounded result bytes without provider credentials or redirect following.

        Only the C0-verified Beijing result host may upgrade HTTP to HTTPS.
        The signed path/query stays intact and is never logged here.
        Host transport MUST also enforce DNS/connected-IP egress constraints;
        M1 lexical guards alone do not protect against DNS rebinding.
        """
        self._binding(binding)
        if (not is_safe_fetch_target(result_url)
                or type(max_bytes) is not int or max_bytes < 1 or expected_mime != 'application/json'):
            raise BailianError('unsafe_result_target', 'needs_authorization')
        parsed = urlsplit(result_url)
        if (parsed.scheme == 'http' and binding.region == 'cn-beijing' and parsed.port is None
                and re.fullmatch(r'dashscope-result-bj\.oss-cn-beijing\.aliyuncs\.com',
                                 parsed.hostname or '')):
            result_url = parsed._replace(scheme='https').geturl()
        elif parsed.scheme != 'https':
            raise BailianError('unsafe_result_target', 'needs_authorization')
        error, content, response = None, bytearray(), None
        try:
            response = self._exchange('GET', result_url, deadline=deadline, clock=clock)
            if response is not None:
                code = response.status_code
                mime = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
                if code in (403, 404, 410):
                    error = BailianError('result_url_expired', 'partial')
                elif not 200 <= code < 300:
                    error = BailianError('result_download_failed', 'partial')
                elif mime != expected_mime:
                    error = BailianError('result_mime_mismatch', 'partial')
                elif int(response.headers.get('content-length', '0')) > max_bytes:
                    error = BailianError('result_too_large', 'partial')
                else:
                    for chunk in response.iter_bytes(chunk_size=min(65536, max_bytes + 1)):
                        if deadline is not None and clock() >= deadline: raise TimeoutError('asr_wait_timeout')
                        content.extend(chunk)
                        if len(content) > max_bytes:
                            error = BailianError('result_too_large', 'partial')
                            break
                    if error is None:
                        parsed = json.loads(content, parse_constant=_reject_constant)
                        if not isinstance(parsed, dict):
                            error = BailianError('result_content_invalid', 'partial')
        except (ValueError, UnicodeError):
            error = BailianError('result_content_invalid', 'partial')
        except Exception:
            error = BailianError('result_download_failed', 'partial')
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
        if error:
            raise error
        return bytes(content)

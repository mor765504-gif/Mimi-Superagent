"""Thin U05 routes over the existing, trusted Core memory service protocol.

I0 injects app.services['mimi_memory'] = MemoryBackend.socket(path, grants).
The socket and grants never come from a request. See CONTRACT.md for fields.
"""
from __future__ import annotations

from copy import deepcopy


class MemoryError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class MemoryBackend:
    def __init__(self, client, grants):
        self.client = client
        self.grants = deepcopy(grants)
        seen = set()
        for grant in self.grants:
            if (set(grant) != {'principal', 'profile', 'owner_ref', 'scope', 'selector', 'read', 'write'}
                    or any(not isinstance(grant[k], str) or not grant[k].strip()
                           for k in ('principal', 'profile', 'owner_ref', 'scope', 'selector'))
                    or type(grant['read']) is not bool or type(grant['write']) is not bool):
                raise ValueError('invalid_memory_host_grant')
            binding = tuple(grant[k] for k in ('principal', 'profile', 'scope'))
            if binding in seen:
                raise ValueError('duplicate_memory_host_grant')
            seen.add(binding)

    @classmethod
    def socket(cls, socket_path, grants):
        from assisthub_core.core_protocol import CoreClient
        return cls(CoreClient(socket_path), grants)

    def allowed(self, identity):
        if not identity.get('authenticated') or not isinstance(identity.get('principal'), str):
            raise MemoryError(401, 'AUTH_REQUIRED', '请先登录')
        grants = [g for g in self.grants if (g['principal'], g['profile']) ==
                  (identity['principal'], identity.get('profile')) and g['read']]
        if not grants:
            raise MemoryError(403, 'SCOPE_DENIED', '当前身份没有可读记忆范围')
        return grants

    def grant(self, identity, scope, write=False):
        matches = [g for g in self.allowed(identity) if g['scope'] == scope]
        if len(matches) != 1 or (write and not matches[0]['write']):
            raise MemoryError(403, 'SCOPE_DENIED', '此记忆范围不可读或不可写')
        return matches[0]

    def snapshot(self, identity, scope):
        grant = self.grant(identity, scope)
        snapshot = self.client.memory('get_memory_snapshot', {}, selector=grant['selector'])
        if (not isinstance(snapshot, dict) or snapshot.get('owner_ref') != grant['owner_ref']
                or snapshot.get('scope') != scope
                or not isinstance(snapshot.get('scope_revision'), str)
                or not snapshot['scope_revision'].isascii() or not snapshot['scope_revision'].isdecimal()
                or not isinstance(snapshot.get('facts'), list) or not isinstance(snapshot.get('tombstones'), list)):
            raise MemoryError(502, 'INVALID_SNAPSHOT', '记忆权威返回了不一致的数据')
        for row in snapshot['facts']:
            if (row.get('owner_ref') != grant['owner_ref'] or row.get('scope') != scope
                    or not isinstance(row.get('context_id'), str)
                    or not isinstance(row.get('subject_key'), str)
                    or not isinstance(row.get('summary'), str)
                    or type(row.get('version')) is not int or row['version'] < 1):
                raise MemoryError(502, 'INVALID_SNAPSHOT', '记忆事实与绑定不一致')
        return snapshot

    def mutate(self, identity, action, body):
        if not isinstance(body, dict):
            raise MemoryError(400, 'INVALID_ARGUMENTS', '需要 JSON 对象')
        fields = {'scope', 'subject_key', 'request_key', 'expected_version', 'expected_scope_revision'}
        if action == 'remember':
            fields.add('summary')
        if set(body) != fields:
            raise MemoryError(400, 'INVALID_ARGUMENTS', '记忆参数不完整或包含不受信的绑定')
        grant = self.grant(identity, body['scope'], write=True)
        for key in ('subject_key', 'request_key', 'expected_scope_revision'):
            if not isinstance(body[key], str) or not body[key].strip():
                raise MemoryError(400, 'INVALID_ARGUMENTS', '需要主题、请求键和版本')
        if (not body['expected_scope_revision'].isascii() or not body['expected_scope_revision'].isdecimal()
                or type(body['expected_version']) is not int
                or body['expected_version'] < (0 if action == 'remember' else 1)):
            raise MemoryError(400, 'INVALID_ARGUMENTS', '版本格式不正确')
        if action == 'remember' and (not isinstance(body['summary'], str)
                or not 0 < len(' '.join(body['summary'].split())) <= 500):
            raise MemoryError(400, 'INVALID_ARGUMENTS', '记忆内容需为 1–500 个字符')
        args = {k: v for k, v in body.items() if k != 'scope'}
        if action == 'remember':
            args['lifecycle'] = 'active'
        operation = 'upsert_context' if action == 'remember' else 'withdraw_context'
        try:
            receipt = self.client.memory(operation, args, selector=grant['selector'])
        except Exception as exc:
            # A timed-out command may already have committed. Preserve the key
            # and reconcile by reading; never report this as unapplied.
            code = getattr(exc, 'code', None)
            receipt = {'applied': False if code in ('SERVICE_REJECTED', 'BAD_REQUEST') else None,
                       'reason': code if code in ('SERVICE_REJECTED', 'BAD_REQUEST') else 'outcome_unknown',
                       'context': None}
        if (not isinstance(receipt, dict) or 'applied' not in receipt
                or (receipt['applied'] is not None and type(receipt['applied']) is not bool)):
            receipt = {'applied': None, 'reason': 'outcome_unknown', 'context': None}
        context = receipt.get('context')
        if context is not None and (not isinstance(context, dict)
                or context.get('owner_ref') != grant['owner_ref'] or context.get('scope') != grant['scope']):
            receipt = {'applied': None, 'reason': 'invalid_receipt_binding', 'context': None}
        result = dict(receipt=receipt, snapshot=None, readback='unavailable',
                      request_key=body['request_key'])
        try:
            result['snapshot'] = self.snapshot(identity, body['scope'])
            result['readback'] = 'current'
        except Exception:
            # The acknowledged commit survives a readback outage.
            pass
        return result


def register(app):
    def backend():
        service = app.services.get('mimi_memory')
        if not isinstance(service, MemoryBackend):
            raise MemoryError(503, 'MEMORY_UNAVAILABLE', '记忆服务尚未绑定')
        return service

    def response(fn):
        def handle(request):
            try:
                return fn(request)
            except MemoryError as exc:
                return exc.status, {'error': {'code': exc.code, 'message': str(exc)}}
            except Exception:
                return 503, {'error': {'code': 'MEMORY_UNAVAILABLE', 'message': '当前记忆权威不可用'}}
        return handle

    @app.route('GET', '/api/features/mimi_memory/scopes')
    @response
    def scopes(request):
        return {'scopes': [{k: grant[k] for k in ('scope', 'read', 'write')}
                           for grant in backend().allowed(request.auth)]}

    @app.route('GET', '/api/features/mimi_memory/snapshot')
    @response
    def snapshot(request):
        values = request.query.get('scope', [])
        if len(values) != 1:
            raise MemoryError(400, 'SCOPE_REQUIRED', '请选择一个可读记忆范围')
        return backend().snapshot(request.auth, values[0])

    @app.route('POST', '/api/features/mimi_memory/remember')
    @response
    def remember(request):
        return backend().mutate(request.auth, 'remember', request.json)

    @app.route('POST', '/api/features/mimi_memory/forget')
    @response
    def forget(request):
        return backend().mutate(request.auth, 'forget', request.json)

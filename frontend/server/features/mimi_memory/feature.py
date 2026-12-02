"""Thin U05 routes over the existing, trusted Core memory service protocol.

I0 injects app.services['mimi_memory'] = MemoryBackend.socket(path, grants).
The socket and grants never come from a request. See CONTRACT.md for fields.
"""
from __future__ import annotations

import re
from copy import deepcopy

from deploy.hermes.privacy_gateway.adapters import DEFAULT_REGEX_PATTERNS


_SECRET_LABEL = re.compile(
    r'''(?ix)(?:\b[\w-]*api[ _-]*keys?\b|(?:API|接口)[ ]*(?:密钥|秘钥))['"]?\s*'''
    r'''(?:[:=：]|\bis\b)\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;，；"']+)'''
)
_CARD_CODE = re.compile(
    r'''(?ix)(?:\b(?:cvv2?|cvc2?|cid|card[ _-]*security[ _-]*code|security[ _-]*code)\b'''
    r'''|安全码|卡片验证码|信用卡验证码)['"]?\s*(?:[:=：-]|\bis\b)?\s*'''
    r'''['"]?\d(?:[ \t-]?\d){2,3}(?!\d)['"]?'''
)
_CARD_NUMBER = re.compile(r'(?<!\d)\d(?:[\s\u2010-\u2015-]*\d){12,18}(?!\d)')
_PRIVATE_KEY = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)',
    re.DOTALL,
)
_PATTERNS = (_PRIVATE_KEY, _SECRET_LABEL, _CARD_CODE, _CARD_NUMBER, *(
    re.compile(DEFAULT_REGEX_PATTERNS[label])
    for label in ('API_KEY', 'SECRET', 'JWT', 'BEARER_TOKEN')
))


def _redact_memory_text(text):
    for pattern in _PATTERNS:
        text = pattern.sub('[REDACTED]', text)
    return text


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
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True
                or not isinstance(identity.get('principal'), str)):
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
            if (not isinstance(row, dict) or row.get('owner_ref') != grant['owner_ref'] or row.get('scope') != scope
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
        # Reject sensitive new identifiers. Withdrawal can still address an
        # existing legacy subject and remove its content.
        identifiers = ('subject_key', 'request_key') if action == 'remember' else ('request_key',)
        if any(_redact_memory_text(args[key]) != args[key] for key in identifiers):
            raise MemoryError(400, 'SENSITIVE_IDENTIFIER', '记忆主题和请求键不能包含敏感数据')
        if action == 'remember':
            args['lifecycle'] = 'active'
            args['summary'] = ' '.join(_redact_memory_text(args['summary']).split())[:500]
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

    def import_four_layer_memories(self, identity, entries, *, migration_id, idempotency_key=None):
        """Append 4-layer classified memories into the existing Core memory store (single DB, deduplicated)."""
        import hashlib
        writable = [g for g in self.allowed(identity) if g['write']]
        if not writable:
            raise MemoryError(403, 'SCOPE_DENIED', '当前身份没有可写记忆范围')
        grant = writable[0]
        scope = grant['scope']
        snap = self.snapshot(identity, scope)
        scope_rev = snap['scope_revision']
        existing_norms = {' '.join(str(row.get('summary') or '').split()).lower() for row in snap['facts']}
        existing_keys = {str(row.get('subject_key') or '') for row in snap['facts']}

        layer_tags = {
            'layer_a_source': 'L1:Source',
            'layer_b_reading_record': 'L2:Reading',
            'layer_c_derived_knowledge': 'L3:Knowledge',
            'layer_d_published_skill': 'L4:Skill',
        }
        imported = []
        deduplicated = []
        skipped = []
        layer_counts = {k: 0 for k in layer_tags}
        req_seed = idempotency_key or migration_id
        if any(_redact_memory_text(str(key)) != str(key) for key in (migration_id, req_seed)):
            raise MemoryError(400, 'SENSITIVE_IDENTIFIER', '导入请求键不能包含敏感数据')

        for idx, entry in enumerate(entries or ()):
            if isinstance(entry, dict):
                raw_summary = str(entry.get('summary') or '').strip()
                layer = str(entry.get('layer') or 'layer_c_derived_knowledge')
                source_client = str(entry.get('source_client') or 'migration')
            else:
                raw_summary = str(entry or '').strip()
                layer = 'layer_c_derived_knowledge'
                source_client = 'migration'
            if layer not in layer_tags:
                layer = 'layer_c_derived_knowledge'
            if not raw_summary:
                skipped.append({'index': idx, 'reason': 'empty'})
                continue
            if _redact_memory_text(source_client) != source_client:
                skipped.append({'index': idx, 'reason': 'sensitive_identifier'})
                continue
            # Filter before truncation, deduplication or receipt construction.
            raw_summary = _redact_memory_text(raw_summary)
            tag = layer_tags[layer]
            tagged_summary = raw_summary if raw_summary.startswith(f'[{tag}]') else f'[{tag}] {raw_summary}'
            tagged_summary = ' '.join(tagged_summary.split())[:500]
            norm = tagged_summary.lower()
            raw_norm = ' '.join(raw_summary.split()).lower()
            digest = hashlib.sha256(f'{source_client}:{layer}:{raw_norm}'.encode('utf-8')).hexdigest()[:16]
            subject_key = f'mig:{source_client}:{layer}:{digest}'

            if norm in existing_norms or raw_norm in existing_norms or subject_key in existing_keys:
                deduplicated.append({'subject_key': subject_key, 'layer': layer, 'summary': tagged_summary})
                continue

            req_key = f'mig-mem:{req_seed}:{digest}:{idx}'[:120]
            res = self.mutate(identity, 'remember', {
                'scope': scope,
                'subject_key': subject_key,
                'summary': tagged_summary,
                'request_key': req_key,
                'expected_version': 0,
                'expected_scope_revision': scope_rev,
            })
            if res.get('snapshot') and isinstance(res['snapshot'].get('scope_revision'), str):
                scope_rev = res['snapshot']['scope_revision']
            receipt = res['receipt']
            if receipt['applied'] is not True:
                skipped.append({'index': idx, 'reason': receipt.get('reason') or 'write_unconfirmed'})
                if receipt['applied'] is None:
                    break
                continue
            ctx_obj = receipt.get('context') or {}
            imported.append({
                'scope': scope,
                'subject_key': subject_key,
                'context_id': ctx_obj.get('context_id'),
                'version': ctx_obj.get('version', 1),
                'layer': layer,
                'summary': tagged_summary,
                'migration_id': migration_id,
            })
            existing_norms.add(norm)
            existing_keys.add(subject_key)
            layer_counts[layer] += 1

        return {
            'scope': scope,
            'imported': imported,
            'deduplicated': deduplicated,
            'skipped': skipped,
            'layer_counts': layer_counts,
        }

    def retrieve_memories(self, identity, query='', *, layer=None, scope=None):
        """Retrieve memories across authorized scopes with optional query & 4-layer filter."""
        grants = self.allowed(identity)
        if scope is not None:
            grants = [g for g in grants if g['scope'] == scope]
            if not grants:
                raise MemoryError(403, 'SCOPE_DENIED', '此记忆范围不可读')
        layer_tags = {
            'layer_a_source': '[L1:Source]',
            'layer_b_reading_record': '[L2:Reading]',
            'layer_c_derived_knowledge': '[L3:Knowledge]',
            'layer_d_published_skill': '[L4:Skill]',
        }
        q = str(query or '').strip().lower()
        results = []
        for g in grants:
            snap = self.snapshot(identity, g['scope'])
            for row in snap['facts']:
                summary = str(row.get('summary') or '')
                detected_layer = 'layer_c_derived_knowledge'
                for lk, tag in layer_tags.items():
                    if tag in summary or f':{lk}:' in str(row.get('subject_key') or ''):
                        detected_layer = lk
                        break
                if layer and detected_layer != layer:
                    continue
                if q and q not in summary.lower() and q not in str(row.get('subject_key') or '').lower():
                    continue
                results.append({**row, 'layer': detected_layer})
        return {'query': query, 'layer': layer, 'count': len(results), 'items': results}

    def rollback_imported_memories(self, identity, imported_records, *, migration_id):
        """Withdraw ONLY memories created by `migration_id`, leaving pre-existing memories intact."""
        removed = []
        errors = []
        for rec in imported_records or ():
            if not isinstance(rec, dict):
                continue
            scope = rec.get('scope')
            subject_key = rec.get('subject_key')
            if not scope or not subject_key:
                continue
            try:
                snap = self.snapshot(identity, scope)
                match = next((f for f in snap['facts'] if f.get('subject_key') == subject_key), None)
                if match is None:
                    continue
                self.mutate(identity, 'forget', {
                    'scope': scope,
                    'subject_key': subject_key,
                    'request_key': f'mig-rb:{migration_id}:{subject_key}'[:120],
                    'expected_version': int(match['version']),
                    'expected_scope_revision': snap['scope_revision'],
                })
                removed.append(subject_key)
            except Exception as exc:
                errors.append({'subject_key': subject_key, 'error': str(exc)})
        return {'removed_subject_keys': removed, 'errors': errors}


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

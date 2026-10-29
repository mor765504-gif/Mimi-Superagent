"""Finance mount-v1 routes and optional trusted, caller-owned Core binding.

The configured enterprise_finance service implements call(operation, args, auth).
TrustedFinance is an in-process implementation; its context factory must fence
identity, policy, Core writer lock and transaction for the whole operation.
"""
from copy import deepcopy
import base64
import hashlib
import re
from server.app import Response
from server.shared.transport import ApiError


class HostFinance:
    """Connect the frozen privileged host operation via a trusted selector resolver."""
    def __init__(self, host_call, selector_for_auth):
        self.host_call, self.selector_for_auth = host_call, selector_for_auth

    def call(self, operation, args, auth):
        selector = self.selector_for_auth(auth)
        if not isinstance(selector, str) or not selector.strip():
            raise ApiError(503, 'FINANCE_SESSION_UNAVAILABLE', 'Trusted session binding unavailable')
        return self.host_call('enterprise_finance', dict(selector=selector, operation=operation, args=args))


class TrustedFinance:
    def __init__(self, context):
        self.context = context

    def call(self, operation, args, auth):
        with self.context(auth) as bound:
            # All these values and callbacks are host-supplied, never request JSON.
            customer, principal = bound['customer'], bound['principal']
            repo, resolve, permission = bound['repository'], bound['resolve_key'], bound['permission']
            if operation == 'list_materials':
                listing = bound.get('list_materials')
                if not callable(listing):
                    raise ApiError(503, 'MATERIAL_LIST_UNAVAILABLE', 'Material titles are not configured')
                return listing(customer, principal, permission)
            if operation == 'get_revision':
                document, revision = args['document_id'], args['revision']
                _allow(permission, customer, principal, document, 'read')
                key = resolve(customer, document)
                if not isinstance(key, str) or not key.strip() or key != key.strip():
                    raise ApiError(503, 'DOCUMENT_BINDING_UNAVAILABLE', 'Document binding unavailable')
                cells = repo.read_revision(key, revision)
                if not isinstance(cells, list):
                    raise ApiError(503, 'REVISION_FORMAT_UNAVAILABLE', 'Revision does not contain cells')
                cells = [dict(cell, document_id=document) for cell in cells]
                _allow(permission, customer, principal, document, 'read')
                return _success(dict(document_id=document, revision=revision, cells=cells))
            if operation == 'revise':
                from assisthub_core.enterprise_finance.jobs import edit_cell
                document = args['document_id']
                _allow(permission, customer, principal, document, 'write')
                key = resolve(customer, document)
                if not isinstance(key, str) or not key:
                    raise ApiError(503, 'DOCUMENT_BINDING_UNAVAILABLE', 'Document binding unavailable')
                edit = deepcopy(args)
                edit['document_id'] = key
                edit['cell']['document_id'] = key
                receipt = edit_cell(repo, edit)
                _allow(permission, customer, principal, document, 'write')
                receipt['document_id'] = document
                return _success(receipt)
            # Question interpretation and durable export are host capabilities;
            # no synthetic answers or process-local idempotency store.
            if operation == 'answer':
                from assisthub_core.enterprise_finance.answers import answer
                provider = bound.get('answer_provider')
                if not callable(provider):
                    raise ApiError(503, 'ANSWER_PROVIDER_UNAVAILABLE', 'Answer provider is not configured')
                selection = provider(customer, principal, deepcopy(args))
                document, fact_ids = selection['document_id'], selection['fact_ids']
                if not isinstance(selection.get('answer'), str):
                    raise ApiError(502, 'INVALID_ANSWER', 'Answer provider returned invalid text')
                from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader
                reader = SQLiteRevisionReader(repo, resolve, bound.get('evidence_job_key'))
                result = answer(reader, permission, customer=customer, principal=principal,
                                document=document, revision=args['revision'], fact_ids=fact_ids)
                citations = [source for fact in result['facts'] for source in fact['sources']]
                return _success(dict(revision=args['revision'], answer=selection['answer'], citations=citations))
            if operation == 'export':
                from assisthub_core.enterprise_finance.exports import export
                provider = bound.get('export_provider')
                if not callable(provider):
                    raise ApiError(503, 'EXPORT_PROVIDER_UNAVAILABLE', 'Export binding is not configured')
                # Host resolves the previously authorised answer and persists the
                # key-to-request association, under the same fenced context.
                selection = provider('resolve', customer, principal, deepcopy(args))
                from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader
                reader = SQLiteRevisionReader(repo, resolve, bound.get('evidence_job_key'))
                payload = export(reader, permission, customer=customer, principal=principal,
                                 document=selection['document_id'], revision=args['revision'],
                                 fact_ids=selection['fact_ids'])
                result = provider('commit', customer, principal, deepcopy(args), payload)
                _allow(permission, customer, principal, selection['document_id'], 'export')
                return _success(result)
            raise ApiError(400, 'INVALID_OPERATION', 'Unknown finance operation')


def _allow(permission, customer, principal, document, action):
    from assisthub_core.enterprise_finance.answers import _authorize
    _authorize(permission, customer, principal, document, action)


def _success(payload):
    return dict(version='c-f/1.0', outcome='success', payload=payload, reason=None)


def register(app):
    routes = {
        'list_materials': ('GET', '/api/features/enterprise_finance/materials', set()),
        'get_revision': ('POST', '/api/features/enterprise_finance/revision', {'document_id', 'revision'}),
        'revise': ('POST', '/api/features/enterprise_finance/revise', {'document_id', 'revision', 'cell', 'text', 'request_key'}),
        'answer': ('POST', '/api/features/enterprise_finance/answer', {'question', 'revision'}),
        'export': ('POST', '/api/features/enterprise_finance/export', {'revision', 'idempotencyKey'}),
    }
    def handler(operation, fields):
        def run(request):
            auth = request.auth
            if not auth.get('authenticated') or not auth.get('principal'):
                raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
            args = {} if operation == 'list_materials' else request.json
            if not isinstance(args, dict) or set(args) != fields:
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Invalid finance request fields')
            if request.query:
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Query parameters are not supported')
            service = app.services.get('enterprise_finance')
            if service is None or not callable(getattr(service, 'call', None)):
                raise ApiError(503, 'FINANCE_UNAVAILABLE', 'Finance service is not configured')
            try:
                result = service.call(operation, deepcopy(args), deepcopy(auth))
            except ApiError:
                raise
            except PermissionError:
                raise ApiError(403, 'FINANCE_DENIED', 'Finance authorization denied') from None
            except (ValueError, KeyError, TypeError):
                raise ApiError(409, 'FINANCE_REQUEST_REJECTED', 'Finance request or revision rejected') from None
            except Exception:
                raise ApiError(503, 'FINANCE_UNAVAILABLE', 'Finance service is unavailable') from None
            if (not isinstance(result, dict) or result.get('version') != 'c-f/1.0'
                    or result.get('outcome') not in ('success', 'denial', 'failure', 'unknown', 'conflict', 'processing')
                    or 'payload' not in result or 'reason' not in result):
                raise ApiError(502, 'INVALID_FINANCE_RESPONSE', 'Finance service returned an invalid response')
            if result['outcome'] == 'success':
                payload = result['payload']
                valid = result['reason'] is None
                if operation == 'list_materials':
                    valid = valid and isinstance(payload, list) and all(isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in ('document_id', 'revision', 'title')) for item in payload)
                elif operation == 'get_revision':
                    valid = valid and isinstance(payload, dict) and payload.get('document_id') == args['document_id'] and payload.get('revision') == args['revision'] and isinstance(payload.get('cells'), list)
                elif operation == 'revise':
                    valid = valid and isinstance(payload, dict) and payload.get('request_key') == args['request_key'] and payload.get('document_id') == args['document_id'] and payload.get('base_revision') == args['revision'] and type(payload.get('applied')) is bool and isinstance(payload.get('cell'), dict) and isinstance(args.get('cell'), dict) and all(payload['cell'].get(k) == args['cell'].get(k) and type(payload['cell'].get(k)) is int and payload['cell'][k] > 0 for k in ('page','table','row','column')) and isinstance(payload.get('revision'), str) and bool(payload['revision']) and ((payload['revision'] != args['revision']) if payload['applied'] else (payload['revision'] == args['revision']))
                elif operation == 'answer':
                    valid = valid and isinstance(payload, dict) and payload.get('revision') == args['revision'] and isinstance(payload.get('answer'), str) and isinstance(payload.get('citations'), list) and all(isinstance(c, dict) and c.get('revision') == args['revision'] and isinstance(c.get('document_id'), str) and bool(c['document_id']) and isinstance(c.get('text'), str) and c.get('verification_status') == 'unverified' and all(type(c.get(k)) is int and c[k] > 0 for k in ('page','table','row','column')) for c in payload['citations'])
                elif operation == 'export':
                    valid = valid and isinstance(payload, dict) and payload.get('revision') == args['revision'] and isinstance(payload.get('export_id'), str) and bool(payload['export_id'])
                if not valid:
                    raise ApiError(502, 'INVALID_FINANCE_RESPONSE', 'Finance success response does not match request')
            return result
        return run
    @app.route('GET', '/api/features/enterprise_finance/download')
    def download(request):
        if not request.auth.get('authenticated') or not request.auth.get('principal'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        values = request.query.get('export_id')
        if set(request.query) != {'export_id'} or not isinstance(values, list) or len(values) != 1 or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', values[0]):
            raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Invalid export identifier')
        service = app.services.get('enterprise_finance')
        if service is None or not callable(getattr(service, 'call', None)):
            raise ApiError(503, 'FINANCE_UNAVAILABLE', 'Finance service is not configured')
        try:
            result = service.call('download', {'export_id': values[0]}, deepcopy(request.auth))
            payload = result['payload']
            if result['version'] != 'c-f/1.0' or result['outcome'] != 'success' or result['reason'] is not None or payload['export_id'] != values[0] or not isinstance(payload['revision'], str) or not payload['revision']:
                raise ValueError('invalid receipt')
            data = base64.b64decode(payload['data'], validate=True)
            if len(data) > 16 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != payload['sha256']:
                raise ValueError('invalid payload')
        except ApiError:
            raise
        except PermissionError:
            raise ApiError(403, 'FINANCE_DENIED', 'Finance authorization denied') from None
        except Exception:
            raise ApiError(503, 'FINANCE_DOWNLOAD_UNAVAILABLE', 'Authorized export is unavailable') from None
        return Response(data, 'application/json', headers={'Content-Disposition':'attachment; filename="finance-export.json"'})
    for operation, (method, path, fields) in routes.items():
        app.route(method, path)(handler(operation, fields))

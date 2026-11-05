"""Finance mount-v1 routes and optional trusted, caller-owned Core binding.

The configured enterprise_finance service implements call(operation, args, auth).
TrustedFinance is an in-process implementation; its context factory must fence
identity, policy, Core writer lock and transaction for the whole operation.
"""
from copy import deepcopy
import base64
import hashlib
import re
import threading
import time
import uuid
from server.app import Response
from server.shared.transport import ApiError


class HostFinance:
    """Connect the frozen privileged host operation via a trusted selector resolver."""
    def __init__(self, host_call, selector_for_auth, *, approval_actions=None):
        self.host_call, self.selector_for_auth = host_call, selector_for_auth
        self.approval_actions = approval_actions

    def call(self, operation, args, auth):
        is_approval = operation in ('import_approve_read', 'import_approve_processing')
        if is_approval and (type(auth) is not dict or auth.get('authenticated') is not True or any(type(auth.get(k)) is not str or not auth[k].strip() or auth[k] != auth[k].strip() for k in ('principal','profile'))):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        try:
            selector = self.selector_for_auth(auth)
        except Exception as error:
            if is_approval:
                status = 403 if isinstance(error, PermissionError) or getattr(error, 'status', None) == 403 else 503
                raise ApiError(status, 'FINANCE_APPROVAL_UNAVAILABLE', 'Finance approval is unavailable') from None
            raise
        if not isinstance(selector, str) or not selector.strip():
            raise ApiError(503, 'FINANCE_SESSION_UNAVAILABLE', 'Trusted session binding unavailable')
        if is_approval:
            if type(args) is not dict or set(args) != {'request_id'} or type(args['request_id']) is not str or not args['request_id'] or args['request_id'] != args['request_id'].strip() or len(args['request_id']) > 256:
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Invalid finance request fields')
            admit = getattr(self.approval_actions, 'admit', None)
            if not callable(admit):
                raise ApiError(503, 'FINANCE_APPROVAL_UNAVAILABLE', 'Finance approval is unavailable')
            try:
                envelope = admit(selector=selector, operation=operation, request_id=args['request_id'], identity=deepcopy(auth))
                if type(envelope) is not dict or set(envelope) != {'payload','credential'} or type(envelope['payload']) is not dict or not envelope['credential']:
                    raise ValueError('invalid envelope')
                if self.selector_for_auth(deepcopy(auth)) != selector:
                    raise PermissionError('binding changed')
            except PermissionError:
                raise ApiError(403, 'FINANCE_DENIED', 'Finance authorization denied') from None
            except Exception as error:
                code = getattr(error, 'code', None)
                if code == 'SERVICE_REJECTED':
                    raise ApiError(403, 'FINANCE_DENIED', 'Finance authorization denied') from None
                if code == 'BAD_REQUEST':
                    raise ApiError(400, 'INVALID_FINANCE_REQUEST', '请求未通过校验，请刷新资料后重试') from None
                raise ApiError(503, 'FINANCE_APPROVAL_UNAVAILABLE', 'Finance approval is unavailable') from None
            args = {'request_id':args['request_id'], 'authenticated_action':deepcopy(envelope)}
        try:
            result = self.host_call('enterprise_finance', dict(selector=selector, operation=operation, args=args))
            if is_approval:
                # Do not relay arbitrary host data, selectors or signed action envelopes.
                if type(result) is not dict or set(result) != {'version','outcome','reason','payload'} or result.get('version') != 'c-f/1.0' or result.get('outcome') not in ('success','denial','failure','unknown','conflict','processing'):
                    raise ApiError(502, 'INVALID_FINANCE_RESPONSE', 'Invalid finance response')
                if result['outcome'] == 'success':
                    payload = result.get('payload')
                    if result['reason'] is not None or type(payload) is not dict or payload.get('request_id') != args['request_id'] or payload.get('state') not in ('AWAITING_READ','AWAITING_PROCESSING','APPROVED','UNKNOWN','COMPLETE','DENIED'):
                        raise ApiError(502, 'INVALID_FINANCE_RESPONSE', 'Invalid finance response')
                    safe = {'request_id':payload['request_id'],'state':payload['state']}
                    if payload['state'] == 'COMPLETE':
                        safe.update({k:payload.get(k) for k in ('document_id','revision','attempt','digest')})
                    result = dict(version='c-f/1.0',outcome='success',reason=None,payload=safe)
                else:
                    result = dict(version='c-f/1.0',outcome=result['outcome'],reason='审批结果未确认',payload=None)
            return result
        except ApiError as error:
            if is_approval:
                status = error.status if error.status in (400,403,502,503) else 503
                raise ApiError(status, 'FINANCE_APPROVAL_REJECTED', 'Finance approval is unavailable') from None
            raise
        except Exception as error:
            # The Core wire exposes finite codes; never forward its message or selector.
            code = getattr(error, 'code', None)
            if code == 'BAD_REQUEST':
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', '请求未通过校验，请刷新资料后重试') from None
            if code == 'SERVICE_REJECTED':
                raise ApiError(403, 'FINANCE_DENIED', 'Finance authorization denied') from None
            # An uncoded transport PermissionError can be an OS failure, not
            # an authorization decision. Local service contracts are separate.
            if isinstance(error, (PermissionError, ValueError, KeyError, TypeError)):
                raise RuntimeError('Finance host unavailable') from None
            raise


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


class ViewerBridge:
    """Short-lived UI capabilities, never exposing the Core handle."""
    def __init__(self, app):
        self.app=app; self.lock=threading.Lock(); self.entries={}
    def scope(self, auth):
        from server.features.enterprise_access.feature import HostAccess, _project
        access=self.app.services.get('enterprise_access'); service=self.app.services.get('enterprise_finance')
        if not isinstance(access,HostAccess) or not isinstance(service,HostFinance): raise ApiError(503,'VIEWER_UNAVAILABLE','原文服务未配置')
        if not auth.get('authenticated') or not auth.get('principal') or not auth.get('profile'): raise ApiError(401,'AUTH_REQUIRED','Trusted identity required')
        try:
            context=_project(access.read_context(auth),auth); selector=access.selector_for_auth(auth)
            if not isinstance(selector,str) or not selector or selector!=service.selector_for_auth(auth) or type(context.get('generation')) is not int: raise ValueError('scope unavailable')
        except Exception: raise ApiError(403,'VIEWER_DENIED','原文授权不可用') from None
        return (auth['principal'],auth['profile'],context['customer_id'],context['session_id'],context['generation'],selector)
    def call(self, auth, op, args):
        try:
            result=self.app.services['enterprise_finance'].call(op,args,deepcopy(auth))
            if type(result) is dict and result.get('outcome')=='denial':raise PermissionError('denied')
            if type(result) is not dict or set(result)!={'version','outcome','reason','payload'} or result['version']!='c-f/1.0' or result['outcome']!='success' or result['reason'] is not None or type(result['payload']) is not dict: raise ValueError('invalid host response')
            return result['payload']
        except PermissionError: raise ApiError(403,'VIEWER_DENIED','原文授权不可用') from None
        except ApiError as error:
            if error.status==400:raise ApiError(400,'INVALID_VIEWER_REQUEST','原文请求未通过校验，请刷新资料后重试') from None
            if error.status==403:raise ApiError(403,'VIEWER_DENIED','原文授权不可用') from None
            raise ApiError(503,'VIEWER_UNAVAILABLE','原文服务不可用') from None
        except Exception as error:
            if getattr(error,'code',None)=='SERVICE_REJECTED':raise ApiError(403,'VIEWER_DENIED','原文授权不可用') from None
            raise ApiError(503,'VIEWER_UNAVAILABLE','原文服务不可用') from None
    def expire(self, ident):
        with self.lock:row=self.entries.pop(ident,None)
        if row is not None:self.release(row)
    def release(self, entry):
        timer=entry.get('timer')
        if timer:timer.cancel()
        try:
            result=self.call(entry['auth'],'original_release',{'handle':entry['handle']})
            return set(result)=={'released'} and type(result['released']) is bool and result['released'] is True
        except Exception:return False
    def prune(self):
        now=time.monotonic();expired=[]
        with self.lock:
            for key,row in list(self.entries.items()):
                if row['until']<=now:expired.append(self.entries.pop(key))
        for row in expired:self.release(row)
    def open(self, auth, body):
        if type(body) is not dict or not (set(body)=={'document_id','revision','citation'} or (set(body)=={'document_id','revision','citation','evidence_kind'} and body['evidence_kind']=='cell')) or any(type(body.get(k)) is not str or not body[k] or body[k]!=body[k].strip() for k in ('document_id','revision')): raise ApiError(400,'INVALID_VIEWER_REQUEST','原文请求无效')
        citation=body['citation']
        if type(citation) is not dict or set(citation)!={'page','table','row','column'} or any(type(v) is not int or v<1 or v>9007199254740991 for v in citation.values()): raise ApiError(400,'INVALID_VIEWER_REQUEST','原文位置无效')
        self.prune();scope=self.scope(auth)
        with self.lock:
            if len(self.entries)>=128:raise ApiError(503,'VIEWER_UNAVAILABLE','原文容量已满')
        p=self.call(auth,'original_open',deepcopy(body))
        if set(p)!={'handle','document_id','revision','locator','mime','size','sha256','expires_in_s'} or not isinstance(p['handle'],str) or not p['handle'] or len(p['handle'])>512 or p['document_id']!=body['document_id'] or p['revision']!=body['revision'] or type(p['locator']) is not dict or set(p['locator'])!={'kind','page'} or p['locator']['kind']!='page' or type(p['locator']['page']) is not int or p['locator']['page']!=citation['page'] or p['mime']!='application/pdf' or type(p['size']) is not int or not 0<p['size']<=9007199254740991 or not isinstance(p['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',p['sha256']) or type(p['expires_in_s']) is not int or not 1<=p['expires_in_s']<=300:
            if isinstance(p.get('handle'),str) and p['handle']:
                try:self.call(auth,'original_release',{'handle':p['handle']})
                except ApiError:pass
            raise ApiError(502,'INVALID_VIEWER_RESPONSE','原文响应无效')
        row=dict(handle=p['handle'],auth=deepcopy(auth),scope=scope,until=time.monotonic()+p['expires_in_s'],size=p['size'])
        try:
            if self.scope(auth)!=scope:raise ApiError(403,'VIEWER_DENIED','身份已改变')
            with self.lock:
                if len(self.entries)>=128:raise ApiError(503,'VIEWER_UNAVAILABLE','原文容量已满')
                ident=uuid.uuid4().hex;self.entries[ident]=row
                timer=threading.Timer(p['expires_in_s'],self.expire,args=(ident,));timer.daemon=True;row['timer']=timer
                try:timer.start()
                except Exception:self.entries.pop(ident,None);raise
        except Exception:self.release(row);raise
        return dict(viewer_id=ident,document_id=p['document_id'],revision=p['revision'],locator=p['locator'],mime=p['mime'],size=p['size'],sha256=p['sha256'],expires_in_s=p['expires_in_s'])
    def get(self,auth,ident):
        if not isinstance(ident,str) or not re.fullmatch('[0-9a-f]{32}',ident):raise ApiError(400,'INVALID_VIEWER_REQUEST','原文标识无效')
        self.prune()
        with self.lock:row=self.entries.get(ident)
        if row is None:raise ApiError(403,'VIEWER_DENIED','原文已失效')
        if (auth.get('principal'),auth.get('profile')) != row['scope'][:2]:raise ApiError(403,'VIEWER_DENIED','身份不匹配')
        try:valid=self.scope(auth)==row['scope']
        except ApiError:valid=False
        if not valid:
            with self.lock:self.entries.pop(ident,None)
            self.release(row);raise ApiError(403,'VIEWER_DENIED','身份已改变')
        return row
    def close(self,auth,ident):
        row=self.get(auth,ident)
        with self.lock:self.entries.pop(ident,None)
        return {'closed':True,'released':self.release(row)}
    def read(self,auth,ident,offset,length):
        if type(offset) is not int or type(length) is not int or offset<0 or not 1<=length<=262144:raise ApiError(400,'INVALID_VIEWER_REQUEST','原文范围无效')
        row=self.get(auth,ident)
        if offset>=row['size']:raise ApiError(416,'INVALID_VIEWER_RANGE','原文范围无效')
        try:p=self.call(auth,'original_read',dict(handle=row['handle'],offset=offset,length=length))
        except ApiError:
            with self.lock:
                removed=self.entries.pop(ident,None)
            if removed is row:self.release(row)
            raise
        try:
            if set(p)!={'handle','offset','data_base64','total_bytes','eof'} or p['handle']!=row['handle'] or type(p['offset']) is not int or p['offset']!=offset or type(p['total_bytes']) is not int or p['total_bytes']!=row['size'] or type(p['eof']) is not bool:raise ValueError()
            if type(p['data_base64']) is not str or len(p['data_base64'])>4*((length+2)//3):raise ValueError()
            data=base64.b64decode(p['data_base64'],validate=True)
            if not 0<len(data)<=min(length,row['size']-offset) or p['eof']!=(offset+len(data)==row['size']):raise ValueError()
        except Exception:
            with self.lock:removed=self.entries.pop(ident,None)
            if removed is row:self.release(row)
            raise ApiError(502,'INVALID_VIEWER_RESPONSE','原文字节无效') from None
        if self.get(auth,ident) is not row:raise ApiError(403,'VIEWER_DENIED','身份已改变')
        return Response(data,'application/pdf',status=206,headers={'Content-Range':f'bytes {offset}-{offset+len(data)-1}/{row["size"]}'})


def register(app):
    viewer=ViewerBridge(app)
    def checked(request):
        if not request.auth.get('authenticated'):raise ApiError(401,'AUTH_REQUIRED','Trusted identity required')
        return request.auth
    @app.route('POST','/api/features/enterprise_finance/viewer/open')
    def viewer_open(request):
        if request.query:raise ApiError(400,'INVALID_VIEWER_REQUEST','原文请求无效')
        return viewer.open(checked(request),request.json)
    @app.route('POST','/api/features/enterprise_finance/viewer/close')
    def viewer_close(request):
        if request.query or type(request.json) is not dict or set(request.json)!={'viewer_id'}:raise ApiError(400,'INVALID_VIEWER_REQUEST','原文请求无效')
        return viewer.close(checked(request),request.json['viewer_id'])
    @app.route('GET','/api/features/enterprise_finance/viewer/read')
    def viewer_read(request):
        checked(request)
        if request.body or request.json is not None or set(request.query)!={'viewer_id','offset','length'} or any(type(v) is not list or len(v)!=1 for v in request.query.values()):raise ApiError(400,'INVALID_VIEWER_REQUEST','原文请求无效')
        ident=request.query['viewer_id'][0];offset=request.query['offset'][0];length=request.query['length'][0]
        if not re.fullmatch(r'0|[1-9][0-9]{0,15}',offset) or not re.fullmatch(r'[1-9][0-9]{0,5}',length):raise ApiError(400,'INVALID_VIEWER_REQUEST','原文范围无效')
        return viewer.read(request.auth,ident,int(offset),int(length))
    routes = {
        'list_materials': ('GET', '/api/features/enterprise_finance/materials', set()),
        'get_revision': ('POST', '/api/features/enterprise_finance/revision', {'document_id', 'revision'}),
        'revise': ('POST', '/api/features/enterprise_finance/revise', {'document_id', 'revision', 'cell', 'text', 'request_key'}),
        'revision_status': ('POST', '/api/features/enterprise_finance/revision/status', {'document_id','revision','request_key'}),
        'revision_resume': ('POST', '/api/features/enterprise_finance/revision/resume', {'document_id','revision','request_key'}),
        'import_prepare': ('POST', '/api/features/enterprise_finance/import/prepare', {'upload_key','request_key','pages'}),
        'import_approve_read': ('POST', '/api/features/enterprise_finance/import/approve_read', {'request_id'}),
        'import_approve_processing': ('POST', '/api/features/enterprise_finance/import/approve_processing', {'request_id'}),
        'import_commit': ('POST', '/api/features/enterprise_finance/import/commit', {'request_id'}),
        'import_status': ('POST', '/api/features/enterprise_finance/import/status', {'request_id'}),
        'answer': ('POST', '/api/features/enterprise_finance/answer', {'question', 'revision'}),
        'export': ('POST', '/api/features/enterprise_finance/export', {'revision', 'idempotencyKey'}),
    }
    def handler(operation, fields):
        def run(request):
            auth = request.auth
            if not auth.get('authenticated') or not auth.get('principal'):
                raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
            if operation in ('revision_status','revision_resume') and (type(auth.get('profile')) is not str or not auth['profile'].strip()):
                raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
            args = {} if operation == 'list_materials' else request.json
            if not isinstance(args, dict) or (set(args) != fields and not (operation=='import_status' and set(args)=={'upload_key','request_key','pages'})):
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Invalid finance request fields')
            if request.query:
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Query parameters are not supported')
            if operation in ('revision_status','revision_resume') and any(type(v) is not str or not v or v!=v.strip() or len(v)>256 for v in args.values()):
                raise ApiError(400, 'INVALID_FINANCE_REQUEST', 'Invalid recovery request')
            if operation.startswith('import_'):
                def ident(x): return type(x) is str and bool(x) and x==x.strip() and len(x)<=256
                if operation=='import_prepare' or (operation=='import_status' and 'upload_key' in args):
                    if not ident(args['upload_key']) or not ident(args['request_key']) or type(args['pages']) is not list or not 1<=len(args['pages'])<=128 or any(type(x) is not int or x<1 or x>9007199254740991 for x in args['pages']) or len(set(args['pages']))!=len(args['pages']): raise ApiError(400,'INVALID_FINANCE_REQUEST','Invalid import request')
                elif not ident(args['request_id']): raise ApiError(400,'INVALID_FINANCE_REQUEST','Invalid import request')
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
            if operation in ('revision_status','revision_resume') and (set(result)!={'version','outcome','reason','payload'} or result['outcome']!='success' or result['reason'] is not None):
                raise ApiError(502, 'INVALID_FINANCE_RESPONSE', 'Invalid recovery response')
            if result['outcome'] == 'success':
                payload = result['payload']
                valid = result['reason'] is None
                if operation == 'list_materials':
                    valid = valid and isinstance(payload, list) and all(isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in ('document_id', 'revision', 'title')) for item in payload)
                elif operation == 'get_revision':
                    valid = valid and isinstance(payload, dict) and payload.get('document_id') == args['document_id'] and payload.get('revision') == args['revision'] and isinstance(payload.get('cells'), list)
                elif operation == 'revise':
                    valid = valid and isinstance(payload, dict) and payload.get('request_key') == args['request_key'] and payload.get('document_id') == args['document_id'] and payload.get('base_revision') == args['revision'] and type(payload.get('applied')) is bool and isinstance(payload.get('cell'), dict) and isinstance(args.get('cell'), dict) and all(payload['cell'].get(k) == args['cell'].get(k) and type(payload['cell'].get(k)) is int and payload['cell'][k] > 0 for k in ('page','table','row','column')) and isinstance(payload.get('revision'), str) and bool(payload['revision']) and ((payload['revision'] != args['revision']) if payload['applied'] else (payload['revision'] == args['revision']))
                elif operation in ('revision_status','revision_resume'):
                    valid = valid and type(payload) is dict and set(payload)=={'document_id','revision','request_key','attempt','state','evidence_digest'} and all(payload[k]==args[k] for k in ('document_id','revision','request_key')) and type(payload['attempt']) is int and payload['attempt']==1 and ((payload['state']=='UNKNOWN' and payload['evidence_digest'] is None) or (payload['state']=='COMPLETE' and type(payload['evidence_digest']) is str and re.fullmatch('[0-9a-f]{64}',payload['evidence_digest']) is not None))
                elif operation.startswith('import_'):
                    valid = valid and type(payload) is dict and isinstance(payload.get('request_id'),str) and bool(payload['request_id']) and len(payload['request_id'])<=256 and payload.get('state') in ('AWAITING_READ','AWAITING_PROCESSING','APPROVED','UNKNOWN','COMPLETE','DENIED') and ('request_id' not in args or payload['request_id']==args['request_id'])
                    if valid and payload['state']=='COMPLETE': valid = all(isinstance(payload.get(k),str) and bool(payload[k]) for k in ('document_id','revision')) and type(payload.get('attempt')) is int and payload['attempt']>0 and isinstance(payload.get('digest'),str) and re.fullmatch('[0-9a-f]{64}',payload['digest']) is not None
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

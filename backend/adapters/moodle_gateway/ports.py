"""Host-owned G4 assembly. No credential discovery, local writer or fake send.

The Core owner must supply the named cache response described below and an
enqueue callable bound to its existing jobs.enqueue(Store, ...). The adapter
never opens a Store. Missing dependencies remain unavailable.
"""
import copy
import hashlib
import json
import os
import re
import time
import logging
from datetime import datetime, timezone
from pathlib import Path

from adapters.capability_contracts import MaterialRef
from assisthub_core.core_protocol import CoreClient, CoreUnavailable
from . import contract, mcp_server

ROOT = Path(__file__).resolve().parents[2]
READ_TOOLS = frozenset(('search_moodle', 'read_moodle',
                       'get_moodle_assignment_bundle', 'get_moodle_changes'))
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,254}')
_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


class CorePort:
    def __init__(self, client, *, host_ctx, host_client=None, environ=None,
                 job_enqueue=None, authority=None):
        self.client, self.host_client = client, host_client
        self.authority = authority
        self.host = {k: host_ctx[k] for k in ('owner_ref', 'account_ref', 'site_ref')}
        self.task_scope = host_ctx.get('scope')
        self.chat_ref = host_ctx.get('chat_ref')
        if any(not isinstance(v, str) or not v for v in self.host.values()):
            raise ValueError('Host identity required')
        env = os.environ if environ is None else environ
        self.staging_dir = env.get('ASSISTHUB_MATERIAL_STAGING_DIR')
        self.max_bytes = int(env.get('ASSISTHUB_MATERIAL_MAX_BYTES', 100*1024*1024))
        if self.max_bytes <= 0:
            raise ValueError('Invalid material limit')
        self.job_enqueue = job_enqueue

    def ingest(self, envelope):
        return self.client.ingest(envelope)

    def adopt_original(self, staging_ref, *, media_type, sha256, size):
        if not self.host_client or not self.staging_dir:
            raise CoreUnavailable('material_host_unconfigured')
        if not isinstance(staging_ref, str) or not staging_ref.startswith('staging:'):
            raise ValueError('Opaque staging reference required')
        parts = staging_ref[len('staging:'):].split('/')
        # G3 UUID is an opaque binding id, NOT a subdirectory. Only the final
        # basename is sent to I0-A; Core owns the actual private staging root.
        if len(parts) == 2 and _UUID.fullmatch(parts[0]):
            staged_name = parts[1]
        elif len(parts) == 1:
            staged_name = parts[0]
        else:
            raise ValueError('Invalid staging reference')
        if not _NAME.fullmatch(staged_name) or '..' in staged_name:
            raise ValueError('Invalid staged basename')
        if type(size) is not int or not 0 < size <= self.max_bytes:
            raise ValueError('Original byte limit exceeded')
        if not isinstance(sha256, str) or not re.fullmatch('[0-9a-f]{64}', sha256):
            raise ValueError('Original hash required')
        # G4 passes no original name or ObjectRef to this port. Keep the actual
        # host/source binding, without guessing the course/module identity.
        source_ref = dict(self.host, staging_ref=staging_ref)
        material = MaterialRef(source_ref=source_ref, revision=None, sha256=sha256,
            mime=media_type, original_name=None, blob_ref=sha256,
            fetched_at=datetime.now(timezone.utc).isoformat(), locators=(), kind='original')
        material.validate()
        receipt = self.host_client.service('materials', 'adopt_original', {
            'staged_name': staged_name, 'declared_mime': material.mime,
            'original_name': material.original_name, 'source_ref': material.source_ref})
        expected = {'sha256': sha256, 'media_type': media_type, 'bytes': size}
        if not isinstance(receipt, dict) or any(receipt.get(k) != v for k,v in expected.items()) or receipt.get('blob_ref') != sha256:
            raise ValueError('Adopt receipt integrity mismatch')
        return expected

    def _scope(self, bindings):
        if any(bindings.get(k) != v for k,v in self.host.items()):
            raise ValueError('Cross-owner/account/site response')

    def _identities(self, value):
        if isinstance(value, dict):
            for key, expected in self.host.items():
                if key in value and value[key] != expected:
                    raise ValueError('Cross-scope cached material')
            for child in value.values():
                self._identities(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                self._identities(child)

    def _read(self, tool, params):
        if tool not in READ_TOOLS:
            raise ValueError('Only named read tools allowed')
        from assisthub_core.tools.authority import CoreAuthorityProxy
        authority=self.authority or CoreAuthorityProxy(self.client.socket_path)
        identity=authority.require(self.client.binding_ref, ('school',tool))
        if (identity.principal != self.host['owner_ref'] or identity.account != self.host['account_ref'] or
                (self.task_scope is not None and identity.task_scope != self.task_scope)):
            raise PermissionError('moodle_current_binding_mismatch')
        self._identities(params)
        response = self.client.tool(tool, copy.deepcopy(dict(params, freshness='cached')))
        if not isinstance(response, dict) or response.get('status') not in ('ok','unknown','empty','unavailable'):
            raise ValueError('Invalid Core read response')
        if response['status'] == 'unavailable':
            raise CoreUnavailable('moodle_core_read_unavailable')
        data = response.get('data')
        if data is not None:
            if not isinstance(data, dict):
                raise ValueError('Scoped Core cache response required')
            self._scope(data)
            self._identities(data)
        return response

    def read_cached(self, tool, params, *, owner_ref, account_ref, site_ref):
        self._scope(dict(owner_ref=owner_ref, account_ref=account_ref, site_ref=site_ref))
        response = self._read(tool, params)
        data = response.get('data')
        if data is None:
            return None
        result = contract.validate_result(data['result'])
        as_of = response['as_of']
        observed = datetime.fromisoformat(as_of.replace('Z','+00:00'))
        if observed.tzinfo is None:
            raise ValueError('Cache observation timezone required')
        return {'result': result, 'as_of': as_of}

    def resolve_bundle(self, bundle_ref, owner_ref):
        if owner_ref != self.host['owner_ref'] or not isinstance(bundle_ref, str) or not bundle_ref:
            raise ValueError('Host-owned bundle reference required')
        # Internal named Core read: I0-B must accept this opaque persisted ref.
        response = self._read('get_moodle_assignment_bundle', {'bundle_ref':bundle_ref})
        data = response.get('data')
        if data is None:
            return None
        if data.get('bundle_ref') != bundle_ref:
            raise ValueError('Bundle reference mismatch')
        contract.validate_bundle(data['bundle'])
        return copy.deepcopy(data)

    def enqueue_job(self, kind, payload, dedupe_key):
        if kind != 'moodle_bundle' or not isinstance(payload, dict) or not isinstance(dedupe_key,str) or not dedupe_key:
            raise ValueError('Moodle job arguments required')
        self._scope(payload)
        self._identities(payload)
        if not isinstance(self.chat_ref,str) or not self.chat_ref:
            raise CoreUnavailable('moodle_job_chat_unconfigured')
        if payload.get('chat_ref') != self.chat_ref:
            raise ValueError('Moodle job host chat mismatch')
        if self.job_enqueue is None:
            raise CoreUnavailable('core_jobs_enqueue_unconfigured')
        job_id = self.job_enqueue(kind, copy.deepcopy(payload), dedupe_key=dedupe_key)
        if type(job_id) is not int or job_id <= 0:
            raise ValueError('Existing jobs enqueue receipt required')
        return {'job_ref':'job:'+str(job_id)}


class UnavailablePublisher:
    def publish(self, package_ref, delivery_binding):
        return {'status':'unavailable'}


# Keep the shared journal/readback protocol with gateway-only file limits.
from adapters.p34_host.documents import LarkDocuments, _message_route
from .limits import ORIGINAL_PART_MAX_BYTES
from .lark_transport import MoodleLarkHTTP


class MoodleLarkFiles(LarkDocuments):
    """Moodle originals over the existing ordinary file-message path/journal.

    Host constructs this with dedicated credential/state paths, or Core's
    systemd environment through from_environment (no credential file/copy).
    No recipient inference, new credentials or automatic resend mechanism.
    """
    TYPES = {'application/zip':'.zip', 'application/pdf':'.pdf',
        'application/epub+zip':'.epub', 'application/msword':'.doc',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document':'.docx',
        'application/vnd.ms-powerpoint':'.ppt',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation':'.pptx',
        'application/vnd.ms-excel':'.xls',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':'.xlsx',
        'text/plain':'.txt', 'text/csv':'.csv', 'application/octet-stream':'.bin'}

    def __init__(self, **kwargs):
        if kwargs.get('transport') is None: kwargs['transport'] = MoodleLarkHTTP()
        super().__init__(**kwargs)

    @classmethod
    def from_environment(cls, *, chat, state_dir, environ, transport=None):
        """Core's systemd-injected credentials stay in memory, never in state."""
        from adapters.p34_host.private import directory
        from adapters.notify.factory import backend_name, get_documents
        if backend_name(environ)=='wecom':
            return get_documents(chat=chat,state_dir=state_dir,environ=environ,source='moodle_gateway')
        if environ.get('FEISHU_DOMAIN') != 'lark':
            raise ValueError('lark_domain_required')
        values = {target: environ.get(source) for source, target in (
            ('FEISHU_APP_ID', 'P34_LARK_APP_ID'),
            ('FEISHU_APP_SECRET', 'P34_LARK_APP_SECRET'))}
        if any(not isinstance(v, str) or not v.strip() for v in values.values()):
            raise ValueError('lark_credentials_required')
        if not isinstance(chat, str) or not chat.strip():
            raise ValueError('current_chat_required')
        # Retain LarkDocuments' journal, cancellation and readback logic;
        # Its file-based constructor remains available to existing consumers.
        obj = cls.__new__(cls)
        obj.credentials, obj.chat = values, chat
        obj.root = directory(state_dir)
        obj.transport = transport if transport is not None else MoodleLarkHTTP()
        obj.cancelled = lambda: False
        return obj

    @classmethod
    def validate_file(cls, content, media_type, name):
        if media_type not in cls.TYPES:raise ValueError('unsupported_original_type')
        if not isinstance(content,bytes) or not 0<len(content)<=ORIGINAL_PART_MAX_BYTES:raise ValueError('original_file_limit')
        if not isinstance(name,str) or not 0<len(name)<=200 or name in ('.','..') or any(
            c in '/\\"' or ord(c)<32 or ord(c)==127 for c in name):raise ValueError('unsafe_original_name')

    def _request(self,method,path,**kwargs):
        auth=self.transport.request('POST','/auth/v3/tenant_access_token/internal',json_body={
            'app_id':self.credentials['P34_LARK_APP_ID'],'app_secret':self.credentials['P34_LARK_APP_SECRET']})
        token=auth.get('tenant_access_token')
        if auth.get('code')!=0 or not isinstance(token,str) or not token:raise ValueError('lark_auth_unavailable')
        # Cancellation can race with token retrieval. GET readback remains allowed.
        if method!='GET':self._check()
        r=self.transport.request(method,path,token=token,**kwargs)
        if method=='GET' and _message_route(path,resource=True):
            if not isinstance(r,bytes) or len(r)>ORIGINAL_PART_MAX_BYTES:raise ValueError('lark_resource_unconfirmed')
            return r
        if r.get('code')!=0 or not isinstance(r.get('data'),dict):raise ValueError('lark_operation_unconfirmed')
        return r['data']

    def upload_file(self, content, media_type, name, delivery_id):
        from adapters.p34_host.private import locked, load_json, write_json
        self.validate_file(content,media_type,name);self._check()
        path=self._path(delivery_id);sha=hashlib.sha256(content).hexdigest()
        with locked(self.root):
            if path.exists():
                state=load_json(path)
                if state['sha']!=sha or state['chat']!=self.chat:raise ValueError('upload_payload_conflict')
                return state['file_key']
            data=self._request('POST','/im/v1/files',file=(content,media_type,name))
            key=data.get('file_key')
            if not isinstance(key,str) or not key:raise ValueError('file_upload_unconfirmed')
            write_json(path,dict(chat=self.chat,sha=sha,file_key=key,status='uploaded',message_id=None))
            return key


class DocumentPublisher:
    """Host-bound original publisher; confirmed chat/file readback or unknown."""
    def __init__(self, documents, package_reader, delivery_binding):
        self.documents, self.package_reader = documents, package_reader
        self.binding = copy.deepcopy(delivery_binding)
        if not isinstance(self.binding, dict) or not self.binding.get('chat_ref') or documents.chat != self.binding['chat_ref']:
            raise ValueError('Host-bound current-chat publisher required')

    def publish(self, package_ref, delivery_binding):
        if delivery_binding != self.binding or self.documents.chat != self.binding['chat_ref']:
            raise ValueError('Host delivery binding mismatch')
        if not isinstance(package_ref,str) or not package_ref or package_ref.startswith(('/', '~')):
            raise ValueError('Opaque package reference required')
        package = self.package_reader(package_ref)
        media_type, content = package['media_type'], package['content']
        generic = callable(getattr(self.documents,'upload_file',None))
        if not generic and media_type not in ('application/pdf','application/epub+zip'):
            return {'status':'unavailable'}
        name = package.get('original_name') or ('moodle-originals'+MoodleLarkFiles.TYPES.get(media_type,'.bin'))
        if getattr(self.documents,'backend',None)=='wecom':
            return self._publish_wecom(package_ref,content,media_type,name,package.get('part'))
        MoodleLarkFiles.validate_file(content,media_type,name)
        sha = hashlib.sha256(content).hexdigest()
        delivery_id = 'moodle:'+hashlib.sha256(json.dumps(
            {'package_ref':package_ref, 'binding':self.binding},
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        try:
            key = (self.documents.upload_file(content,media_type,name,delivery_id) if generic else
                   self.documents.upload_document(content,media_type,delivery_id))
            if self.documents.chat != self.binding['chat_ref']:raise ValueError('host_chat_changed')
            receipt = self.documents.send_document(key, self.binding['chat_ref'], delivery_id)
            # Existing send_document can return cached sent without evidence. Read
            # it back rather than upgrading that cache entry to delivered.
            if isinstance(receipt,dict) and receipt.get('status')=='sent' and not receipt.get('evidence') and callable(getattr(self.documents,'readback',None)):
                receipt=self.documents.readback(delivery_id,self.binding['chat_ref'])
        except Exception:
            return {'status':'unknown','sha256':sha,'bytes':len(content),'delivery_ref':None}
        evidence = receipt.get('evidence') or {} if isinstance(receipt,dict) else {}
        confirmed = (isinstance(receipt,dict) and receipt.get('status') == 'sent' and bool(receipt.get('message_id')) and
            evidence.get('chat_id') == self.binding['chat_ref'] and
            evidence.get('delivery_id') == delivery_id and
            evidence.get('message_id') == receipt['message_id'] and
            (evidence.get('readback'), evidence.get('match')) in (
                ('message_chat_file_matched','file_key'),
                ('message_chat_file_content_sha256_matched','content_sha256')))
        return {'status':'delivered' if confirmed else 'unknown', 'sha256':sha,
                'bytes':len(content), 'delivery_ref':receipt.get('message_id') if isinstance(receipt,dict) else None}

    def _publish_wecom(self, package_ref, content, media_type, name, volume=None):
        from .volumes import zip_volumes
        if media_type not in MoodleLarkFiles.TYPES:raise ValueError('unsupported_original_type')
        if not isinstance(content,bytes) or not content:raise ValueError('original_file_limit')
        # Keep legacy name validation without applying the Lark size cap.
        MoodleLarkFiles.validate_file(b'x',media_type,name)
        sha=hashlib.sha256(content).hexdigest()
        did='moodle:'+hashlib.sha256(json.dumps({'package_ref':package_ref,'binding':self.binding},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        parts=zip_volumes(content,name)
        from adapters.p34_host.private import directory, locked, load_json, write_json
        root=directory(self.documents.root/'moodle-deliveries')
        path=root/(did.split(':',1)[1]+'.json')
        with locked(root):
            if path.exists():
                return self._reconcile_one(path,load_json(path))
            part_ids=[did if len(parts)==1 else did+':part:'+str(i) for i in range(1,len(parts)+1)]
            state=dict(binding=self.binding,created_at=time.time(),part_ids=part_ids,
                       status='unknown',sha256=sha,bytes=len(content),delivery_ref=None)
            # Persist the fence before effects. Later runs only read receipts.
            write_json(path,state)
            for i,((filename,data,mime),part_id) in enumerate(zip(parts,part_ids),1):
                try:
                    key=self.documents.upload_file(data,mime or media_type,filename,part_id)
                    number,total=(i,len(parts)) if len(parts)>1 else ((volume or {}).get('number',1),(volume or {}).get('total',1))
                    if total>1:
                        self.documents.notifier.send_markdown('Moodle 原件：第 %d/%d 卷' % (number,total),
                            to='chat:'+self.binding['chat_ref'],dedupe_key=part_id+':label')
                    self.documents.send_document(key,self.binding['chat_ref'],part_id)
                except Exception:
                    break  # An ambiguous publish is never replayed.
            return self._reconcile_one(path,state)

    def _reconcile_one(self,path,state):
        from adapters.p34_host.private import write_json
        if state['binding']!=self.binding:raise ValueError('host_delivery_binding_mismatch')
        if state['status'] in ('delivered','failed'):
            return {k:state[k] for k in ('status','sha256','bytes','delivery_ref','detail')}
        results=[]
        for part_id in state['part_ids']:
            try:
                receipt=self.documents.readback(part_id,self.binding['chat_ref'])
            except (ValueError,OSError):
                receipt={'status':'unknown'}
            results.append(receipt)
        confirmed=all(r.get('status')=='sent' and
                      (r.get('evidence') or {}).get('readback')=='outbox_receipt' for r in results)
        state['status']=('delivered' if confirmed else
                         'failed' if any(r.get('status')=='failed' for r in results) else 'unknown')
        state['detail']=('receipt_confirmed' if confirmed else 'receipt_failed' if state['status']=='failed' else
                         'receipt_missing_24h' if time.time()-state['created_at']>86400 else 'receipt_pending')
        state['delivery_ref']=results[0].get('message_id') if len(results)==1 else None
        write_json(path,state)
        return {k:state[k] for k in ('status','sha256','bytes','delivery_ref','detail')}

    def reconcile(self):
        """Read durable export fences on subsequent calls; never enqueue a retry."""
        if getattr(self.documents,'backend',None)!='wecom':return []
        from adapters.p34_host.private import directory, locked, load_json
        root=directory(self.documents.root/'moodle-deliveries')
        updates=[];skipped=0
        with locked(root):
            for path in sorted(root.glob('*.json')):
                try:
                    state=load_json(path)
                    if state['binding']!=self.binding:continue
                    updates.append(self._reconcile_one(path,state))
                except (ValueError,OSError):
                    skipped+=1
                    logging.getLogger(__name__).warning('receipt_skipped file=%s count=%d',path.name,skipped)
        return updates


class UnavailablePackager:
    def build(self, bundle, staging_dir):
        raise CoreUnavailable('moodle_original_packager_unconfigured')


def service_from_config(config, *, environ=None, publisher=None, packager=None,
                        job_enqueue=None, clock=lambda:datetime.now(timezone.utc)):
    env = os.environ if environ is None else environ
    config = copy.deepcopy(config)
    staging = env.get('ASSISTHUB_MATERIAL_STAGING_DIR')
    if not isinstance(staging, str) or not Path(staging).is_absolute():
        raise ValueError('Host material staging directory required')
    config['staging_dir'] = staging
    config['node_argv'] = ['node', str(ROOT/'attendance/moodle/gateway/cli.mjs')]
    # Pass only process necessities and two explicit Moodle host variables;
    # no inherited provider credentials, sessions or model-supplied node env.
    config['node_env'] = {k:env[k] for k in ('PATH','LANG','LC_ALL','TMPDIR',
        'MOODLE_GATEWAY_BASE_URL','MOODLE_GATEWAY_AUTH_STATE_REF') if k in env}
    auth = config['node_env'].get('MOODLE_GATEWAY_AUTH_STATE_REF')
    if not isinstance(auth, str) or not Path(auth).is_absolute():
        raise ValueError('Host auth state reference required')
    client = CoreClient(config['core_socket'])
    host_socket = config.get('core_host_socket')
    if host_socket == config['core_socket']:
        raise ValueError('Separate owner-only Core host socket required')
    host_client = CoreClient(host_socket) if host_socket else None
    core = CorePort(client, host_client=host_client, host_ctx=config,
                    environ=env, job_enqueue=job_enqueue)
    return mcp_server.service_from_config(config, core_port=core,
        publisher=publisher if publisher is not None else UnavailablePublisher(),
        packager=packager if packager is not None else UnavailablePackager(),clock=clock)


def main():
    mcp_server.main(service_factory=service_from_config)


if __name__ == '__main__':
    main()

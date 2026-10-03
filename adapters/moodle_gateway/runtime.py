"""Core-owned gateway factory. Uses the existing Store; never opens a writer.

The stand-alone CorePort cannot call cached tools back into this same service:
that would recurse. This in-process port reads frozen source events via readers,
and uses the supplied single writer for adoption/ingest/jobs.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
from . import ports, contract
from .node_client import NodeGatewayClient
from .packager import OriginalPackager
from assisthub_core.store import open_reader
from assisthub_core.tools.moodle_gateway import _identity, latest_object


class StorePort(ports.CorePort):
    def __init__(self, store, config, env):
        self.store=store
        super().__init__(None,host_ctx=config,environ=env)

    def ingest(self, envelope):
        return self.store.ingest(envelope)

    def adopt_original(self, staging_ref, *, media_type, sha256, size):
        # Reuse the CorePort's opaque-ref validation and receipt integrity check.
        class Host:
            def service(inner, domain, operation, args):
                return self.store.adopt_original(self.staging_dir,**args,max_bytes=self.max_bytes)
        port=ports.CorePort(None,host_ctx=self.host,host_client=Host(),environ={
            'ASSISTHUB_MATERIAL_STAGING_DIR':self.staging_dir,'ASSISTHUB_MATERIAL_MAX_BYTES':str(self.max_bytes)})
        return port.adopt_original(staging_ref,media_type=media_type,sha256=sha256,size=size)

    def bundle_reference(self, bundle):
        key='moodle:'+_identity('moodle_bundle',bundle['assignment_ref'])
        return 'bundle:'+hashlib.sha256(key.encode()).hexdigest()

    def _event(self, kind, ref):
        with open_reader(self.store.db_path) as conn:
            return latest_object(conn,'moodle:'+_identity(kind,ref))

    def read_cached(self, tool, params, *, owner_ref, account_ref, site_ref):
        if dict(owner_ref=owner_ref,account_ref=account_ref,site_ref=site_ref)!=self.host:return None
        if tool not in ports.READ_TOOLS:raise ValueError('Read tool required')
        p=copy.deepcopy(params)
        p.pop('freshness',None)
        if tool in ('search_moodle','get_moodle_changes'):
            operation='catalog' if tool=='search_moodle' else 'changes'
            # Match the service's host-generated scope identity exactly.
            from assisthub_core.contracts import canonical_json
            ref=dict(site_ref=site_ref,account_ref=account_ref,course_id='catalog',kind=operation,
                object_id=hashlib.sha256(canonical_json(p).encode()).hexdigest())
            kind='moodle_catalog'
        else:
            ref=p.get('object_ref')
            if not ref:return None
            ref=dict(ref,site_ref=site_ref,account_ref=account_ref)
            kind='moodle_bundle' if tool=='get_moodle_assignment_bundle' else 'moodle_object'
        event=self._event(kind,ref)
        if not event:return None
        payload=event['payload'];gaps=payload['coverage_gaps']
        return {'as_of':event['last_confirmed_at'] or payload['observed_at'],
            'result':contract.validate_result(dict(protocol_version=contract.PROTOCOL_VERSION,request_id='cached',
                outcome='partial' if gaps else 'ok',data=payload['content'],coverage_gaps=gaps,
                evidence=payload['evidence'],error=None))}

    def resolve_bundle(self, bundle_ref, owner_ref):
        if owner_ref!=self.host['owner_ref']:return None
        with open_reader(self.store.db_path) as conn:
            keys=conn.execute("SELECT DISTINCT idempotency_key FROM source_events WHERE source='moodle' AND kind='moodle_bundle'").fetchall()
            for row in keys:
                if bundle_ref!='bundle:'+hashlib.sha256(row[0].encode()).hexdigest():continue
                event=latest_object(conn,row[0]);b=event['payload']['content'].get('bundle')
                if not b or any(b['assignment_ref'][k]!=self.host[k] for k in ('site_ref','account_ref')):return None
                self._identities(b)
                return dict(self.host,bundle_ref=bundle_ref,bundle=contract.validate_bundle(b))
        return None

    def read_blob(self, material):
        material.validate()
        if material.source_ref.get('account_ref')!=self.host['account_ref'] or material.source_ref.get('site_ref')!=self.host['site_ref']:
            raise ValueError('Cross-scope material')
        if material.blob_ref!='blob:'+material.sha256:raise ValueError('Persisted blob required')
        # The path is derived only from a validated digest, never model input.
        import stat
        path=Path(self.store.blob_dir)/material.sha256
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size>self.max_bytes:raise ValueError('Blob limit')
            with os.fdopen(fd,'rb',closefd=False) as f:return f.read(self.max_bytes+1)
        finally:os.close(fd)

    def enqueue_job(self, kind, payload, dedupe_key):
        # No new job kind is registered here. Keep unsupported queues explicit.
        from assisthub_core.core_protocol import CoreUnavailable
        raise CoreUnavailable('moodle_bundle_job_worker_unconfigured')


class RuntimeNodeClient(NodeGatewayClient):
    def __init__(self,*args,core,**kwargs):
        super().__init__(*args,**kwargs);self.core=core
    def call(self,operation,params,*,request_id=None):
        p=copy.deepcopy(params)
        if operation=='changes':
            cached=self.core.read_cached('get_moodle_changes',params,**self.core.host)
            p['checkpoint']=(cached or {}).get('result',{}).get('data',{}).get('proposed_checkpoint',{})
        return super().call(operation,p,request_id=request_id)


def runtime_factory(config, *, environ=None, node=None):
    env=dict(os.environ if environ is None else environ);config=copy.deepcopy(config)
    if not config.get('core_host_socket') or os.path.realpath(config['core_host_socket'])==os.path.realpath(config['core_socket']):
        raise ValueError('Separate owner-only Core host socket required')
    def build(store, *, owner_ref, scope):
        if owner_ref!=config['owner_ref']:raise ValueError('Core gateway owner mismatch')
        service=ports.service_from_config(config,environ=env)
        service.host['scope']=scope
        port=StorePort(store,config,env);service.core=port
        node_env=dict(service.node.env,MOODLE_GATEWAY_EXPORT_DIR=env['ASSISTHUB_MATERIAL_STAGING_DIR'],
            MOODLE_GATEWAY_SITE_REF=config['site_ref'],MOODLE_GATEWAY_ACCOUNT_REF=config['account_ref'])
        service.node=node or RuntimeNodeClient(['node',str(ports.ROOT/'attendance/moodle/gateway/wire_cli.mjs')],
            core=port,env=node_env,timeout_s=config['limits'].get('gateway_timeout_s',120))
        service.packager=OriginalPackager(port.read_blob,max_file_bytes=port.max_bytes,
            max_bundle_bytes=config['limits'].get('max_bundle_bytes',512*1024*1024))
        return service
    return build

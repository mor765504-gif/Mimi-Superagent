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
                 job_enqueue=None):
        self.client, self.host_client = client, host_client
        self.host = {k: host_ctx[k] for k in ('owner_ref', 'account_ref', 'site_ref')}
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
        # Existing adapters.p34_host.documents.LarkDocuments supports PDF/EPUB,
        # not Moodle ZIP. Do not bypass its MIME guard or claim a file send.
        return {'status':'unavailable'}


class DocumentPublisher:
    """Reuse p34_host.documents.LarkDocuments; do not widen its MIME policy.

    Host supplies an already-bound documents object and an authorized opaque
    package reader. Construction never reads credentials or creates a sender.
    ZIP stays unavailable until the existing publisher owner supports it.
    """
    def __init__(self, documents, package_reader, delivery_binding):
        self.documents, self.package_reader = documents, package_reader
        self.binding = copy.deepcopy(delivery_binding)
        if not isinstance(self.binding, dict) or not self.binding.get('chat_ref') or documents.chat != self.binding['chat_ref']:
            raise ValueError('Host-bound current-chat publisher required')

    def publish(self, package_ref, delivery_binding):
        from adapters.p34_host.documents import DOCUMENT_LIMIT
        if delivery_binding != self.binding or self.documents.chat != self.binding['chat_ref']:
            raise ValueError('Host delivery binding mismatch')
        if not isinstance(package_ref,str) or not package_ref or package_ref.startswith(('/', '~')):
            raise ValueError('Opaque package reference required')
        package = self.package_reader(package_ref)
        media_type, content = package['media_type'], package['content']
        if media_type not in ('application/pdf','application/epub+zip'):
            return {'status':'unavailable'}
        if not isinstance(content, bytes) or not 0 < len(content) <= DOCUMENT_LIMIT:
            raise ValueError('Existing publisher document limit exceeded')
        sha = hashlib.sha256(content).hexdigest()
        delivery_id = 'moodle:'+hashlib.sha256(json.dumps(
            {'package_ref':package_ref, 'binding':self.binding},
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        key = self.documents.upload_document(content, media_type, delivery_id)
        # Existing sender persists its claim and handles restart/replay. No
        # automatic retry here, especially after an ambiguous send exception.
        receipt = self.documents.send_document(key, self.binding['chat_ref'], delivery_id)
        evidence = receipt.get('evidence') or {}
        confirmed = (receipt.get('status') == 'sent' and bool(receipt.get('message_id')) and
            evidence.get('chat_id') == self.binding['chat_ref'] and
            evidence.get('delivery_id') == delivery_id and
            evidence.get('message_id') == receipt['message_id'] and
            (evidence.get('readback'), evidence.get('match')) in (
                ('message_chat_file_matched','file_key'),
                ('message_chat_file_content_sha256_matched','content_sha256')))
        return {'status':'delivered' if confirmed else 'unknown', 'sha256':sha,
                'bytes':len(content), 'delivery_ref':receipt.get('message_id')}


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

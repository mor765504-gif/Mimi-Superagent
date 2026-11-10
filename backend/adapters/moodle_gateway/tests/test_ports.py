"""I0-C host wiring, using synthetic clients and socket transports only."""
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core.core_protocol import CoreClient, CoreUnavailable, make_response
from adapters.moodle_gateway.tests.fakes import REF, bundle, result, host_context
from adapters.moodle_gateway import ports


class Client:
    def __init__(self):
        self.calls = []
        self.reply = None
    def ingest(self, envelope):
        self.calls.append(('ingest', envelope)); return self.reply
    def service(self, domain, operation, args=None, **kwargs):
        self.calls.append((domain, operation, args, kwargs)); return copy.deepcopy(self.reply)
    def tool(self, name, args=None):
        self.calls.append(('tool', name, args)); return copy.deepcopy(self.reply)


class PortsTests(unittest.TestCase):
    def setUp(self):
        self.client, self.host_client = Client(), Client()
        self.bindings = dict(owner_ref='synthetic-owner', account_ref=REF['account_ref'], site_ref=REF['site_ref'])
        self.env = {'ASSISTHUB_MATERIAL_STAGING_DIR': '/synthetic/staging',
                    'MOODLE_GATEWAY_AUTH_STATE_REF': '/synthetic/auth.json',
                    'MOODLE_GATEWAY_BASE_URL': 'https://example.invalid',
                    'ASSISTHUB_MATERIAL_MAX_BYTES': '1024'}
        from assisthub_core.tools.authority import HostAuthority, HostIdentity
        self.authority=HostAuthority()
        identity=HostIdentity(self.bindings['owner_ref'],'secretary-school',self.bindings['account_ref'],'shared',1)
        self.client.binding_ref=self.authority.register(current=lambda:identity,permits=lambda *_:True)
        self.port = ports.CorePort(self.client, host_client=self.host_client,
                                   host_ctx=self.bindings, environ=self.env, authority=self.authority)

    def cached(self):
        return dict(status='ok', as_of='2026-10-03T00:00:00Z',
                    data=dict(self.bindings, result=result({'object_ref': REF, 'text': 'Synthetic'})))

    def test_ingest_uses_client(self):
        self.client.reply = {'receipt': 'synthetic'}
        self.assertEqual(self.port.ingest({'synthetic': True}), self.client.reply)
        self.assertEqual(self.client.calls, [('ingest', {'synthetic': True})])

    def test_adoption_uses_host_only_service_and_validates_material(self):
        sha = 'a'*64
        self.host_client.reply = dict(blob_ref=sha, sha256=sha, bytes=5, media_type='text/plain')
        self.assertEqual(self.port.adopt_original('staging:synthetic.txt', media_type='text/plain', sha256=sha, size=5),
                         {'sha256':sha, 'media_type':'text/plain', 'bytes':5})
        domain, operation, args, kwargs = self.host_client.calls[0]
        self.assertEqual((domain, operation, kwargs), ('materials', 'adopt_original', {}))
        self.assertEqual(set(args), {'staged_name', 'declared_mime', 'original_name', 'source_ref'})
        self.assertEqual(args['staged_name'], 'synthetic.txt')
        self.assertEqual(self.client.calls, [])

    def test_adoption_rejects_escape_size_and_missing_host_socket(self):
        for ref in ('staging:../escape', '/elsewhere/file', 'staging:a/b', 'staging:a\\b'):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                self.port.adopt_original(ref, media_type='text/plain', sha256='a'*64, size=5)
        with self.assertRaises(ValueError):
            self.port.adopt_original('staging:a', media_type='text/plain', sha256='a'*64, size=1025)
        unbound = ports.CorePort(self.client, host_ctx=self.bindings, environ=self.env, authority=self.authority)
        with self.assertRaises(CoreUnavailable):
            unbound.adopt_original('staging:a', media_type='text/plain', sha256='a'*64, size=5)
        self.assertEqual(self.host_client.calls, [])

    def test_adoption_rejects_receipt_mismatch(self):
        self.host_client.reply = {'sha256':'b'*64, 'bytes':5, 'mime':'text/plain'}
        with self.assertRaises(ValueError):
            self.port.adopt_original('staging:a', media_type='text/plain', sha256='a'*64, size=5)

    def test_cached_read_is_named_and_scope_checked(self):
        self.client.reply = self.cached()
        cached = self.port.read_cached('read_moodle', {'object_ref':REF, 'freshness':'cached'}, **self.bindings)
        self.assertEqual(cached['result']['data']['text'], 'Synthetic')
        self.assertEqual(self.client.calls[0][0:2], ('tool', 'read_moodle'))
        for key in self.bindings:
            with self.subTest(key=key):
                self.client.reply = self.cached(); self.client.reply['data'][key]='other'
                with self.assertRaises(ValueError):
                    self.port.read_cached('read_moodle', {'object_ref':REF}, **self.bindings)

    def test_cached_caller_scope_and_effectful_name_rejected_before_call(self):
        for key in self.bindings:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.port.read_cached('read_moodle', {}, **dict(self.bindings, **{key:'other'}))
        with self.assertRaises(ValueError):
            self.port.read_cached('export_moodle_materials', {}, **self.bindings)
        self.assertEqual(self.client.calls, [])

    def test_unavailable_is_not_cache_miss(self):
        self.client.reply = {'status':'unavailable', 'data':None}
        with self.assertRaises(CoreUnavailable):
            self.port.read_cached('read_moodle', {}, **self.bindings)
        self.client.reply = dict(status='unknown', data=None)
        self.assertIsNone(self.port.read_cached('read_moodle', {}, **self.bindings))

    def test_nested_identity_rejected(self):
        self.client.reply = self.cached()
        self.client.reply['data']['result']['data']['object_ref'] = dict(REF, account_ref='other')
        with self.assertRaises(ValueError):
            self.port.read_cached('read_moodle', {}, **self.bindings)

    def test_resolve_bundle_checks_owner_account_site_and_requested_ref(self):
        data = dict(self.bindings, bundle_ref='bundle:synthetic', bundle=bundle())
        self.client.reply = {'status':'ok', 'data':data}
        self.assertEqual(self.port.resolve_bundle('bundle:synthetic','synthetic-owner'), data)
        self.assertEqual(self.client.calls[0][1], 'get_moodle_assignment_bundle')
        for key in (*self.bindings, 'bundle_ref'):
            self.client.reply = {'status':'ok', 'data':dict(data, **{key:'other'})}
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.port.resolve_bundle('bundle:synthetic','synthetic-owner')

    def test_jobs_use_injected_existing_enqueue_and_reject_cross_owner(self):
        calls=[]
        def enqueue(kind,payload,dedupe_key=None):
            calls.append((kind,payload,dedupe_key)); return 7
        port=ports.CorePort(self.client,host_ctx=dict(self.bindings,chat_ref='synthetic-chat'),environ=self.env,job_enqueue=enqueue)
        payload=dict(self.bindings,chat_ref='synthetic-chat')
        self.assertEqual(port.enqueue_job('moodle_bundle',payload,'synthetic-key'), {'job_ref':'job:7'})
        self.assertEqual(calls, [('moodle_bundle',payload,'synthetic-key')])
        with self.assertRaises(ValueError):port.enqueue_job('moodle_bundle',dict(payload,owner_ref='other'),'x')
        with self.assertRaises(ValueError):port.enqueue_job('moodle_bundle',dict(payload,chat_ref='other'),'x')
        with self.assertRaises(CoreUnavailable):self.port.enqueue_job('moodle_bundle',payload,'x')

    def test_document_readback_without_evidence_never_delivered(self):
        binding=dict(self.bindings,chat_ref='synthetic-chat')
        class Documents:
            chat='synthetic-chat'
            def upload_document(inner,*args):return 'synthetic-key'
            def send_document(inner,*args):return {'status':'sent','message_id':'synthetic-message'}
        publisher=ports.DocumentPublisher(Documents(),lambda ref:{'content':b'%PDF synthetic','media_type':'application/pdf'},binding)
        self.assertEqual(publisher.publish('package:synthetic',binding)['status'],'unknown')

    def test_factory_pins_cli_and_host_env_and_does_not_load_auth(self):
        config=dict(host_context('/synthetic'),core_socket='/synthetic/core.sock',
                    core_host_socket='/synthetic/host.sock',node_argv=['unsafe'],node_env={'MOODLE_GATEWAY_AUTH_STATE_REF':'unsafe'})
        with patch.object(ports,'CoreClient',side_effect=[self.client,self.host_client]), \
             patch('builtins.open',side_effect=AssertionError('no credential reads')):
            service=ports.service_from_config(config,environ=self.env)
        self.assertEqual(service.node.argv, ['node',str(Path(__file__).resolve().parents[3]/'attendance/moodle/gateway/cli.mjs')])
        self.assertEqual(service.node.env['MOODLE_GATEWAY_AUTH_STATE_REF'],self.env['MOODLE_GATEWAY_AUTH_STATE_REF'])
        self.assertEqual(service.host['staging_dir'],self.env['ASSISTHUB_MATERIAL_STAGING_DIR'])

    def test_unavailable_publisher_never_claims_send(self):
        self.assertEqual(ports.UnavailablePublisher().publish('synthetic',{}), {'status':'unavailable'})

    def test_existing_documents_publisher_checks_binding_and_readback(self):
        import hashlib
        calls=[]
        binding=dict(self.bindings,chat_ref='synthetic-chat')
        class Documents:
            chat='synthetic-chat'
            def upload_document(inner,content,media_type,delivery_id):
                calls.append(('upload',content,media_type));inner.delivery_id=delivery_id;return 'synthetic-key'
            def send_document(inner,file_id,chat,delivery_id):
                calls.append(('send',file_id,chat))
                return dict(status='sent',message_id='synthetic-message',evidence=dict(
                    readback='message_chat_file_matched',match='file_key',chat_id=chat,
                    delivery_id=delivery_id,message_id='synthetic-message'))
        content=b'%PDF-1.4 synthetic'
        docs=Documents()
        publisher=ports.DocumentPublisher(docs,lambda ref:{'content':content,'media_type':'application/pdf'},binding)
        receipt=publisher.publish('package:synthetic',binding)
        self.assertEqual(receipt['status'],'delivered')
        self.assertEqual(receipt['sha256'],hashlib.sha256(content).hexdigest())
        self.assertEqual(receipt['bytes'],len(content))
        self.assertEqual([c[0] for c in calls],['upload','send'])
        with self.assertRaises(ValueError):publisher.publish('package:synthetic',dict(binding,chat_ref='other'))
        self.assertEqual(len(calls),2)

    def test_documents_publisher_zip_unavailable_and_uncertain_send_not_retried(self):
        calls=[]
        binding=dict(self.bindings,chat_ref='synthetic-chat')
        class Documents:
            chat='synthetic-chat'
            def upload_document(inner,*args):calls.append('upload');return 'synthetic-key'
            def send_document(inner,*args):calls.append('send');raise TimeoutError('synthetic ambiguous send')
        publisher=ports.DocumentPublisher(Documents(),lambda ref:{'content':b'PK synthetic','media_type':'application/zip'},binding)
        self.assertEqual(publisher.publish('package:synthetic',binding),{'status':'unavailable'})
        self.assertEqual(calls,[])
        publisher.package_reader=lambda ref:{'content':b'%PDF synthetic','media_type':'application/pdf'}
        self.assertEqual(publisher.publish('package:synthetic',binding)['status'],'unknown')
        self.assertEqual(calls,['upload','send'])

    def test_g3_uuid_locator_maps_to_basename(self):
        sha='a'*64
        self.host_client.reply=dict(sha256=sha,blob_ref=sha,media_type='text/plain',bytes=5)
        ref='staging:12345678-1234-1234-1234-123456789abc/synthetic.txt'
        self.port.adopt_original(ref,media_type='text/plain',sha256=sha,size=5)
        self.assertEqual(self.host_client.calls[0][2]['staged_name'],'synthetic.txt')

    def test_core_client_wire_uses_fake_socket(self):
        calls=[]
        receipt=dict(receipt_id='synthetic',idempotency_key='moodle:synthetic',status='accepted',
                     content_hash='a'*64,recorded_at='2026-10-03T00:00:00Z',detail=None)
        class Socket:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def settimeout(self,value):pass
            def connect(self,path):calls.append(path)
            def sendall(self,data):self.request=json.loads(data)
            def recv(self,size):return (json.dumps(make_response(self.request['id'],result=receipt))+'\n').encode()
        with patch('assisthub_core.core_protocol.socket.socket',return_value=Socket()):
            client=CoreClient('/synthetic/core.sock')
            port=ports.CorePort(client,host_ctx=self.bindings,environ=self.env)
            self.assertEqual(port.ingest({'synthetic':True}), receipt)
        self.assertEqual(calls,['/synthetic/core.sock'])

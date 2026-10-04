"""CARDS-I0 synthetic assembly, private package integrity and no-send status."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from adapters.moodle_gateway import ports, runtime
from adapters.moodle_gateway.tests.fakes import FakeNode, host_context, bundle
from assisthub_core.store import Store


class RuntimePublisher(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.config=host_context(self.root)
        self.config.update(core_socket=str(self.root/'worker'),core_host_socket=str(self.root/'host'),
            delivery_binding={'chat_ref':'synthetic-bound-chat'})
        Path(self.config['staging_dir']).mkdir(mode=0o700)
        self.env={'ASSISTHUB_MATERIAL_STAGING_DIR':self.config['staging_dir'],
            'MOODLE_GATEWAY_AUTH_STATE_REF':str(self.root/'synthetic-auth.json'),
            'FEISHU_APP_ID':'synthetic-app-id', 'FEISHU_APP_SECRET':'synthetic-app-secret',
            'FEISHU_DOMAIN':'lark', 'FEISHU_CHAT_ID':'synthetic-untrusted-chat'}
        self.store=Store(self.root/'db',self.root/'blobs');self.addCleanup(self.store.close)

    def build(self, env=None):
        return runtime.runtime_factory(self.config,environ=self.env if env is None else env,node=FakeNode())(
            self.store,owner_ref='synthetic-owner',scope='shared')

    def test_injects_using_binding_without_credential_file_or_send(self):
        with (patch('adapters.p34_host.documents.read_secure',side_effect=AssertionError('no credential file')),
              patch('adapters.p34_host.documents.LarkHTTP.request',side_effect=AssertionError('no network'))):
            service=self.build()
            self.assertIsInstance(service.publisher,ports.DocumentPublisher)
            self.assertIsInstance(service.publisher.documents,ports.MoodleLarkFiles)
            self.assertEqual(service.publisher.documents.chat,'synthetic-bound-chat')
            self.assertEqual(service.publisher.documents.credentials,{'P34_LARK_APP_ID':'synthetic-app-id',
                'P34_LARK_APP_SECRET':'synthetic-app-secret'})
            self.assertEqual(runtime.publisher_status(environ=self.env),'configured')
        self.assertFalse(any(p.is_file() for p in Path(self.config['staging_dir']).rglob('*')))

    def test_each_missing_or_empty_credential_keeps_unavailable(self):
        for key in ('FEISHU_APP_ID','FEISHU_APP_SECRET','FEISHU_DOMAIN'):
            for value in (None,'',' '):
                with self.subTest(key=key,value=value):
                    env=dict(self.env)
                    if value is None:env.pop(key)
                    else:env[key]=value
                    self.assertIsInstance(self.build(env).publisher,ports.UnavailablePublisher)
                    self.assertEqual(runtime.publisher_status(environ=env),'unavailable')

    def test_domain_refuses_even_with_partial_credentials_and_redacts(self):
        for domain in ('feishu','https://open.feishu.cn','LARK','lark\n'):
            for complete in (True,False):
                env=dict(self.env,FEISHU_DOMAIN=domain)
                if not complete:env.pop('FEISHU_APP_SECRET')
                with self.subTest(domain=domain,complete=complete),self.assertRaisesRegex(ValueError,'lark_domain_required'):
                    runtime.runtime_factory(self.config,environ=env)

    def test_missing_binding_refuses_configured_publisher(self):
        for binding in ({},{'destination_ref':'synthetic'}, {'chat_ref':''}):
            self.config['delivery_binding']=binding
            with self.assertRaises(ValueError):self.build()

    def test_status_response_errors_and_node_environment_never_leak_credentials(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(out):
            service=runtime.runtime_factory(self.config,environ=self.env)(self.store,owner_ref='synthetic-owner',scope='shared')
            response=service.export_moodle_materials(bundle_ref='bundle:unknown')
            status=runtime.publisher_status(environ=self.env)
        public=out.getvalue()+json.dumps(response)+status+json.dumps(service.node.env)
        for name in ('synthetic-app-id','synthetic-app-secret','FEISHU_APP_ID','FEISHU_APP_SECRET'):
            self.assertNotIn(name,public)
        for f in self.root.rglob('*'):
            if f.is_file():self.assertNotIn(b'synthetic-app-secret',f.read_bytes())

    def test_reader_opaque_hash_limits_and_symlink_rejection(self):
        service=self.build();reader=service.publisher.package_reader
        content=b'PK synthetic package';sha=hashlib.sha256(content).hexdigest()
        path=Path(self.config['staging_dir'])/('package-'+sha+'.zip');path.write_bytes(content);path.chmod(0o600)
        self.assertEqual(reader('package:'+sha)['content'],content)
        for ref in ('/etc/secret','package:../secret','package:'+'a'*64):
            with self.assertRaises((ValueError,FileNotFoundError)):reader(ref)
        path.write_bytes(b'tampered')
        with self.assertRaises(ValueError):reader('package:'+sha)
        path.write_bytes(content);path.chmod(0o644)
        with self.assertRaises(ValueError):reader('package:'+sha)
        path.chmod(0o600)
        with path.open('wb') as f:f.truncate(5*1024*1024+1)
        with self.assertRaises(ValueError):reader('package:'+sha)
        path.unlink();other=self.root/'other';other.write_bytes(content);path.symlink_to(other)
        with self.assertRaises((ValueError,OSError)):reader('package:'+sha)

    def test_actual_packager_to_fake_upload_send_readback_bound_only(self):
        service=self.build();calls=[]
        def request(method,path,**kwargs):
            calls.append((method,path,kwargs))
            if path=='/auth/v3/tenant_access_token/internal':return {'code':0,'tenant_access_token':'synthetic-token'}
            if path=='/im/v1/files':return {'code':0,'data':{'file_key':'synthetic-key'}}
            if method=='POST':return {'code':0,'data':{'message_id':'synthetic-message'}}
            return {'code':0,'data':{'items':[{'message_id':'synthetic-message',
                'chat_id':'synthetic-bound-chat','msg_type':'file','body':{'content':json.dumps({'file_key':'synthetic-key'})}}]}}
        with patch.object(service.publisher.documents.transport,'request',side_effect=request):
            live=service.get_moodle_assignment_bundle(object_ref=bundle()['assignment_ref'],freshness='current')
            rejected=service.export_moodle_materials(live['data']['bundle_ref'],chat_ref='synthetic-attacker')
            self.assertEqual(rejected['error']['code'],'invalid_arguments')
            self.assertEqual(calls,[])
            with self.assertRaises(ValueError):
                service.publisher.publish('package:synthetic',{'chat_ref':'synthetic-attacker'})
            response=service.export_moodle_materials(live['data']['bundle_ref'])
            self.assertEqual(response['data']['delivery']['status'],'delivered',response)
            self.assertEqual(response['data']['package']['sha256'],response['data']['delivery']['sha256'])
            sends=[c for c in calls if c[1]=='/im/v1/messages?receive_id_type=chat_id']
            self.assertEqual(len(sends),1)
            self.assertEqual(sends[0][2]['json_body']['receive_id'],'synthetic-bound-chat')
            self.assertEqual(service.export_moodle_materials(live['data']['bundle_ref'])['data']['delivery']['status'],'delivered')
            self.assertEqual(len([c for c in calls if c[1]=='/im/v1/messages?receive_id_type=chat_id']),1)
        for p in Path(self.config['staging_dir']).rglob('*'):
            if p.is_file():self.assertNotIn(b'synthetic-app-secret',p.read_bytes())

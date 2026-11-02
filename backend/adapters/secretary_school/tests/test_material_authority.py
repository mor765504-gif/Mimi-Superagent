"""Actual broker/Core IPC and fresh MM stdio processes, no fake authority."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from adapters.capability_contracts import MaterialRef
from adapters.multimodal.production import MaterialRegistry
from adapters.secretary_school.broker import BrokerServer, BrokerClient
from adapters.secretary_school.runtime import SchoolBroker
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.server import CoreServer

BUILD=Path('/tmp/assisthub-d02-resume-20261009/authority-build')
REPO=Path(__file__).resolve().parents[3]
KEY=b'x'*32


class BrokerMMTests(unittest.TestCase):
    def setUp(self):
        BUILD.mkdir(parents=True,exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(prefix='m-',dir=BUILD)
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.signer=TurnSigner(KEY,owner='owner',chat='chat')
        self.event=dict(sender='owner',chat='chat',profile='secretary-school',event_id='request-1',text='Read this attached image locally')
        raw=b'\x89PNG\r\n\x1a\n'+b'self-authored local test original'
        self.ref=MaterialRef({'surface':'school-lark','event_id':'request-1'},'request-1',hashlib.sha256(raw).hexdigest(),
            'image/png',None,'blob:school-media/'+'a'*64,'2026-10-09T00:00:00Z',(),'original')
        self.blobs=self.root/'materials';self.blobs.mkdir(mode=0o700)
        self.registry=MaterialRegistry(self.blobs,'owner');self.registry.register(self.ref,raw,category='image')

    def start(self):
        self.assertTrue(hasattr(importlib.import_module('adapters.secretary_school.broker'),'MaterialSourceClient'),
            'missing held native source and real MM-to-private-Core bridge')
        core=CoreServer(self.root/'core.db',self.root/'blobs',self.root/'w.sock',host_socket_path=self.root/'h.sock',
            material_turn_verifier=TurnVerifier(KEY,owner='owner',chat='chat'))
        core.start();self.addCleanup(core.stop)
        broker=SchoolBroker(core.store,TurnVerifier(KEY,owner='owner',chat='chat'),provider_env={},spool_dir=self.root/'usage',
            material_host_socket=self.root/'h.sock')
        ipc=BrokerServer(self.root/'b.sock',broker,school_uid=os.geteuid());ipc.start();self.addCleanup(ipc.stop)
        cfg=dict(owner='owner',chat='chat',blob_root=str(self.blobs),free_quota_only_confirmed=False,
                 material_authority_required=True,material_authority_broker=str(self.root/'b.sock'))
        self.config=self.root/'host.json';self.config.write_text(json.dumps(cfg));self.config.chmod(0o640)
        return core,ipc

    def source(self):
        from adapters.secretary_school.broker import MaterialSourceClient
        source=MaterialSourceClient(self.root/'b.sock',self.signer,self.event,[self.ref.to_dict()])
        self.addCleanup(source.close)
        return source

    def envelope(self,binding,ref=None,action='read',tool='inspect_media'):
        ref=(ref or self.ref).to_dict()
        args={'material_ref':ref}
        payload=dict(binding=binding,material=ref,action=action,tool=tool,arguments=args)
        return dict(args,_material_turn=dict(payload=payload,credential=self.signer.issue(self.event,'material_read',payload)))

    def stdio(self,args,*,tool='inspect_media'):
        env=dict(os.environ,PYTHONPATH=str(REPO)+os.pathsep+str(REPO/'core'),PYTHONDONTWRITEBYTECODE='1',
            ASSISTHUB_CAPABILITY_HOST_FACTORY='adapters.multimodal.production:load_host_context',ASSISTHUB_MULTIMODAL_HOST=str(self.config))
        req=dict(jsonrpc='2.0',id='read',method='tools/call',params=dict(name=tool,arguments=args))
        runner=getattr(self,'stdio_runner',None)
        command=[sys.executable,'-B',str(runner)] if runner else [sys.executable,'-B','-m','adapters.multimodal.mcp_server']
        done=subprocess.run(command,input=json.dumps(req)+'\n',
            capture_output=True,text=True,env=env,cwd=REPO,timeout=15)
        self.assertEqual(done.returncode,0,done.stderr)
        reply=json.loads(done.stdout)
        self.assertNotIn('error',reply,reply)
        return json.loads(reply['result']['content'][0]['text'])

    def test_real_stdio_repeated_reads_mm_restart_and_native_disconnect(self):
        self.start();source=self.source()
        for _ in range(2):
            result=self.stdio(self.envelope(source.binding))
            self.assertEqual(result['status'],'ok',result)
            self.assertEqual(result['data']['capability_result']['data']['sha256_before'],self.ref.sha256)
        old=self.envelope(source.binding);source.close()
        # EOF traversal through existing broker->Core is bounded and observable.
        deadline=time.monotonic()+2
        while True:
            result=self.stdio(old)
            if result['status']!='ok':break
            if time.monotonic()>deadline:self.fail('source disconnect did not revoke')
        self.assertIn(result['status'],('needs_authorization','unavailable'))
        self.assertIsNone(result['data'])
        fresh=self.source()
        self.assertEqual(self.stdio(self.envelope(fresh.binding))['status'],'ok')

    def test_model_issue_missing_envelope_wrong_task_ref_action_and_revoke(self):
        self.start();source=self.source()
        client=BrokerClient(self.root/'b.sock')
        self.assertNotEqual(client.call_sync('material_issue',{}, {})['status'],'ok')
        for args in ({'material_ref':self.ref.to_dict()},self.envelope(dict(source.binding,task='other')),
                     self.envelope(source.binding,action='export'),
                     self.envelope(source.binding,MaterialRef.from_dict(dict(self.ref.to_dict(),revision='other')))):
            result=self.stdio(args)
            self.assertNotEqual(result['status'],'ok',result)
        source.revoke(dict(self.event,event_id='stop-1',text='/stop'))
        result=self.stdio(self.envelope(source.binding))
        self.assertEqual(result['capability_outcome'],'needs_authorization',result)

"""Actual I0 mount and U09 upload -> U10 Core/native ASR (synthetic provider).

Read direct producer sources; do not edit or import another producer's backend.
"""
import base64
import importlib.util
import io
import os
from pathlib import Path
import sys
import unittest
import wave
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0';U09=ROOT.parent/'U09';BACK=ROOT/'.local/backend'
sys.path[:0]=[str(ROOT),str(I0),str(BACK),str(BACK/'core'),str(BACK/'tests/ui26/asr')]
from test_asr import ASRTests
from assisthub_core.service_host import CoreServiceHost
from adapters.multimodal.ui26_asr import ASRService, recovery_registry_factory
from server.app import App,Request


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec)
    sys.modules[name]=mod;spec.loader.exec_module(mod);return mod

materials_module=module('adapters.multimodal.ui26_materials',U09/'.local/backend/adapters/multimodal/ui26_materials.py')
feature=module('server.features.asr.feature',ROOT/'server/features/asr/feature.py')
module('server.shared.materials',U09/'server/shared/materials.py')
attachments=module('u09_feature',U09/'server/features/attachments/feature.py')


class MountTests(ASRTests):
    # Reuse the native MM environment, replacing only U09's fixture with real U09.
    def setUp(self):
        super().setUp()
        self.store.conn.executescript((U09/'.local/backend/core/assisthub_core/ui26_schema_attachments.sql').read_text())
        stage=self.root/'staging';stage.mkdir(mode=0o700)
        with patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(stage),'ASSISTHUB_MATERIAL_MAX_BYTES':'10485760'}):
            self.core=CoreServiceHost(self.store,scopes={})
        self.materials=materials_module.AttachmentMaterials(self.core,registry_root=self.root/'registries',allowed_mimes=['audio/wav'])
        self.registry=self.materials._registry('p','profile','audio/wav')
        # Provision an isolated domain before first upload, then bind U09's
        # actual registration to its native guard (no producer file changes).
        from adapters.multimodal import production as p
        control=self.root/'upload-control';control.mkdir(mode=0o700)
        self.mm=p.MMJobStore(self.registry.root,control_root=control);self.mm.guard.initialize_live()
        self.materials._registry_type=recovery_registry_factory(lambda root:self.mm)
        self.registry=self.materials._registry('p','profile','audio/wav')
        self.budget=p.MonthlyBudget(self.registry.root,recovery_guard=self.mm.guard)
        self.provider.usage_sink=self.budget
        self.service=ASRService(self.store,self.materials,self.executor)
        self.app=App(root=I0,services={'asr':self.service,'attachments':self.materials})
        self.app.set_auth_provider(lambda r:self.identity)
        feature.register(self.app);attachments.register(self.app)
        status,upload=self.request('POST','attachments/upload',dict(session_id='s1',request_key='key1',original_name='recording.wav',
            declared_mime='audio/wav',content_base64=base64.b64encode(self.raw).decode()))
        self.assertEqual(status,200);self.assertEqual(upload['status'],'registered',upload)
        self.ref=__import__('adapters.capability_contracts',fromlist=['MaterialRef']).MaterialRef.from_dict(upload['material_ref'])
        self.body['material_ref']=upload['material_ref']

    def request(self,method,suffix,body=None,query=None):
        return self.app.handle(Request(method,'/api/features/'+suffix,query or {},{},body))

    # Base class cases are also run against real U09 registration/Core.
    def test_mount_full_upload_prepare_submit_resume_and_boundaries(self):
        status,prepared=self.request('POST','asr/prepare',self.body)
        self.assertEqual(status,200)
        args=dict(session_id='s1',request_key='key1')
        status,result=self.request('POST','asr/submit',args)
        self.assertEqual(status,200);self.assertEqual(result['state'],'completed',result)
        self.assertEqual(result['job_ref'],prepared['attempt_id'])
        self.assertEqual(self.request('POST','asr/resume',args)[1]['job_ref'],prepared['attempt_id'])
        self.assertEqual(self.provider.calls,1)
        self.assertEqual(self.request('GET','asr/jobs',query={'session_id':['s1','s2']})[0],400)
        self.assertEqual(self.request('POST','asr/resume',dict(args,session_id='forbidden'))[0],403)
        self.identity=dict(self.identity,principal='other')
        self.assertEqual(self.request('POST','asr/resume',args)[0],404)
        self.identity=dict(self.identity,authenticated=False)
        from server.shared.transport import ApiError
        with self.assertRaises(ApiError):self.request('POST','asr/resume',args)

    def test_unconfigured_service_and_bad_payload_report_errors(self):
        self.assertEqual(self.request('POST','asr/submit',[])[0],400)
        del self.app.services['asr']
        self.assertEqual(self.request('POST','asr/submit',dict(session_id='s1',request_key='key1'))[0],503)

def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(MountTests)

if __name__=='__main__':unittest.main()

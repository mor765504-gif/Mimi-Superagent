"""Real Core/store + trusted browser adapter, private synthetic originals only."""
import base64
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / '.local/backend'), str(ROOT / '.local/backend/core')]
from adapters.multimodal.ui26_materials import AttachmentMaterials
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost

PDF = b'%PDF-1.4\nprivate synthetic attachment\n%%EOF\n'
AUTH = dict(authenticated=True, principal='owner-a', profile='test',
            allowed_sessions=['session-a', 'session-b'], allowed_seats=[])

class MaterialsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.stage = self.root/'staging'; self.stage.mkdir(mode=0o700)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(self.store.close)
        self.store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_attachments.sql').read_text())
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.stage),
                                     'ASSISTHUB_MATERIAL_MAX_BYTES':'1024'}):
            self.host = CoreServiceHost(self.store, scopes={})
        self.service = AttachmentMaterials(self.host, registry_root=self.root/'registry',
            allowed_mimes=['application/pdf', 'image/png', 'audio/wav', 'text/plain'])

    def upload(self, key='request-a', content=PDF, mime='application/pdf', **extra):
        return self.service.call('upload', dict(session_id='session-a', request_key=key,
            original_name='test.pdf', declared_mime=mime,
            content_base64=base64.b64encode(content).decode(), **extra), AUTH)

    def test_upload_real_adoption_registry_readback_and_restore(self):
        receipt = self.upload()
        self.assertEqual(receipt['status'], 'registered')
        ref = receipt['material_ref']
        self.assertEqual(ref['sha256'], hashlib.sha256(PDF).hexdigest())
        self.assertEqual(set(ref), {'source_ref','revision','sha256','mime','original_name',
                                   'blob_ref','fetched_at','locators','kind'})
        self.assertEqual(list(self.stage.iterdir()), [])
        restored = self.service.call('lookup', {'session_id':'session-a','request_key':'request-a'}, AUTH)
        self.assertEqual(restored, receipt)
        original = self.service.call('original', {'session_id':'session-a','request_key':'request-a'}, AUTH)
        self.assertEqual(base64.b64decode(original['content_base64']), PDF)


class MaterialBoundaries(MaterialsTests):
    def test_owner_profile_and_session_cannot_read_or_bind(self):
        self.upload()
        from adapters.multimodal.ui26_materials import MaterialsError
        for auth, payload in [(dict(AUTH,principal='other'),dict(session_id='session-a',request_key='request-a')),
                              (dict(AUTH,profile='other'),dict(session_id='session-a',request_key='request-a')),
                              (AUTH,dict(session_id='forbidden',request_key='request-a'))]:
            with self.assertRaises(MaterialsError): self.service.call('original',payload,auth)
        with self.assertRaises(MaterialsError): self.upload(owner='spoof')
        with self.assertRaises(MaterialsError): self.upload(staged_name='../private')

    def test_size_type_corruption_and_key_conflict_reject(self):
        from adapters.multimodal.ui26_materials import MaterialsError
        with self.assertRaisesRegex(MaterialsError,'material_size_limit'): self.upload(content=b'x'*1025)
        with self.assertRaisesRegex(MaterialsError,'material_type_rejected'): self.upload(mime='application/x-executable')
        corrupt=self.upload(content=b'<html>not a pdf</html>')
        self.assertEqual(corrupt['status'],'failed'); self.assertIn('mime_mismatch',corrupt['error'])
        self.assertEqual(list(self.stage.iterdir()),[])
        self.upload(key='good')
        with self.assertRaisesRegex(MaterialsError,'request_key_conflict'): self.upload(key='good',content=PDF+b'changed')

    def test_cancel_cleans_unsent_and_never_deletes_adopted_original(self):
        receipt=self.upload()
        result=self.service.call('cancel',{'session_id':'session-a','request_key':'request-a'},AUTH)
        self.assertEqual(result['status'],'cancelled');self.assertIsNone(result['message_id'])
        self.assertEqual((Path(self.store.blob_dir)/receipt['material_ref']['sha256']).read_bytes(),PDF)
        self.assertEqual(self.upload()['status'],'cancelled')
        from adapters.multimodal.ui26_materials import MaterialsError
        with self.assertRaisesRegex(MaterialsError,'original_not_available'):
            self.service.call('original',{'session_id':'session-a','request_key':'request-a'},AUTH)

    def test_verified_native_user_binding_history_and_restart(self):
        from adapters.multimodal.ui26_materials import material_envelope, MaterialsError
        receipt=self.upload();ref=receipt['material_ref']
        payload=dict(session_id='session-a',request_keys=['request-a'],message_id='user-native-9')
        message=dict(id='user-native-9',session_id='session-a',role='user',content='please read'+material_envelope([ref]))
        self.service.message_reader=lambda session,message_id: message
        result=self.service.call('bind',payload,AUTH)
        self.assertEqual(result['attachments'][0]['status'],'bound')
        self.assertEqual(self.service.call('bind',payload,AUTH),result)
        with self.assertRaisesRegex(MaterialsError,'sent_material_retained'):
            self.service.call('cancel',{'session_id':'session-a','request_key':'request-a'},AUTH)
        restarted=AttachmentMaterials(self.host,registry_root=self.root/'registry',allowed_mimes=['application/pdf'])
        result=restarted.call('history',dict(session_id='session-a',message_id='user-native-9'),AUTH)
        self.assertEqual(result['attachments'][0]['material_ref'],ref)
        original=restarted.call('original',dict(session_id='session-a',request_key='request-a'),AUTH)
        self.assertEqual(base64.b64decode(original['content_base64']),PDF)
        with self.assertRaisesRegex(MaterialsError,'material_binding_conflict'):
            self.service.call('bind',dict(payload,message_id='another'),AUTH)

    def test_nonexistent_assistant_wrong_session_and_missing_ref_cannot_bind(self):
        from adapters.multimodal.ui26_materials import material_envelope, MaterialsError
        ref=self.upload()['material_ref']
        base=dict(id='m',session_id='session-a',role='user',content=material_envelope([ref]))
        for message in [None,dict(base,role='assistant'),dict(base,session_id='session-b'),dict(base,content='not sent')]:
            self.service.message_reader=lambda session,message_id:message
            with self.assertRaises(MaterialsError):self.service.call('bind',dict(session_id='session-a',request_keys=['request-a'],message_id='m'),AUTH)
        self.assertEqual(self.service.call('lookup',dict(session_id='session-a',request_key='request-a'),AUTH)['status'],'registered')

    def test_registration_failure_recovers_same_ref_after_response_unknown(self):
        from adapters.multimodal.ui26_materials import DocumentRegistry
        original=DocumentRegistry.register
        with patch.object(DocumentRegistry,'register',side_effect=OSError('fixture unavailable')):
            first=self.upload()
        self.assertEqual(first['status'],'failed');self.assertIsNotNone(first['material_ref'])
        recovered=self.upload()
        self.assertEqual(recovered['status'],'registered');self.assertEqual(first['material_ref'],recovered['material_ref'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0],1)

    def test_tampered_registry_original_is_not_returned(self):
        ref=self.upload()['material_ref']
        from adapters.capability_contracts import MaterialRef
        registry=self.service._registry('owner-a','test',ref['mime'])
        registry.resolve(MaterialRef.from_dict(ref)).write_bytes(b'tampered')
        with self.assertRaises(Exception):self.service.call('original',dict(session_id='session-a',request_key='request-a'),AUTH)

    def test_multiple_sessions_with_same_bytes_have_distinct_source_refs(self):
        first=self.upload()
        second=self.service.call('upload',dict(session_id='session-b',request_key='request-a',original_name='test.pdf',
          declared_mime='application/pdf',content_base64=base64.b64encode(PDF).decode()),AUTH)
        self.assertEqual(second['status'],'registered')
        self.assertEqual(second['material_ref']['sha256'],first['material_ref']['sha256'])
        self.assertNotEqual(second['material_ref']['blob_ref'],first['material_ref']['blob_ref'])
        for session in ['session-a','session-b']:
            result=self.service.call('original',dict(session_id=session,request_key='request-a'),AUTH)
            self.assertEqual(base64.b64decode(result['content_base64']),PDF)

    def test_real_media_registry_image_and_u10_audio_readback(self):
        for name,mime,category in [('tiny.png','image/png','image'),('audio.wav','audio/wav','audio')]:
            with self.subTest(mime=mime):
                raw=(ROOT/'tests/features/attachments/fixtures'/name).read_bytes()
                receipt=self.upload(key='media-'+category,content=raw,mime=mime)
                self.assertEqual(receipt['status'],'registered')
                from adapters.capability_contracts import MaterialRef
                ref=MaterialRef.from_dict(receipt['material_ref'])
                registry=self.service._registry('owner-a','test',mime)
                self.assertEqual(registry.row(ref)['category'],category)
                original=self.service.call('original',dict(session_id='session-a',request_key='media-'+category),AUTH)
                self.assertEqual(base64.b64decode(original['content_base64']),raw)

    def test_swapped_staging_symlink_does_not_receive_private_bytes(self):
        outside=self.root/'outside';outside.mkdir(mode=0o700)
        self.stage.rmdir();self.stage.symlink_to(outside,target_is_directory=True)
        leaked=[];original=self.host.call
        def observe(*args,**kwargs):
            leaked.extend(path.read_bytes() for path in outside.iterdir())
            return original(*args,**kwargs)
        with patch.object(self.host,'call',side_effect=observe):result=self.upload()
        self.assertEqual(result['status'],'failed')
        self.assertEqual(leaked,[])
        self.assertEqual(list(outside.iterdir()),[])

if __name__ == '__main__':unittest.main()

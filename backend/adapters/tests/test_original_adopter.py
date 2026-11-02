import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.tests.test_fetch import Response, Transport, PDF
from adapters.link_intake.tests.test_contracts import resolution
from adapters.share_intake.original_adopter import AdoptionBroker, AdoptionServer, AdoptionClient, _request


class PublishedArtifactRequestTests(unittest.TestCase):
    def request(self):
        from adapters.link_intake.tests.test_provider_claude_artifact import SID, URL
        return dict(sha256='a'*64,bytes=1,declared_mime='text/html',original_name='source.html',
            source_ref=dict(source='claude_artifact',source_id=SID,url=URL,access='public'))
    def test_public_published_artifact_is_a_finite_adopter_source(self):
        request=self.request()
        self.assertEqual(_request(request),request)
    def test_unknown_source_private_access_and_config_still_refuse(self):
        request=self.request()
        for source in ('arbitrary', 'claude_artifact_fake'):
            with self.subTest(source=source),self.assertRaisesRegex(ValueError,'public_source_required'):
                _request({**request,'source_ref':{**request['source_ref'],'source':source}})
        with self.assertRaisesRegex(ValueError,'public_source_required'):
            _request({**request,'source_ref':{**request['source_ref'],'access':'private'}})
        with self.assertRaisesRegex(ValueError,'invalid_request'):
            _request({**request,'endpoint':'https://evil.example'})


class OriginalAdopterTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.root.chmod(0o700)
        self.worker=self.root/'worker';self.worker.mkdir(mode=0o700)
        self.core_stage=self.root/'core-stage';self.core_stage.mkdir(mode=0o700)
        with patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.core_stage)}):
            self.core=CoreServer(self.root/'db',self.root/'blobs',self.root/'p.sock',host_socket_path=self.root/'h.sock',service_scopes={})
        self.core.start();self.addCleanup(self.core.stop)
        self.broker=AdoptionBroker(CoreClient(self.root/'h.sock'),self.core_stage,allowed_uid=os.getuid())
        self.server=AdoptionServer(str(self.root/'a.sock'),self.broker)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.client=AdoptionClient(self.root/'a.sock',self.worker)
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.fetcher=SecureFetcher(self.worker,clock=self.clock,resolver=lambda *a:['93.184.216.34'],transport=Transport([Response()]))
        self.stage=self.fetcher.fetch(resolution().candidates[0],'https://example.org/a')
        self.args={'staged_name':self.stage.name,'declared_mime':'application/pdf','original_name':'test.pdf',
            'source_ref':{'source':'wechat','source_id':'public-test','url':'https://mp.weixin.qq.com/s/public-test','access':'public'}}

    def test_real_fd_transport_core_adoption_preserves_worker_identity(self):
        result=self.client.adopt_staged(self.stage,self.args)
        self.assertEqual(result['sha256'],self.stage.sha256)
        self.assertEqual((self.root/'blobs'/result['blob_ref']).read_bytes(),PDF)
        self.assertTrue((self.worker/self.stage.name).exists());self.assertFalse(list(self.core_stage.iterdir()))
        self.assertEqual(self.worker.stat().st_uid,os.getuid())
        self.assertEqual(self.worker.stat().st_mode&0o777,0o700)
        self.fetcher.verify(self.stage);self.fetcher.discard(self.stage)
        self.assertFalse(list(self.worker.iterdir()))

    def test_published_artifact_fd_adoption_preserves_exact_source_and_scope(self):
        from adapters.link_intake.tests.test_provider_claude_artifact import SID, URL, EMBED, page
        from adapters.link_intake.tests.test_provider_chatgpt import Transport, Response
        from adapters.link_intake.providers.claude_artifact import ClaudePublishedArtifactProvider
        from adapters.link_intake.locators import EphemeralLocators
        from adapters.link_intake.retention import HostBinding
        self.fetcher.discard(self.stage)
        transport=Transport();transport.responses.append(Response(page()))
        fetcher=SecureFetcher(self.worker,clock=self.clock,resolver=lambda *a:('93.184.216.34',),transport=transport)
        self.addCleanup(fetcher.discard_captures)
        provider=ClaudePublishedArtifactProvider(fetcher,
            EphemeralLocators(HostBinding('owner','artifact','selector'),clock=self.clock),clock=self.clock)
        resolution=provider.resolve(URL,{'capture_original':True});candidate=resolution.candidates[0]
        stage=fetcher.fetch(candidate,EMBED)
        source=dict(source='claude_artifact',source_id=SID,url=URL,access='public')
        result=self.client.adopt_staged(stage,dict(staged_name=stage.name,declared_mime='text/html',
            original_name=candidate.original_name,source_ref=source))
        self.assertEqual(result['sha256'],stage.sha256)
        self.assertEqual(result['media_type'],'text/html')
        self.assertEqual((self.root/'blobs'/result['blob_ref']).read_bytes(),page())
        self.assertEqual((self.worker/stage.name).read_bytes(),page())
        self.assertFalse(list(self.core_stage.iterdir()))
        self.assertEqual([call[0] for call in transport.calls],[EMBED])
        fetcher.verify(stage);fetcher.discard(stage)
        self.assertFalse(list(self.worker.iterdir()))

    def test_wrong_peer_uid_refuses_before_core(self):
        self.broker.allowed_uid=os.getuid()+1
        with self.assertRaises((CoreError, __import__('assisthub_core.core_protocol',fromlist=['CoreUnavailable']).CoreUnavailable)):
            self.client.adopt_staged(self.stage,self.args)
        self.assertFalse(list((self.root/'blobs').iterdir()))
        self.assertTrue((self.worker/self.stage.name).exists())

    def test_arbitrary_operation_or_private_source_is_refused(self):
        with self.assertRaises(CoreError):
            self.client.adopt_staged(self.stage,{**self.args,'operation':'memory.write'})
        bad={**self.args,'source_ref':{**self.args['source_ref'],'access':'private'}}
        with self.assertRaises(CoreError):self.client.adopt_staged(self.stage,bad)
        self.assertFalse(list(self.core_stage.iterdir()))
        self.assertFalse(list((self.root/'blobs').iterdir()))

    def test_changed_worker_file_never_reaches_core(self):
        (self.worker/self.stage.name).write_bytes(PDF+b'changed')
        with self.assertRaises(CoreError):self.client.adopt_staged(self.stage,self.args)
        self.assertFalse(list(self.core_stage.iterdir()))
        self.assertFalse(list((self.root/'blobs').iterdir()))

    def test_known_rejection_cleans_only_helper_copy(self):
        with patch.object(self.broker.core,'service',side_effect=CoreError('SERVICE_REJECTED','test')):
            with self.assertRaises(CoreError):self.client.adopt_staged(self.stage,self.args)
        self.assertFalse(list(self.core_stage.iterdir()))
        self.assertTrue((self.worker/self.stage.name).exists())

    def test_writable_descriptor_is_refused_before_core(self):
        descriptor=os.open(self.worker/self.stage.name,os.O_RDWR)
        request={k:self.args[k] for k in ('declared_mime','original_name','source_ref')}
        request.update(sha256=self.stage.sha256,bytes=self.stage.bytes)
        try:
            with patch.object(self.broker.core,'service') as call:
                with self.assertRaisesRegex(ValueError,'invalid_input_descriptor'):
                    self.broker._adopt(descriptor,request)
                call.assert_not_called()
        finally:os.close(descriptor)
        self.assertFalse(list(self.core_stage.iterdir()))

    def test_duplicate_fields_are_refused(self):
        from adapters.share_intake.original_adopter import _unique_object
        with self.assertRaisesRegex(ValueError,'duplicate_field'):
            __import__('json').loads('{"bytes":1,"bytes":2}',object_pairs_hook=_unique_object)

    def test_unknown_core_outcome_preserves_both_stages_without_resend(self):
        with patch.object(self.broker.core,'service',side_effect=CoreUnavailable('test')) as call:
            with self.assertRaises(CoreUnavailable):self.client.adopt_staged(self.stage,self.args)
            self.assertEqual(call.call_count,1)
        self.assertEqual(len(list(self.core_stage.iterdir())),1)
        self.assertTrue((self.worker/self.stage.name).exists())

    def test_malformed_core_response_is_unknown_and_never_safe_to_resend(self):
        import json
        with patch.object(self.broker.core,'service',side_effect=json.JSONDecodeError('bad','x',0)) as call:
            with self.assertRaises(CoreUnavailable):self.client.adopt_staged(self.stage,self.args)
            self.assertEqual(call.call_count,1)
        self.assertEqual(len(list(self.core_stage.iterdir())),1)
        self.assertTrue((self.worker/self.stage.name).exists())

    def test_cleanup_failure_after_core_effect_is_unknown(self):
        import hashlib
        result={'sha256':self.stage.sha256,'blob_ref':self.stage.sha256,
            'bytes':self.stage.bytes,'media_type':'application/pdf'}
        with patch.object(self.broker.core,'service',return_value=result):
            with patch('adapters.share_intake.original_adopter.os.unlink',side_effect=PermissionError('test')):
                with self.assertRaises(CoreUnavailable):self.client.adopt_staged(self.stage,self.args)
        self.assertTrue((self.worker/self.stage.name).exists())

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from dataclasses import replace
from adapters.link_intake.locators import EphemeralLocators
from adapters.capability_contracts import MaterialRef, CapabilityResult
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry, DeliveryBinding
from adapters.link_intake.retention import Retention, HostBinding, AuthorizationError
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.tests.test_contracts import resolution
from adapters.link_intake.tests.test_fetch import Transport, Response, PDF

class NoDomainRecords:
    def find(self,material,binding): return None
    def resolve(self,opaque_ref,binding): return None

class Authority:
    allowed=True
    def __init__(self): self.calls=[]
    def authorize(self,selector,*,owner,task,resource,action):
        self.calls.append((selector,owner,task,resource,action)); return self.allowed
class Provider:
    def __init__(self,locators=None): self.locators=locators
    def can_handle(self,url): return True
    def resolve(self,url,host_ctx):
        r=resolution('private')
        if self.locators is not None:
            c=r.candidates[0]
            c=replace(c,locator=self.locators.issue('https://example.org/file',c.expires_at))
            r=replace(r,candidates=(c,))
        return r

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp/assisthub-qle-20261007/L')
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.stage=self.root/'stage'; self.stage.mkdir(mode=0o700)
        env=patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.stage)})
        env.start(); self.addCleanup(env.stop)
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'public.sock',
                               host_socket_path=self.root/'host.sock',service_scopes={})
        self.server.start(); self.addCleanup(self.server.stop)
        self.client=CoreClient(self.root/'host.sock')
        self.authority=Authority(); self.binding=HostBinding('synthetic-owner','synthetic-task','current-source')
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.retention=Retention(self.root/'retained',self.authority,existing_records=NoDomainRecords())
        self.transport=Transport([Response()])
        self.fetcher=SecureFetcher(self.stage,resolver=lambda h,p:['93.184.216.34'],
                                  transport=self.transport,clock=self.clock)
        self.locators=EphemeralLocators(self.binding,clock=self.clock)
        self.service=LinkIntakeService(ProviderRegistry({'fixture':Provider(self.locators)}),self.fetcher,self.client,
                                      self.retention,self.binding,self.locators,clock=self.clock)
    def staged(self):
        receipt=self.service.resolve('https://example.org/item',{})
        self.assertEqual(receipt.phase,'resolve'); self.assertEqual(receipt.status,'ok')
        fetched=self.service.fetch(receipt.result,['original'])[0]
        self.assertEqual(fetched.status,'ok'); self.assertIsNone(fetched.original)
        return fetched.result
    def acquired(self):
        adopted=self.service.adopt(self.staged())
        self.assertEqual(adopted.status,'ok'); self.assertIsInstance(adopted.original,MaterialRef)
        return adopted
    def test_real_host_socket_adopt_and_original_readback(self):
        adopted=self.acquired(); ref=adopted.original
        self.assertEqual(ref.sha256,hashlib.sha256(PDF).hexdigest())
        self.assertEqual(ref.source_ref['access'],'private')
        self.assertEqual((self.root/'blobs'/ref.blob_ref).read_bytes(),PDF)
        self.assertEqual(list(self.stage.iterdir()),[])
        self.assertEqual(self.retention.get(adopted.result,self.binding,'read'),ref)
        self.assertEqual(self.service.read(adopted.result,lambda m: (self.root/'blobs'/m.blob_ref).read_bytes()),PDF)
    def test_large_bytes_do_not_enter_core_line(self):
        self.transport.responses=[Response(PDF+b'x'*(9*1024*1024))]
        with patch.object(self.client,'service',wraps=self.client.service) as call:
            adopted=self.acquired()
        args=call.call_args.args
        self.assertEqual(args[:2],('materials','adopt_original'))
        self.assertEqual(set(args[2]),{'staged_name','declared_mime','original_name','source_ref'})
        self.assertLess(len(json.dumps(args)),4096)
        self.assertGreater((self.root/'blobs'/adopted.original.blob_ref).stat().st_size,8*1024*1024)
    def test_interrupted_fetch_and_wrong_mime_never_mint_material(self):
        self.transport.responses=[Response(headers={'content-length':'999'})]
        failed=self.service.fetch(self.service.resolve('https://example.org/item',{}).result,['original'])[0]
        self.assertEqual(failed.status,'failed'); self.assertIsNone(failed.original)
        self.assertEqual(list(self.stage.iterdir()),[])
        self.transport.responses=[Response(b'<html>login</html>')]
        adopted=self.service.adopt(self.staged())
        self.assertEqual(adopted.status,'failed'); self.assertIsNone(adopted.original)
        self.assertEqual(list((self.root/'blobs').iterdir()),[])
    def test_modified_staging_and_forged_token_rejected_before_core(self):
        token=self.staged(); next(self.stage.iterdir()).write_bytes(PDF+b'changed')
        with patch.object(self.client,'service',side_effect=AssertionError('must not adopt modified file')):
            self.assertEqual(self.service.adopt(token).status,'failed')
            self.assertEqual(self.service.adopt('stage:forged').status,'failed')
    def test_public_socket_denial_keeps_stage(self):
        self.service.core=CoreClient(self.root/'public.sock')
        adopted=self.service.adopt(self.staged())
        self.assertEqual(adopted.status,'failed'); self.assertIsNone(adopted.original)
        self.assertEqual(len(list(self.stage.iterdir())),1)
    def test_failed_derive_publish_preserve_original_and_separate_receipts(self):
        a=self.acquired()
        class Derive:
            def derive(self,*args,**kw): return CapabilityResult('failed',None,(),('asr_failed',),(),None)
        class Delivery:
            def publish(self,*args,**kw): return CapabilityResult('failed',None,(),('delivery_failed',),(),None)
        self.service.deriver=Derive(); self.service.publisher=Delivery()
        d=self.service.derive(a.result,['transcript'])
        p=self.service.publish([a.result],DeliveryBinding('synthetic-target','synthetic-delivery-request'))
        self.assertEqual((d.phase,d.status,p.phase,p.status),('derive','failed','publish','failed'))
        self.assertEqual(d.original,a.original); self.assertEqual(p.to_dict()['result']['originals'][0],a.original.to_dict())
        self.assertTrue((self.root/'blobs'/a.original.blob_ref).exists())
        self.assertNotIn('private detail',str(d.to_dict()))
    def test_unknown_running_jobs_no_resend_and_port_retains_opaque_before_job(self):
        a=self.acquired(); calls=[]
        class Derive:
            def derive(inner,material,outputs,*,opaque_ref,binding,authorize):
                self.assertEqual(self.retention.get(opaque_ref,binding,'derive'),material)
                calls.append(opaque_ref)
                return CapabilityResult('unknown',None,(),('provider_state_unknown',),(),'synthetic-job')
        self.service.deriver=Derive()
        first=self.service.derive(a.result,['transcript']); second=self.service.derive(a.result,['transcript'])
        self.assertEqual(first.status,'unknown'); self.assertEqual(second,first); self.assertEqual(len(calls),1)
    def test_revocation_and_authority_unavailable_block_read_derive_export(self):
        a=self.acquired(); self.authority.allowed=False
        with self.assertRaises(AuthorizationError): self.service.read(a.result,lambda m: PDF)
        self.assertEqual(self.service.derive(a.result,['summary']).status,'needs_authorization')
        self.assertEqual(self.service.publish([a.result],DeliveryBinding('target','synthetic-delivery-request')).status,'needs_authorization')
        self.authority.allowed=None
        with self.assertRaises(AuthorizationError): self.retention.get(a.result,self.binding,'read')
    def test_revocation_during_read_and_derive_discards_result(self):
        a=self.acquired()
        def read(m): self.authority.allowed=False; return PDF
        with self.assertRaises(AuthorizationError): self.service.read(a.result,read)
        self.authority.allowed=True
        class Derive:
            def derive(inner,*args,**kw): self.authority.allowed=False; return None
        self.service.deriver=Derive()
        self.assertEqual(self.service.derive(a.result,['summary']).status,'needs_authorization')
    def test_model_owner_credentials_and_delivery_dict_are_not_accepted(self):
        self.assertEqual(self.service.resolve('https://example.org/a',{'owner':'other'}).status,'failed')
        self.assertEqual(self.service.resolve('https://example.org/a',{'authorization':'secret'}).status,'failed')
        a=self.acquired()
        self.assertEqual(self.service.publish([a.result],{'target':'model-recipient'}).status,'failed')
    def test_gc_unadopted_expired_and_uncertain_adoption_preserved(self):
        token=self.staged()
        self.service.clock=lambda:datetime(2026,10,8,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),1); self.assertFalse(list(self.stage.iterdir()))
        self.service.clock=self.clock; self.transport.responses=[Response()]; token=self.staged()
        from assisthub_core.core_protocol import CoreUnavailable
        with patch.object(self.client,'service',side_effect=CoreUnavailable('uncertain')):
            self.assertEqual(self.service.adopt(token).status,'unknown')
        self.service.clock=lambda:datetime(2026,10,8,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),0); self.assertTrue(list(self.stage.iterdir()))
    def test_provider_failure_isolated(self):
        class Broken(Provider):
            def can_handle(self,url): raise RuntimeError('provider down')
        registry=ProviderRegistry({'broken':Broken(),'fixture':Provider()})
        self.service.providers=registry
        self.assertEqual(self.service.resolve('https://example.org/item',{}).status,'ok')
    def test_read_wrong_original_bytes_rejected(self):
        a=self.acquired()
        with self.assertRaisesRegex(ValueError,'original_bytes_mismatch'):
            self.service.read(a.result,lambda m: b'changed original')
    def test_unissued_resolution_cannot_select_host_locators(self):
        with patch.object(self.service.locators,'resolve',side_effect=AssertionError('no locator access')) as locator:
            rejected=self.service.fetch(resolution('private'),['original'])[0]
        self.assertEqual(rejected.status,'failed'); locator.assert_not_called()
    def test_replayed_adoption_does_not_use_stored_grant(self):
        token=self.staged(); first=self.service.adopt(token)
        self.authority.allowed=False
        self.assertEqual(self.service.adopt(token).status,'needs_authorization')
        self.assertTrue((self.root/'blobs'/first.original.blob_ref).exists())
    def test_retention_failure_keeps_original_and_retry_does_not_resend(self):
        token=self.staged()
        with patch.object(self.retention,'retain',side_effect=OSError('disk')):
            first=self.service.adopt(token)
        self.assertEqual(first.status,'partial'); self.assertIsInstance(first.original,MaterialRef)
        with patch.object(self.client,'service',side_effect=AssertionError('no repeated Core adoption')):
            second=self.service.adopt(token)
        self.assertEqual(second.status,'ok'); self.assertEqual(first.original,second.original)
    def test_wrong_core_receipt_never_mints_material_or_cleans_staging(self):
        token=self.staged()
        with patch.object(self.client,'service',return_value={'sha256':'a'*64,'bytes':1,'media_type':'application/pdf','blob_ref':'a'*64}):
            result=self.service.adopt(token)
        self.assertEqual(result.status,'unknown'); self.assertIsNone(result.original)
        self.service.clock=lambda:datetime(2026,10,8,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),0); self.assertTrue(list(self.stage.iterdir()))
    def test_original_survives_ephemeral_ttl_and_active_job_gc(self):
        a=self.acquired(); self.service.clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),0)
        self.assertEqual(self.service.read(a.result,lambda m:(self.root/'blobs'/m.blob_ref).read_bytes()),PDF)
    def test_unknown_publisher_does_not_send_again(self):
        a=self.acquired(); calls=[]
        class Delivery:
            def publish(inner,*args,**kw):
                calls.append(1); return CapabilityResult('unknown',None,(),('delivery_unknown',),(),'delivery-job')
        self.service.publisher=Delivery(); binding=DeliveryBinding('target','synthetic-delivery-request')
        self.assertEqual(self.service.publish([a.result],binding).status,'unknown')
        self.assertEqual(self.service.publish([a.result],binding).status,'unknown')
        self.assertEqual(len(calls),1)
    def test_unknown_deriver_exception_is_not_safe_failure_to_retry(self):
        a=self.acquired(); calls=[]
        class Derive:
            def derive(inner,*args,**kw): calls.append(1); raise TimeoutError('may have submitted')
        self.service.deriver=Derive()
        self.assertEqual(self.service.derive(a.result,['transcript']).status,'unknown')
        self.assertEqual(self.service.derive(a.result,['transcript']).status,'unknown')
        self.assertEqual(len(calls),1)
    def test_delivery_request_key_binds_exact_selection(self):
        a=self.acquired(); self.transport.responses=[Response(PDF+b'other')]; b=self.acquired(); calls=[]
        class Delivery:
            def publish(inner,*args,**kw): calls.append(1); return CapabilityResult('ok',{'delivered':True},(),(),(),None)
        self.service.publisher=Delivery(); binding=DeliveryBinding('target','same-request')
        self.assertEqual(self.service.publish([a.result],binding).status,'ok')
        conflict=self.service.publish([b.result],binding)
        self.assertEqual(conflict.status,'failed'); self.assertEqual(conflict.reason,'delivery_intent_conflict')
        self.assertEqual(len(calls),1)
    def test_private_source_cannot_default_to_public_in_existing_q_ranking(self):
        from adapters.search_evidence.ranking import authorized
        a=self.acquired()
        self.assertFalse(authorized({'material_ref':a.original.to_dict()},
                                    {'owner_ref':self.binding.owner,'allowed_access_scopes':()}))
    def test_authority_exception_fails_closed_before_ports(self):
        with patch.object(self.authority,'authorize',side_effect=OSError('current source unavailable')):
            self.assertEqual(self.service.resolve('https://example.org/item',{}).status,'needs_authorization')
        self.assertFalse(self.transport.calls)
    def test_fetch_revocation_cleans_only_unadopted_temp(self):
        resolved=self.service.resolve('https://example.org/item',{}).result
        response=self.transport.responses[0]; old_read=response.read
        def revoked_read(size): self.authority.allowed=False; return old_read(size)
        response.read=revoked_read
        receipt=self.service.fetch(resolved,['original'])[0]
        self.assertEqual(receipt.status,'needs_authorization'); self.assertFalse(list(self.stage.iterdir()))
    def test_durable_ref_failure_cannot_start_derivation(self):
        token=self.staged()
        with patch.object(self.retention,'retain',side_effect=OSError('disk')):
            a=self.service.adopt(token)
        self.assertEqual(a.status,'partial')
        self.assertEqual(self.service.derive(token,['summary']).status,'needs_authorization')
        self.assertTrue((self.root/'blobs'/a.original.blob_ref).exists())
    def test_repeated_running_job_and_gc_keep_original_without_resubmit(self):
        a=self.acquired(); calls=[]
        class Derive:
            def derive(inner,*args,**kw): calls.append(1); return CapabilityResult('running',None,(),(),(),'active-job')
        self.service.deriver=Derive()
        first=self.service.derive(a.result,['transcript'])
        self.service.clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),0)
        self.assertEqual(self.service.derive(a.result,['transcript']),first)
        self.assertEqual(len(calls),1); self.assertTrue((self.root/'blobs'/a.original.blob_ref).exists())

    def test_deriver_current_authority_callback_blocks_late_job_read(self):
        a=self.acquired(); callbacks=[]
        class Derive:
            def derive(inner,*args,**kw):
                self.assertIs(kw['authorize'](),True); callbacks.append(kw['authorize'])
                return CapabilityResult('running',None,(),(),(),'active-job')
        self.service.deriver=Derive()
        self.assertEqual(self.service.derive(a.result,['transcript']).status,'running')
        self.authority.allowed=False
        with self.assertRaises(AuthorizationError): callbacks[0]()
        self.assertTrue((self.root/'blobs'/a.original.blob_ref).exists())
    def test_domain_exact_ref_change_during_derive_fails_closed(self):
        class Domain:
            material=None
            def find(inner,m,b): inner.material=m; return 'domain:item'
            def resolve(inner,o,b): return inner.material
        domain=Domain(); self.retention.existing=domain; a=self.acquired()
        class Derive:
            def derive(inner,*args,**kw):
                domain.material=replace(a.original,revision='changed')
                return CapabilityResult('ok',{'text':'stale original'},(),(),(),None)
        self.service.deriver=Derive()
        self.assertEqual(self.service.derive(a.result,['summary']).status,'needs_authorization')
    def test_cached_domain_job_requires_exact_material_identity(self):
        class Domain:
            material=None
            def find(inner,m,b): inner.material=m; return 'domain:item'
            def resolve(inner,o,b): return inner.material
        domain=Domain(); self.retention.existing=domain; a=self.acquired()
        class Derive:
            def derive(inner,*args,**kw): return CapabilityResult('running',None,(),(),(),'job')
        self.service.deriver=Derive()
        self.assertEqual(self.service.derive(a.result,['summary']).status,'running')
        domain.material=replace(a.original,revision='changed')
        self.assertEqual(self.service.derive(a.result,['summary']).status,'needs_authorization')
    def test_publish_current_callback_binds_exact_domain_original(self):
        class Domain:
            material=None
            def find(inner,m,b): inner.material=m; return 'domain:item'
            def resolve(inner,o,b): return inner.material
        domain=Domain(); self.retention.existing=domain; a=self.acquired()
        class Delivery:
            def publish(inner,*args,**kw):
                domain.material=replace(a.original,revision='changed')
                kw['authorize']()
                return CapabilityResult('ok',{'delivered':True},(),(),(),None)
        self.service.publisher=Delivery()
        self.assertEqual(self.service.publish([a.result],DeliveryBinding('target','request')).status,'needs_authorization')

class HTTPStatusResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp/assisthub-qle-20261007/L/status')
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.stage=self.root/'stage'; self.stage.mkdir(mode=0o700)
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.authority=Authority(); self.binding=HostBinding('owner','task','current-selector')
        self.retention=Retention(self.root/'retention',self.authority,existing_records=NoDomainRecords())
        self.fetcher=SecureFetcher(self.stage,resolver=lambda h,p:['93.184.216.34'],
                                  transport=Transport([]),clock=self.clock)
        self.locators=EphemeralLocators(self.binding,clock=self.clock)

    def service(self,providers):
        return LinkIntakeService(ProviderRegistry(providers),self.fetcher,None,
                                 self.retention,self.binding,self.locators,clock=self.clock)

    def http_provider(self,status):
        outer=self
        class HTTPProvider:
            def can_handle(inner,url): return True
            def resolve(inner,url,host_ctx):
                outer.fetcher.transport=Transport([Response(b'private body synthetic-secret',status=status,
                                                            headers={'set-cookie':'synthetic-secret'})])
                outer.fetcher.fetch(resolution().candidates[0],'https://example.org/page?token=synthetic-secret')
                raise AssertionError('non-200 must not resolve')
        return HTTPProvider()

    def test_media_download_http_failure_preserves_safe_classification(self):
        for code,status,reason in ((401,'needs_authorization','http_access_denied'),
                (403,'needs_authorization','http_access_denied'),(404,'unavailable','not_found'),
                (410,'unavailable','not_found'),(429,'unavailable','rate_limited'),(503,'unavailable','http_unavailable')):
            with self.subTest(code=code):
                service=self.service({'fixture':Provider(self.locators)})
                resolved=service.resolve('https://example.org/item',{}).result
                self.fetcher.transport=Transport([Response(b'synthetic-secret',status=code)])
                receipt=service.fetch(resolved,['original'])[0]
                self.assertEqual((receipt.status,receipt.reason),(status,reason))
                self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))
                self.assertFalse(service._staged);self.assertFalse(list(self.stage.iterdir()))

    def test_actual_registry_and_service_preserve_all_approved_http_classifications(self):
        from adapters.link_intake.fetch import FetchError
        expected={401:('needs_authorization','http_access_denied'),
                  403:('needs_authorization','http_access_denied'),
                  404:('unavailable','not_found'),410:('unavailable','not_found'),
                  429:('unavailable','rate_limited'),500:('unavailable','http_unavailable'),
                  503:('unavailable','http_unavailable')}
        for http_status,(status,reason) in expected.items():
            with self.subTest(http_status=http_status):
                service=self.service({'http':self.http_provider(http_status)})
                with self.assertRaises(FetchError) as caught:
                    service.providers.resolve('https://example.org/item',{})
                self.assertEqual(caught.exception.http_status,http_status)
                self.assertEqual(str(caught.exception),'http_failed')
                receipt=service.resolve('https://example.org/item',{})
                self.assertEqual((receipt.status,receipt.reason),(status,reason))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))
                self.assertFalse(service._resolved); self.assertFalse(service._staged)
                self.assertFalse(list(self.stage.iterdir()))

    def test_http_failure_never_preempts_matching_successful_fallback(self):
        for status in (401,403,404,410,429,503):
            with self.subTest(status=status):
                service=self.service({'http':self.http_provider(status),'fixture':Provider(self.locators)})
                receipt=service.resolve('https://example.org/item',{})
                self.assertEqual(receipt.status,'ok'); self.assertEqual(receipt.result.source,'fixture')
                self.assertIn(receipt.result,service._resolved)
                self.assertFalse(list(self.stage.iterdir()))

    def test_matching_failures_aggregate_finite_status_deterministically(self):
        from adapters.link_intake.fetch import FetchError
        # Access denial > unauthorized > rate limit > other HTTP > absence.
        for statuses,selected in (((404,429),429),((429,404),429),((401,403),403),
                                  ((403,401),403),((410,503),503),((404,410),404)):
            registry=ProviderRegistry({str(i):self.http_provider(status) for i,status in enumerate(statuses)})
            with self.subTest(statuses=statuses),self.assertRaises(FetchError) as caught:
                registry.resolve('https://example.org/item',{})
            self.assertEqual(caught.exception.http_status,selected)
            self.assertEqual(vars(caught.exception),{'http_status':selected})

    def test_typed_exception_messages_and_arbitrary_metadata_never_leak(self):
        from adapters.link_intake.fetch import FetchError
        class Typed:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise FetchError('credential=synthetic-secret locator:secret',http_status=429)
        class Untyped:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx):
                error=RuntimeError('synthetic-secret'); error.http_status=401; raise error
        registry=ProviderRegistry({'untyped':Untyped(),'typed':Typed()})
        with self.assertRaises(FetchError) as caught: registry.resolve('https://example.org/item',{})
        self.assertEqual(caught.exception.http_status,429)
        self.assertEqual(caught.exception.args,('http_failed',))
        self.assertIsNone(caught.exception.__cause__); self.assertIsNone(caught.exception.__context__)
        receipt=self.service(registry.providers).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('unavailable','rate_limited'))
        self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))

    def test_unknown_wrapped_and_malformed_errors_remain_honest_failures(self):
        from adapters.link_intake.fetch import FetchError
        class Unknown:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise RuntimeError('synthetic-secret')
        class Legacy:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise FetchError('download_failed')
        class Mutated:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx):
                error=FetchError('synthetic-secret'); error.http_status='401'; raise error
        class Wrapped:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx):
                try: raise FetchError('synthetic-secret',http_status=403)
                except FetchError: raise ValueError('provider_http_unavailable')
        for provider in (Unknown(),Legacy(),Mutated(),Wrapped()):
            with self.subTest(provider=type(provider).__name__):
                receipt=self.service({'unknown':provider}).resolve('https://example.org/item',{})
                self.assertIn(receipt.status,('unavailable','failed'))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))

    def test_nonmatching_provider_and_can_handle_errors_do_not_supply_status(self):
        from adapters.link_intake.fetch import FetchError
        class Nonmatching:
            def can_handle(inner,url): return False
            def resolve(inner,url,ctx): raise FetchError('http_failed',http_status=401)
        class BrokenProbe:
            def can_handle(inner,url): raise FetchError('synthetic-secret',http_status=403)
        receipt=self.service({'no':Nonmatching(),'probe':BrokenProbe()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))

    def test_current_authority_denial_still_blocks_provider_and_fallback(self):
        self.authority.allowed=False
        service=self.service({'http':self.http_provider(403),'fixture':Provider(self.locators)})
        with patch.object(service.providers,'resolve',side_effect=AssertionError('authority must precede provider')) as call:
            receipt=service.resolve('https://example.org/item',{})
        call.assert_not_called()
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','current_authority_required'))
        self.assertFalse(service._resolved)
    def test_service_receipts_report_http_failure_instead_of_generic_resolution_failed(self):
        for code,status,reason in ((401,'needs_authorization','http_access_denied'),
                                  (403,'needs_authorization','http_access_denied'),
                                  (404,'unavailable','not_found'),(410,'unavailable','not_found'),
                                  (429,'unavailable','rate_limited'),(503,'unavailable','http_unavailable')):
            with self.subTest(code=code):
                receipt=self.service({'http':self.http_provider(code)}).resolve('https://example.org/item',{})
                self.assertEqual((receipt.status,receipt.reason),(status,reason))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.assertFalse(list(self.stage.iterdir()))
    def test_broken_typed_metadata_does_not_break_successful_fallback(self):
        from adapters.link_intake.fetch import FetchError
        class BrokenMetadata(FetchError):
            def __getattribute__(inner,name):
                if name=='http_status': raise RuntimeError('synthetic-secret')
                return super().__getattribute__(name)
        class Broken:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise BrokenMetadata('synthetic-secret')
        service=self.service({'broken':Broken(),'fixture':Provider(self.locators)})
        self.assertEqual(service.resolve('https://example.org/item',{}).status,'ok')
        receipt=self.service({'broken':Broken()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
        self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))

class PayloadResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='link-payload-')
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.stage=self.root/'stage'; self.stage.mkdir(mode=0o700)
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.authority=Authority(); self.binding=HostBinding('owner','task','current-selector')
        self.retention=Retention(self.root/'retention',self.authority,existing_records=NoDomainRecords())
        self.fetcher=SecureFetcher(self.stage,resolver=lambda h,p:['93.184.216.34'],
                                  transport=Transport([]),clock=self.clock)
        self.locators=EphemeralLocators(self.binding,clock=self.clock)

    def error(self,reason):
        from adapters.link_intake.errors import ProviderResolutionError
        return ProviderResolutionError(reason)

    def provider(self,reason):
        outer=self
        class PayloadProvider:
            def can_handle(inner,url): return True
            def resolve(inner,url,host_ctx): raise outer.error(reason)
        return PayloadProvider()

    def service(self,providers):
        return LinkIntakeService(ProviderRegistry(providers),self.fetcher,None,
                                 self.retention,self.binding,self.locators,clock=self.clock)

    def test_finite_contract_generic_display_and_no_http_metadata(self):
        from adapters.link_intake.errors import ProviderResolutionError
        for reason in ('private','deleted','rate_limited','unavailable','unsupported'):
            with self.subTest(reason=reason):
                error=self.error(reason)
                self.assertIs(type(error),ProviderResolutionError)
                self.assertIsInstance(error,ValueError); self.assertEqual(error.reason,reason)
                self.assertEqual(error.args,('provider_resolution_failed',))
                self.assertEqual(str(error),'provider_resolution_failed')
                self.assertEqual(repr(error),"ProviderResolutionError('provider_resolution_failed')")
                self.assertFalse(hasattr(error,'http_status'))
                with self.assertRaises(AttributeError): error.http_status=403

    def test_constructor_bad_values_types_and_metadata_are_strict_and_sanitized(self):
        from adapters.link_intake.errors import ProviderResolutionError
        class SecretStr(str):
            def __str__(inner): raise AssertionError('never stringify bad input')
        for reason in (None,True,False,0,1,1.0,{},[],(),set(),SecretStr('private'),
                       'PRIVATE',' private','private ','','secret=https://example.org/?token=synthetic-secret'):
            with self.subTest(kind=type(reason).__name__),self.assertRaises(ValueError) as caught:
                self.error(reason)
            self.assertEqual(str(caught.exception),'invalid_provider_resolution_reason')
            self.assertNotIn('synthetic-secret',repr(caught.exception))
        for key in ('url','body','metadata','http_status'):
            with self.subTest(key=key),self.assertRaises(TypeError) as caught:
                ProviderResolutionError('private',**{key:'synthetic-secret'})
            self.assertNotIn('synthetic-secret',str(caught.exception))

    def test_registry_and_service_preserve_unanimous_typed_payload_categories(self):
        from adapters.link_intake.errors import ProviderResolutionError
        for reason in ('private','deleted','rate_limited','unavailable','unsupported'):
            with self.subTest(reason=reason):
                service=self.service({'a':self.provider(reason),'b':self.provider(reason)})
                with self.assertRaises(ProviderResolutionError) as caught:
                    service.providers.resolve('https://example.org/item',{})
                self.assertEqual(caught.exception.reason,reason)
                self.assertIsNone(caught.exception.__cause__); self.assertIsNone(caught.exception.__context__)
                receipt=service.resolve('https://example.org/item',{})
                self.assertEqual((receipt.status,receipt.reason),
                                 ('needs_authorization' if reason=='private' else 'unavailable',reason))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.assertFalse(service._resolved); self.assertFalse(service._staged)
                self.assertFalse(list(self.stage.iterdir()))

    def test_matching_success_wins_over_every_typed_payload_failure(self):
        for reason in ('private','deleted','rate_limited','unavailable','unsupported'):
            with self.subTest(reason=reason):
                service=self.service({'failure':self.provider(reason),'fixture':Provider(self.locators)})
                receipt=service.resolve('https://example.org/item',{})
                self.assertEqual(receipt.status,'ok'); self.assertEqual(receipt.result.source,'fixture')
                self.assertIn(receipt.result,service._resolved)

    def test_conflicting_payload_reasons_are_generic_in_both_provider_orders(self):
        from itertools import combinations
        reasons=('private','deleted','rate_limited','unavailable','unsupported')
        for left,right in combinations(reasons,2):
            for pair in ((left,right),(right,left)):
                with self.subTest(pair=pair):
                    receipt=self.service({'a':self.provider(pair[0]),'b':self.provider(pair[1])}).resolve('https://example.org/item',{})
                    self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))

    def test_untyped_unknown_conflict_never_declares_private_or_deleted(self):
        class Unknown:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx):
                error=ValueError('synthetic-secret'); error.reason='private'; error.http_status=401
                raise error
        for reason in ('private','deleted','rate_limited','unsupported'):
            for providers in ({'known':self.provider(reason),'unknown':Unknown()},
                              {'unknown':Unknown(),'known':self.provider(reason)}):
                with self.subTest(reason=reason):
                    receipt=self.service(providers).resolve('https://example.org/item',{})
                    self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
                    self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))
        receipt=self.service({'unknown':Unknown()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))

    def test_nonmatching_and_broken_probe_never_supply_payload_classification(self):
        outer=self
        class Nonmatching:
            def can_handle(inner,url): return False
            def resolve(inner,url,ctx): raise outer.error('private')
        class BrokenProbe:
            def can_handle(inner,url): raise outer.error('deleted')
        for provider in (Nonmatching(),BrokenProbe()):
            receipt=self.service({'probe':provider}).resolve('https://example.org/item',{})
            self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
        receipt=self.service({'known':self.provider('private'),'probe':BrokenProbe()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
        receipt=self.service({'known':self.provider('private'),'no':Nonmatching()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','private'))

    def test_http_and_payload_consensus_keeps_actual_http_evidence(self):
        from adapters.link_intake.fetch import FetchError
        outer=self
        class HTTP:
            def __init__(inner,code): inner.code=code
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise FetchError('http_failed',http_status=inner.code)
        for reason,code,status,display in (('private',403,'needs_authorization','http_access_denied'),
                                          ('deleted',404,'unavailable','not_found'),
                                          ('rate_limited',429,'unavailable','rate_limited'),
                                          ('unavailable',503,'unavailable','http_unavailable')):
            for providers in ({'p':self.provider(reason),'h':HTTP(code)}, {'h':HTTP(code),'p':self.provider(reason)}):
                with self.subTest(reason=reason,code=code):
                    service=outer.service(providers)
                    with self.assertRaises(FetchError) as caught: service.providers.resolve('https://example.org/item',{})
                    self.assertEqual(caught.exception.http_status,code)
                    receipt=service.resolve('https://example.org/item',{})
                    self.assertEqual((receipt.status,receipt.reason),(status,display))

    def test_http_payload_disagreement_never_misdeclares_private_or_deleted(self):
        from adapters.link_intake.fetch import FetchError
        class HTTP:
            def __init__(inner,code): inner.code=code
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise FetchError('http_failed',http_status=inner.code)
        for reason,code in (('private',404),('deleted',403),('private',429),('unsupported',503),('deleted',500)):
            for providers in ({'p':self.provider(reason),'h':HTTP(code)}, {'h':HTTP(code),'p':self.provider(reason)}):
                with self.subTest(reason=reason,code=code):
                    receipt=self.service(providers).resolve('https://example.org/item',{})
                    self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
        service=self.service({'p':self.provider('private'),'auth':HTTP(403),'notfound':HTTP(404)})
        self.assertEqual((service.resolve('https://example.org/item',{}).status,
                          service.resolve('https://example.org/item',{}).reason),('unavailable','unavailable'))

    def test_reason_mutation_cannot_promote_classification(self):
        error=self.error('unsupported')
        for name,value in (('reason','private'),('_reason','deleted'),('_declared_reason','private')):
            with self.subTest(name=name),self.assertRaises(AttributeError): setattr(error,name,value)
        error.__dict__['reason']='private'
        self.assertEqual(error.reason,'unsupported')
        error.args=('synthetic-secret',)
        self.assertEqual(str(error),'provider_resolution_failed')
        self.assertNotIn('synthetic-secret',repr(error))
        # Even invasive storage mutation is revalidated against constructor intent.
        object.__setattr__(error,'_reason','private')
        class Corrupt:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise error
        receipt=self.service({'corrupt':Corrupt()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
        service=self.service({'good':self.provider('deleted'),'corrupt':Corrupt()})
        self.assertEqual((service.resolve('https://example.org/item',{}).status,
                          service.resolve('https://example.org/item',{}).reason),('unavailable','unavailable'))

    def test_invalid_mutated_storage_and_custom_subclasses_fail_closed_without_methods(self):
        from adapters.link_intake.errors import ProviderResolutionError
        class Malicious(ProviderResolutionError):
            def __getattribute__(inner,name):
                if name in ('reason','_reason','_declared_reason'): raise AssertionError('no subclass metadata calls')
                return super().__getattribute__(name)
            def __str__(inner): raise AssertionError('never stringify a leaf error')
        for value in (True,{},[],None,'secret=synthetic-secret'):
            error=self.error('private'); object.__setattr__(error,'_reason',value)
            with self.subTest(value=type(value).__name__):
                service=self.service({})
                with patch.object(service.providers,'resolve',side_effect=error): receipt=service.resolve('https://example.org/item',{})
                self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
                self.assertNotIn('synthetic-secret',json.dumps(receipt.to_dict()))
        malicious=Malicious('private')
        class Bad:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise malicious
        receipt=self.service({'bad':Bad()}).resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
        self.assertEqual(self.service({'bad':Bad(),'fixture':Provider(self.locators)}).resolve('https://example.org/item',{}).status,'ok')
        service=self.service({})
        with patch.object(service.providers,'resolve',side_effect=malicious): receipt=service.resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))

    def test_service_revalidates_finite_error_directly(self):
        for reason in ('private','deleted','rate_limited','unavailable','unsupported'):
            service=self.service({})
            with patch.object(service.providers,'resolve',side_effect=self.error(reason)):
                receipt=service.resolve('https://example.org/item',{})
            self.assertEqual((receipt.status,receipt.reason),('needs_authorization' if reason=='private' else 'unavailable',reason))

    def test_current_host_authority_pre_and_post_checks_remain_real(self):
        self.authority.allowed=False; service=self.service({'p':self.provider('private'),'fixture':Provider(self.locators)})
        with patch.object(service.providers,'resolve',side_effect=AssertionError('precheck first')) as call:
            receipt=service.resolve('https://example.org/item',{})
        call.assert_not_called(); self.assertEqual(receipt.reason,'current_authority_required')
        self.authority.allowed=True; outer=self
        class Revoke(Provider):
            def resolve(inner,url,ctx):
                result=super().resolve(url,ctx); outer.authority.allowed=False; return result
        service=self.service({'p':self.provider('unsupported'),'fixture':Revoke(self.locators)})
        receipt=service.resolve('https://example.org/item',{})
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','current_authority_required'))
        self.assertFalse(service._resolved)

class RepresentationServiceTests(unittest.TestCase):
    setUp=ServiceTests.setUp
    staged=ServiceTests.staged
    acquired=ServiceTests.acquired

    def html_resolution(self, mime='text/html'):
        class OriginalProvider(Provider):
            def resolve(inner,url,ctx):
                base=super().resolve(url,ctx)
                candidate=replace(base.candidates[0],mime=mime,kind='web',original_name='original')
                return replace(base,kind='web',candidates=(candidate,))
            def validate_original(inner,resolution,candidate,stage):
                # Explicit foundation fixture port, not a real provider parser.
                self.assertIn(candidate,resolution.candidates)
                self.assertEqual(stage.bytes,(self.stage/stage.name).stat().st_size)
                return None
        self.service.providers=ProviderRegistry({'fixture':OriginalProvider(self.locators)})
        receipt=self.service.resolve('https://example.org/item',{})
        self.assertEqual(receipt.status,'ok')
        return receipt.result

    def wire(self, body, headers=()):
        from adapters.link_intake.tests.test_fetch import _WireTransport
        self.fetcher.transport=_WireTransport([(body,headers,200)])

    def assert_no_material(self):
        self.assertEqual(list((self.root/'blobs').iterdir()),[])
        self.assertEqual(list((self.root/'retained').iterdir()),[])

    def test_json_refetch_honest_lying_absent_conflicting_malformed_never_calls_core(self):
        headers_cases=[ [('Content-Type','application/json')], [('Content-Type','text/html')], [],
                        [('Content-Type','text/html'),('Content-Type','application/json')],
                        [('Content-Type','broken raw secret')] ]
        resolution=self.html_resolution()
        for headers in headers_cases:
            self.wire(b'{"error":"secret"}',headers)
            with self.subTest(case=headers_cases.index(headers)),patch.object(self.client,'service',wraps=self.client.service) as call:
                fetched,=self.service.fetch(resolution,['original'])
            self.assertEqual(fetched.status,'failed'); self.assertIsNone(fetched.result); self.assertIsNone(fetched.original)
            self.assertNotIn('secret',str(fetched.to_dict())); call.assert_not_called()
            self.assertEqual(self.service._staged,{})
            self.assertEqual(list(self.stage.iterdir()),[]); self.assert_no_material()

    def test_actual_html_core_adoption_authorized_readback_and_replay(self):
        from adapters.link_intake.tests.test_fetch import HTML
        resolution=self.html_resolution(); self.wire(HTML,[('Content-Type','text/html; charset=utf-8')])
        fetched,=self.service.fetch(resolution,['original'])
        self.assertEqual(fetched.status,'ok'); self.assertIsNone(fetched.original)
        with patch.object(self.client,'service',wraps=self.client.service) as calls:
            adopted=self.service.adopt(fetched.result)
            replay=self.service.adopt(fetched.result)
        self.assertEqual(adopted.status,'ok'); self.assertEqual(adopted,replay); self.assertEqual(calls.call_count,1)
        self.assertEqual(adopted.original.mime,'text/html')
        self.assertEqual(adopted.original.sha256,hashlib.sha256(HTML).hexdigest())
        self.assertEqual(self.service.read(adopted.result,lambda ref:(self.root/'blobs'/ref.blob_ref).read_bytes()),HTML)
        self.assertEqual(list(self.stage.iterdir()),[])
        self.authority.allowed=False
        self.assertEqual(self.service.adopt(fetched.result).status,'needs_authorization')

    def test_adopt_preflight_refuses_validly_staged_json_and_invalidates_token(self):
        resolution=self.html_resolution(); candidate=resolution.candidates[0]
        self.wire(b'{"secret":"not HTML"}',[('Content-Type','text/html')])
        # Deliberate host-side injection exercises adopt independently of fetch's guard.
        stage=self.fetcher.fetch(candidate,self.locators.resolve(candidate.locator,binding=self.binding))
        token='stage:preflight-test'
        self.service._staged[token]={'stage':stage,'resolution':resolution,'candidate':candidate,
                                     'state':'fetched','material':None,'receipt':None}
        with patch.object(self.client,'service',wraps=self.client.service) as calls:
            receipt=self.service.adopt(token)
            repeated=self.service.adopt(token)
        self.assertEqual(receipt.status,'failed'); self.assertIsNone(receipt.original)
        self.assertEqual(repeated.status,'failed'); calls.assert_not_called()
        self.assertEqual(list(self.stage.iterdir()),[]); self.assertEqual(self.service._staged,{})
        self.assert_no_material()

    def test_current_authority_before_fetch_and_after_guard_cleans_stage(self):
        from adapters.link_intake.tests.test_fetch import HTML
        resolution=self.html_resolution(); self.wire(HTML)
        self.authority.allowed=False
        self.assertEqual(self.service.fetch(resolution,['original'])[0].status,'needs_authorization')
        self.assertFalse(self.fetcher.transport.calls)
        self.authority.allowed=True
        original=self.fetcher.verify_representation
        for value in (False,None):
            self.wire(HTML)
            def revoke(stage,mime): original(stage,mime); self.authority.allowed=value
            with patch.object(self.fetcher,'verify_representation',side_effect=revoke):
                receipt,=self.service.fetch(resolution,['original'])
            self.assertEqual(receipt.status,'needs_authorization'); self.assertIsNone(receipt.result)
            self.assertEqual(list(self.stage.iterdir()),[]); self.assert_no_material()
            self.authority.allowed=True

    def test_adopt_rechecks_current_authority_after_guard_before_rpc(self):
        from adapters.link_intake.tests.test_fetch import HTML
        resolution=self.html_resolution(); self.wire(HTML)
        fetched,=self.service.fetch(resolution,['original']); original=self.fetcher.verify_representation
        def revoke(stage,mime): original(stage,mime); self.authority.allowed=None
        with patch.object(self.fetcher,'verify_representation',side_effect=revoke),patch.object(self.client,'service',wraps=self.client.service) as calls:
            receipt=self.service.adopt(fetched.result)
        self.assertEqual(receipt.status,'needs_authorization'); self.assertIsNone(receipt.original)
        calls.assert_not_called(); self.assert_no_material()
        self.assertEqual(len(list(self.stage.iterdir())),1)  # Authorized retry remains possible.

    def test_optional_candidate_failure_preserves_successful_original(self):
        from adapters.link_intake.tests.test_fetch import _WireTransport
        resolution=self.html_resolution()
        candidate=resolution.candidates[0]
        other=replace(candidate,candidate_id='optional-pdf',mime='application/pdf',kind='document')
        resolution=replace(resolution,candidates=(candidate,other))
        self.service._resolved.add(resolution)
        self.fetcher.transport=_WireTransport([(b'{"error":1}',[],200),(PDF,[],200)])
        failed,good=self.service.fetch(resolution,['original','optional-pdf'])
        self.assertEqual(failed.status,'failed'); self.assertEqual(good.status,'ok')
        adopted=self.service.adopt(good.result)
        self.assertEqual(adopted.status,'ok'); self.assertEqual(adopted.original.mime,'application/pdf')
        self.assertEqual(list(self.stage.iterdir()),[])

    def test_supported_binary_formats_pass_unchanged_actual_core(self):
        import io, zipfile
        formats=[('image/png',b'\x89PNG\r\n\x1a\n\xff\x00fixture'),
                 ('image/jpeg',b'\xff\xd8\xff\xe0\x00fixture'),('image/gif',b'GIF89a\x00fixture'),
                 ('image/webp',b'RIFF\x10\x00\x00\x00WEBP\xfffixture'),
                 ('video/mp4',b'\x00\x00\x00\x18ftypisom\x00fixture'),
                 ('audio/mpeg',b'ID3\xff\x00fixture'),('audio/wav',b'RIFF\x10\x00\x00\x00WAVE\xfffixture'),
                 ('audio/mp4',b'\x00\x00\x00\x18ftypM4A \xfffixture'),('application/pdf',PDF)]
        for name,mime in [('word/document.xml','application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
                          ('xl/workbook.xml','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
                          ('ppt/presentation.xml','application/vnd.openxmlformats-officedocument.presentationml.presentation')]:
            data=io.BytesIO()
            with zipfile.ZipFile(data,'w') as archive:
                archive.writestr('[Content_Types].xml','<Types/>'); archive.writestr(name,'<root/>')
            formats.append((mime,data.getvalue()))
        for mime,body in formats:
            with self.subTest(mime=mime):
                resolution=self.html_resolution(mime); self.wire(body,[('Content-Type','application/octet-stream')])
                fetched,=self.service.fetch(resolution,['original'])
                self.assertEqual(fetched.status,'ok')
                adopted=self.service.adopt(fetched.result)
                self.assertEqual(adopted.status,'ok'); self.assertEqual(adopted.original.mime,mime)
                self.assertEqual(adopted.original.sha256,hashlib.sha256(body).hexdigest())
                self.assertEqual((self.root/'blobs'/adopted.original.blob_ref).read_bytes(),body)
        self.assertEqual(list(self.stage.iterdir()),[])

    def test_unknown_effect_never_reruns_guard_resends_or_discards(self):
        from adapters.link_intake.tests.test_fetch import HTML
        from assisthub_core.core_protocol import CoreUnavailable
        resolution=self.html_resolution(); self.wire(HTML)
        fetched,=self.service.fetch(resolution,['original'])
        with patch.object(self.client,'service',side_effect=CoreUnavailable('raw secret')) as calls:
            receipt=self.service.adopt(fetched.result)
        self.assertEqual(receipt.status,'unknown'); calls.assert_called_once()
        with (patch.object(self.fetcher,'verify_representation',side_effect=AssertionError('no new guard')),
              patch.object(self.client,'service',side_effect=AssertionError('no resend'))):
            repeated=self.service.adopt(fetched.result)
        self.assertEqual(repeated.status,'unknown'); self.assertEqual(len(list(self.stage.iterdir())),1)
        self.service.clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),0); self.assertIsNone(receipt.original)

    def test_cleanup_failure_is_sanitized_and_changed_file_is_not_deleted(self):
        from adapters.link_intake.tests.test_fetch import HTML
        resolution=self.html_resolution(); self.wire(HTML)
        original=self.fetcher.verify_representation
        def damage(stage,mime):
            original(stage,mime); (self.stage/stage.name).write_bytes(b'changed file raw secret')
            raise RuntimeError('raw secret URL')
        with patch.object(self.fetcher,'verify_representation',side_effect=damage):
            fetched,=self.service.fetch(resolution,['original'])
        self.assertEqual(fetched.status,'failed'); self.assertIsNone(fetched.result)
        self.assertNotIn('secret',str(fetched.to_dict())); self.assertEqual(len(list(self.stage.iterdir())),1)
        self.assert_no_material()

    def test_arbitrary_guard_error_cleans_verified_owned_stage_without_leaking(self):
        from adapters.link_intake.tests.test_fetch import HTML
        resolution=self.html_resolution(); self.wire(HTML)
        with patch.object(self.fetcher,'verify_representation',side_effect=RuntimeError('secret URL body')):
            fetched,=self.service.fetch(resolution,['original'])
        self.assertEqual(fetched.status,'failed'); self.assertNotIn('secret',str(fetched.to_dict()))
        self.assertEqual(list(self.stage.iterdir()),[]); self.assert_no_material()

class _SemanticFixtureProvider(Provider):
    """Explicit bounded read-only foundation port; no actual leaf semantics."""
    def __init__(self,locators,fetcher):
        super().__init__(locators); self.fetcher=fetcher; self.action=None; self.seen=[]
    def resolve(self,url,host_ctx):
        result=super().resolve(url,host_ctx)
        candidate=replace(result.candidates[0],kind='web',mime='text/html',original_name='fixture.html')
        return replace(result,kind='web',candidates=(candidate,))
    def validate_original(self,resolution,candidate,stage):
        with (self.fetcher.root/stage.name).open('rb') as original:
            data=original.read(4097)
        if len(data)>4096: raise ValueError('fixture parser bound')
        self.seen.append((resolution,candidate,stage.name,data))
        if self.action is not None: return self.action(resolution,candidate,stage)
        return None

class SemanticServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.stage=self.root/'stage'; self.stage.mkdir(mode=0o700)
        env=patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.stage)})
        env.start(); self.addCleanup(env.stop)
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'public.sock',
                               host_socket_path=self.root/'host.sock',service_scopes={})
        self.server.start(); self.addCleanup(self.server.stop)
        self.client=CoreClient(self.root/'host.sock')
        self.authority=Authority(); self.binding=HostBinding('synthetic-owner','semantic-fixture','current-source')
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.retention=Retention(self.root/'retained',self.authority,existing_records=NoDomainRecords())
        self.transport=Transport([])
        self.fetcher=SecureFetcher(self.stage,resolver=lambda h,p:['93.184.216.34'],transport=self.transport,clock=self.clock)
        self.locators=EphemeralLocators(self.binding,clock=self.clock)
        self.provider=_SemanticFixtureProvider(self.locators,self.fetcher)
        self.registry=ProviderRegistry({'fixture':self.provider})
        self.service=LinkIntakeService(self.registry,self.fetcher,self.client,self.retention,self.binding,self.locators,clock=self.clock)
        self.html=b'<html><body>Actual final fixture bytes</body></html>'
    def resolution(self):
        receipt=self.service.resolve('https://example.org/item',{})
        self.assertEqual(receipt.status,'ok'); return receipt.result
    def fetch(self,resolution=None):
        if resolution is None: resolution=self.resolution()
        self.transport.responses=[Response(self.html)]
        return self.service.fetch(resolution,['original'])[0]
    def inject(self,resolution=None):
        # Deliberate owned host staging exercises adopt without fetch gating.
        if resolution is None: resolution=self.resolution()
        candidate=resolution.candidates[0]; self.transport.responses=[Response(self.html)]
        stage=self.fetcher.fetch(candidate,self.locators.resolve(candidate.locator,binding=self.binding))
        self.fetcher.verify_representation(stage,candidate.mime)
        token='stage:injected-semantic'
        self.service._staged[token]={'resolution':resolution,'candidate':candidate,'stage':stage,
                                    'state':'fetched','material':None,'receipt':None}
        return token,stage
    def no_material(self):
        self.assertFalse(list((self.root/'blobs').iterdir()))
        self.assertFalse(list((self.root/'retained').iterdir()))
    def denied(self,receipt,status='unavailable',reason='unavailable'):
        self.assertEqual((receipt.status,receipt.reason),(status,reason))
        self.assertIsNone(receipt.original); self.assertIsNone(receipt.result)
        self.assertNotIn('secret',str(receipt.to_dict())); self.no_material()
    @staticmethod
    def raises(error):
        def reject(*args): raise error
        return reject

    def test_registry_protocol_routes_only_exact_owner_and_actual_stage(self):
        from adapters.link_intake.providers import LinkProvider
        from adapters.link_intake.fetch import VerifiedStage
        self.assertIn('validate_original',LinkProvider.__dict__)
        resolution=self.resolution(); token,stage=self.inject(resolution)
        self.assertIs(type(stage),VerifiedStage)
        other=unittest.mock.Mock()
        registry=ProviderRegistry({'fixture':self.provider,'other':other})
        with (patch.object(self.provider,'can_handle',side_effect=AssertionError('no matching')),
              patch.object(self.provider,'resolve',side_effect=AssertionError('no refetch'))):
            self.assertIsNone(registry.validate_original(resolution,resolution.candidates[0],stage))
        self.assertEqual(self.provider.seen[-1],(resolution,resolution.candidates[0],stage.name,self.html))
        other.validate_original.assert_not_called(); other.resolve.assert_not_called()

    def test_registry_rejects_wrong_source_full_candidate_membership_and_types(self):
        from adapters.link_intake.errors import ProviderResolutionError
        resolution=self.resolution(); token,stage=self.inject(resolution); candidate=resolution.candidates[0]
        cases=[(replace(resolution,source='unknown'),candidate,stage),
               (resolution,replace(candidate,locator='locator:different'),stage),
               (resolution,replace(candidate,candidate_id='different'),stage),
               (resolution,replace(candidate,mime='application/pdf'),stage),
               (resolution,replace(candidate,original_name='changed.html'),stage),
               ({},candidate,stage),(resolution,{},stage),(resolution,candidate,{})]
        for values in cases:
            with self.subTest(case=cases.index(values)),self.assertRaises(ProviderResolutionError) as caught:
                self.registry.validate_original(*values)
            self.assertEqual(caught.exception.reason,'unavailable')
        self.assertFalse(self.provider.seen)

    def test_registry_requires_literal_none_not_truthiness_or_coercion(self):
        from adapters.link_intake.errors import ProviderResolutionError
        class Evil:
            def __bool__(inner): raise AssertionError('no bool')
            def __repr__(inner): raise AssertionError('no repr')
        resolution=self.resolution(); token,stage=self.inject(resolution)
        for value in (True,False,0,'',[],{},Evil()):
            self.provider.action=lambda *args:value
            with self.assertRaises(ProviderResolutionError) as caught:
                self.registry.validate_original(resolution,resolution.candidates[0],stage)
            self.assertEqual(caught.exception.reason,'unavailable')
        self.provider.action=None
        self.assertIsNone(self.registry.validate_original(resolution,resolution.candidates[0],stage))

    def test_missing_validator_and_inherited_protocol_stub_fail_at_both_boundaries(self):
        from adapters.link_intake.providers import LinkProvider
        resolution=self.resolution()
        class Inherited(Provider,LinkProvider): pass
        class Dynamic(Provider):
            def __getattr__(inner,name):
                if name=='validate_original': return lambda *args:None
                raise AttributeError(name)
        for provider in (Provider(self.locators),Inherited(self.locators),Dynamic(self.locators)):
            self.service.providers=ProviderRegistry({'fixture':provider})
            fetched=self.fetch(resolution); self.denied(fetched)
            self.assertFalse(list(self.stage.iterdir()))
            token,stage=self.inject(resolution)
            with patch.object(self.client,'service',wraps=self.client.service) as calls:
                adopted=self.service.adopt(token)
            self.denied(adopted); calls.assert_not_called(); self.assertFalse(list(self.stage.iterdir()))

    def test_positive_html_validates_twice_then_actual_core_readback_and_no_replay(self):
        fetched=self.fetch(); self.assertEqual(fetched.status,'ok')
        with patch.object(self.client,'service',wraps=self.client.service) as calls:
            adopted=self.service.adopt(fetched.result); replay=self.service.adopt(fetched.result)
        self.assertEqual(adopted.status,'ok'); self.assertEqual(adopted,replay); calls.assert_called_once()
        self.assertEqual(len(self.provider.seen),2)
        self.assertEqual(self.provider.seen[0][2:],self.provider.seen[1][2:])
        self.assertEqual(self.service.read(adopted.result,lambda ref:(self.root/'blobs'/ref.blob_ref).read_bytes()),self.html)
        self.assertEqual(adopted.original.sha256,hashlib.sha256(self.html).hexdigest())
        self.assertFalse(list(self.stage.iterdir()))

    def test_sequence_representation_semantic_integrity_current_authority_at_both(self):
        events=[]; representation=self.fetcher.verify_representation; verify=self.fetcher.verify
        authority=self.authority.authorize
        def represent(*args): events.append('representation'); return representation(*args)
        def integrity(*args): events.append('integrity'); return verify(*args)
        def authorize(*args,**kwargs): events.append('authority'); return authority(*args,**kwargs)
        self.provider.action=lambda *args:events.append('semantic')
        resolution=self.resolution()
        with patch.object(self.fetcher,'verify_representation',side_effect=represent),patch.object(self.fetcher,'verify',side_effect=integrity),patch.object(self.authority,'authorize',side_effect=authorize):
            fetched=self.fetch(resolution)
            self.assertEqual(events,['authority','representation','semantic','integrity','authority'])
            events.clear()
            adopted=self.service.adopt(fetched.result)
        self.assertEqual(adopted.status,'ok')
        self.assertEqual(events[:5],['authority','representation','semantic','integrity','authority'])

    def test_finite_semantic_failures_sanitized_and_cleaned_at_fetch_and_adopt(self):
        from adapters.link_intake.errors import ProviderResolutionError
        resolution=self.resolution()
        for reason in ('private','deleted','rate_limited','unavailable','unsupported'):
            error=ProviderResolutionError(reason); error.args=('secret locator body',)
            self.provider.action=self.raises(error)
            expected='needs_authorization' if reason=='private' else 'unavailable'
            with self.subTest(phase='fetch',reason=reason),patch.object(self.client,'service',wraps=self.client.service) as calls:
                self.denied(self.fetch(resolution),expected,reason)
            calls.assert_not_called(); self.assertFalse(list(self.stage.iterdir()))
            token,stage=self.inject(resolution)
            with self.subTest(phase='adopt',reason=reason),patch.object(self.client,'service',wraps=self.client.service) as calls:
                self.denied(self.service.adopt(token),expected,reason)
            calls.assert_not_called(); self.assertNotIn(token,self.service._staged)
            self.assertFalse(list(self.stage.iterdir()))

    def test_unknown_malformed_subclass_and_http_errors_never_infer_private_deleted(self):
        from adapters.link_intake.errors import ProviderResolutionError
        from adapters.link_intake.fetch import FetchError
        malformed=ProviderResolutionError('private'); object.__setattr__(malformed,'_reason',{})
        class Malicious(ProviderResolutionError):
            @property
            def reason(inner): raise AssertionError('no custom property')
            def __str__(inner): raise AssertionError('no custom display')
        cases=[ValueError('secret private deleted'),RuntimeError('secret private'),
               FetchError('secret denial',http_status=403),malformed,Malicious('deleted')]
        resolution=self.resolution()
        for error in cases:
            self.provider.action=self.raises(error)
            self.denied(self.fetch(resolution))
            token,stage=self.inject(resolution)
            with patch.object(self.client,'service',wraps=self.client.service) as calls:
                self.denied(self.service.adopt(token))
            calls.assert_not_called(); self.assertFalse(list(self.stage.iterdir()))

    def test_semantic_owner_failure_never_tries_other_matching_provider(self):
        from adapters.link_intake.errors import ProviderResolutionError
        self.provider.action=self.raises(ProviderResolutionError('deleted'))
        other=unittest.mock.Mock()
        self.service.providers=ProviderRegistry({'fixture':self.provider,'fallback':other})
        resolution=self.resolution()
        self.denied(self.fetch(resolution),'unavailable','deleted')
        other.can_handle.assert_not_called(); other.resolve.assert_not_called(); other.validate_original.assert_not_called()

    def test_return_non_none_fails_and_cleans_at_fetch_and_pre_adopt(self):
        resolution=self.resolution(); self.provider.action=lambda *args:True
        self.denied(self.fetch(resolution)); self.assertFalse(list(self.stage.iterdir()))
        token,stage=self.inject(resolution)
        with patch.object(self.client,'service',wraps=self.client.service) as calls:
            self.denied(self.service.adopt(token))
        calls.assert_not_called(); self.assertFalse(list(self.stage.iterdir()))

    def test_file_mutation_or_deletion_detected_at_both_boundaries_no_core(self):
        resolution=self.resolution()
        for phase in ('fetch','adopt'):
            for mutation in ('change','delete'):
                def damage(r,c,stage):
                    path=self.stage/stage.name
                    if mutation=='change': path.write_bytes(self.html+b'changed')
                    else: path.unlink()
                    return None
                self.provider.action=damage
                token,stage=self.inject(resolution) if phase=='adopt' else (None,None)
                with self.subTest(phase=phase,mutation=mutation),patch.object(self.client,'service',wraps=self.client.service) as calls:
                    receipt=self.service.adopt(token) if phase=='adopt' else self.fetch(resolution)
                self.denied(receipt,'failed','staging_cleanup_failed'); calls.assert_not_called()
                if phase=='adopt':
                    self.assertEqual(self.service._staged[token]['state'],'rejected')
                    with patch.object(self.client,'service',side_effect=AssertionError('never retry')):
                        self.assertEqual(self.service.adopt(token).status,'failed')
                for path in self.stage.iterdir(): path.unlink()  # Owned fixture teardown only.

    def test_stage_descriptor_mutation_cannot_redirect_cleanup_to_other_owned_file(self):
        from dataclasses import fields
        from adapters.link_intake.fetch import VerifiedStage
        resolution=self.resolution(); candidate=resolution.candidates[0]
        self.transport.responses=[Response(PDF)]
        victim=self.fetcher.fetch(candidate,self.locators.resolve(candidate.locator,binding=self.binding))
        def redirect(r,c,stage):
            for field in fields(VerifiedStage): object.__setattr__(stage,field.name,getattr(victim,field.name))
            return None
        self.provider.action=redirect
        fetched=self.fetch(resolution)
        self.denied(fetched,'failed','fetch_failed')
        self.assertEqual([path.name for path in self.stage.iterdir()],[victim.name])
        self.assertEqual((self.stage/victim.name).read_bytes(),PDF)

    def test_resolution_candidate_mutation_conflicts_with_typed_reason(self):
        from adapters.link_intake.errors import ProviderResolutionError
        for field,value in (('source_id','changed'),('canonical_url','https://example.org/changed')):
            resolution=self.resolution(); token,stage=self.inject(resolution)
            def mutate(r,c,s): object.__setattr__(r,field,value); raise ProviderResolutionError('private')
            self.provider.action=mutate
            self.denied(self.service.adopt(token)); self.assertFalse(list(self.stage.iterdir()))
            self.provider.action=None
        resolution=self.resolution()
        def mutate_candidate(r,c,s): object.__setattr__(c,'original_name','changed.html'); raise ProviderResolutionError('deleted')
        self.provider.action=mutate_candidate
        self.denied(self.fetch(resolution)); self.assertFalse(list(self.stage.iterdir()))

    def test_file_mutation_plus_typed_private_is_unknown_conflict_not_permission_claim(self):
        from adapters.link_intake.errors import ProviderResolutionError
        def conflict(r,c,stage):
            (self.stage/stage.name).write_bytes(b'<html>different</html>')
            raise ProviderResolutionError('private')
        self.provider.action=conflict
        fetched=self.fetch(); self.denied(fetched,'failed','staging_cleanup_failed')

    def test_current_authority_revoked_or_unknown_after_parser_at_both_boundaries(self):
        resolution=self.resolution()
        for phase in ('fetch','adopt'):
            for value in (False,None):
                self.authority.allowed=True
                def revoke(*args): self.authority.allowed=value; return None
                self.provider.action=revoke
                token,stage=self.inject(resolution) if phase=='adopt' else (None,None)
                with self.subTest(phase=phase,value=value),patch.object(self.client,'service',wraps=self.client.service) as calls:
                    receipt=self.service.adopt(token) if phase=='adopt' else self.fetch(resolution)
                self.denied(receipt,'needs_authorization','current_authority_required'); calls.assert_not_called()
                if phase=='fetch': self.assertFalse(list(self.stage.iterdir()))
                else: self.assertTrue((self.stage/stage.name).exists()); self.fetcher.discard(stage); del self.service._staged[token]

    def test_adopt_wrong_candidate_membership_refuses_before_parser_and_core(self):
        resolution=self.resolution(); token,stage=self.inject(resolution)
        self.service._staged[token]['candidate']=replace(resolution.candidates[0],locator='locator:wrong')
        with patch.object(self.client,'service',wraps=self.client.service) as calls:
            self.denied(self.service.adopt(token))
        calls.assert_not_called(); self.assertFalse(self.provider.seen); self.assertFalse(list(self.stage.iterdir()))

    def test_unknown_core_effect_has_no_parser_resend_retry_or_gc(self):
        from assisthub_core.core_protocol import CoreUnavailable
        fetched=self.fetch()
        with patch.object(self.client,'service',side_effect=CoreUnavailable('secret effect')) as calls:
            first=self.service.adopt(fetched.result)
        self.assertEqual(first.status,'unknown'); self.assertIsNone(first.original); calls.assert_called_once()
        count=len(self.provider.seen)
        self.provider.action=self.raises(AssertionError('never validate again'))
        with patch.object(self.client,'service',side_effect=AssertionError('never resend')):
            repeated=self.service.adopt(fetched.result)
        self.assertEqual(repeated.status,'unknown'); self.assertEqual(len(self.provider.seen),count)
        self.service.clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc)
        self.assertEqual(self.service.gc(),0); self.assertEqual(len(list(self.stage.iterdir())),1)

    def test_non_html_without_validator_keeps_actual_core_policy(self):
        self.service.providers=ProviderRegistry({'fixture':Provider(self.locators)})
        self.transport.responses=[Response(PDF)]
        resolution=self.service.resolve('https://example.org/item',{}).result
        fetched=self.service.fetch(resolution,['original'])[0]
        self.assertEqual(fetched.status,'ok')
        adopted=self.service.adopt(fetched.result)
        self.assertEqual(adopted.status,'ok'); self.assertEqual(adopted.original.mime,'application/pdf')
        self.assertEqual((self.root/'blobs'/adopted.original.blob_ref).read_bytes(),PDF)

    def test_optional_non_html_survives_html_validator_refusal(self):
        from adapters.link_intake.errors import ProviderResolutionError
        resolution=self.resolution(); candidate=resolution.candidates[0]
        other=replace(candidate,candidate_id='binary',mime='application/pdf',kind='document')
        resolution=replace(resolution,candidates=(candidate,other)); self.service._resolved.add(resolution)
        self.provider.action=self.raises(ProviderResolutionError('unsupported'))
        self.transport.responses=[Response(self.html),Response(PDF)]
        failed,good=self.service.fetch(resolution,['original','binary'])
        self.assertEqual(failed.status,'unavailable'); self.assertEqual(good.status,'ok')
        adopted=self.service.adopt(good.result); self.assertEqual(adopted.status,'ok')
        self.assertEqual(len(self.provider.seen),1); self.assertFalse(list(self.stage.iterdir()))

    def test_matching_resolve_fallback_success_unchanged_then_validates_winning_owner(self):
        from adapters.link_intake.errors import ProviderResolutionError
        class Broken(Provider):
            def resolve(inner,url,ctx): raise ProviderResolutionError('private')
        broken=Broken(self.locators)
        self.service.providers=ProviderRegistry({'broken':broken,'fixture':self.provider})
        with patch.object(broken,'resolve',wraps=broken.resolve) as calls:
            fetched=self.fetch()
        self.assertEqual(fetched.status,'ok'); calls.assert_called_once(); self.assertEqual(len(self.provider.seen),1)

    def test_host_revalidates_registry_literal_none_at_both_boundaries(self):
        class Evil:
            def __bool__(inner): raise AssertionError('no coercion')
            def __repr__(inner): raise AssertionError('no display')
        resolution=self.resolution()
        for value in (True,False,0,{},Evil()):
            for phase in ('fetch','adopt'):
                token,stage=self.inject(resolution) if phase=='adopt' else (None,None)
                with patch.object(self.registry,'validate_original',return_value=value),patch.object(self.client,'service',wraps=self.client.service) as calls:
                    receipt=self.service.adopt(token) if phase=='adopt' else self.fetch(resolution)
                self.denied(receipt); calls.assert_not_called(); self.assertFalse(list(self.stage.iterdir()))
        fetched=self.fetch(resolution)
        self.assertEqual(fetched.status,'ok')
        self.assertEqual(self.service.adopt(fetched.result).status,'ok')

    def test_pre_adopt_corrupt_binary_candidate_or_unissued_source_cannot_skip_binding(self):
        resolution=self.resolution()
        for corrupt in ('binary-candidate','source-identity'):
            token,stage=self.inject(resolution)
            if corrupt=='binary-candidate':
                self.service._staged[token]['candidate']=replace(resolution.candidates[0],mime='application/pdf')
            else:
                self.service._staged[token]['resolution']=replace(resolution,source_id='unissued-identity')
            with patch.object(self.client,'service',wraps=self.client.service) as calls:
                self.denied(self.service.adopt(token))
            calls.assert_not_called(); self.assertFalse(list(self.stage.iterdir()))
        self.assertFalse(self.provider.seen)

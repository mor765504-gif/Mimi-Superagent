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

"""MM canonical read uses real owner records and real current Core tickets."""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from adapters.multimodal import intake, production
from adapters.link_intake.service import LinkIntakeService
from adapters.secretary_school.tests import test_material_authority as mm_tests


class CanonicalReadTests(unittest.TestCase):
    def setUp(self):
        self.fixture=mm_tests.BrokerMMTests(methodName='runTest')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.fixture.start()
        self.source=self.fixture.source()

    def context(self):
        f=self.fixture
        args=f.envelope(self.source.binding)
        guard=production.MaterialReadGuard(f.root/'b.sock',args['_material_turn'],
            tool='inspect_media',arguments={'material_ref':f.ref.to_dict()},owner='owner',chat='chat')
        self.addCleanup(lambda: self.release(guard))
        return dict(blob_root=f.blobs,resolve_blob=f.registry.resolve,material_registry=f.registry,
            owner_ref='owner',chat_id='chat',task_ref=guard.binding['task'],
            material_authority_required=True,material_read_guard=guard)

    @staticmethod
    def release(guard):
        try:guard.release()
        except (PermissionError,production.MaterialAuthorityUnavailable):pass

    def test_link_read_returns_the_only_bytes_consumed_by_existing_loader(self):
        ctx=self.context();observed=[];returned=[]
        original=LinkIntakeService.read
        class ReadBytes(bytes):pass
        def tagged(service,opaque,reader):
            value=ReadBytes(original(service,opaque,reader));returned.append(value);return value
        with patch.object(LinkIntakeService,'read',tagged):
            raw,metadata,gaps,parsed=intake._load_material(self.fixture.ref,host_ctx=ctx,
                _consume=lambda data,kind: observed.append(data) or kind)
        self.assertEqual(len(returned),1,'real MM loader bypassed LinkIntakeService.read')
        self.assertIs(raw,returned[0]);self.assertIs(observed[0],returned[0])
        self.assertEqual(parsed,'png');self.assertEqual(gaps,())
        self.assertEqual(metadata['sha256_before'],self.fixture.ref.sha256)

    def test_real_mm_owner_pointer_is_stable_exact_and_not_permission(self):
        from adapters.link_intake.host import MMExistingRecords,read_mm_original
        from adapters.link_intake.retention import HostBinding
        ctx=self.context();f=self.fixture
        binding=HostBinding('owner',self.source.binding['task'],self.source.binding['selector'])
        records=MMExistingRecords(f.registry);opaque=records.find(f.ref,binding)
        fresh=MMExistingRecords(production.MaterialRegistry(f.blobs,'owner'))
        self.assertEqual(fresh.resolve(opaque,binding),f.ref)
        self.assertEqual(fresh.find(f.ref,binding),opaque)
        for ref in (replace(f.ref,revision='other'),replace(f.ref,source_ref={'surface':'other'}),
                    replace(f.ref,blob_ref='other'),replace(f.ref,sha256='0'*64)):
            with self.subTest(ref=ref),self.assertRaises(PermissionError):
                read_mm_original(ref,lambda _: self.fail('denied reader ran'),host_ctx=ctx)
        for field,value in (('owner_ref','other'),('task_ref','other'),('chat_id','other')):
            with self.subTest(field=field),self.assertRaises(PermissionError):
                read_mm_original(f.ref,lambda _: self.fail('wrong actor/task reader ran'),host_ctx=dict(ctx,**{field:value}))
        self.source.revoke(dict(f.event,event_id='stop',text='/stop'))
        result=intake.inspect_media(f.ref,host_ctx=ctx)
        self.assertEqual(result.status,'needs_authorization');self.assertIsNone(result.data)

    def test_corrupt_missing_or_wrong_owner_catalogue_is_unavailable_not_absent(self):
        from adapters.link_intake.host import MMExistingRecords
        from adapters.link_intake.retention import HostBinding
        ctx=self.context();f=self.fixture;path=f.blobs/'materials.json';original=path.read_bytes()
        binding=HostBinding('owner',self.source.binding['task'],self.source.binding['selector'])
        records=MMExistingRecords(f.registry)
        rows=json.loads(original);rows[f.ref.blob_ref]['owner']='other'
        for content in (None,b'broken',b'[]',json.dumps(rows).encode()):
            with self.subTest(content=content):
                if content is None:path.unlink(missing_ok=True)
                else:path.write_bytes(content)
                with self.assertRaises(production.MaterialLookupUnavailable):records.resolve(records.opaque(f.ref.blob_ref),binding)
                result=intake.inspect_media(f.ref,host_ctx=ctx)
                self.assertEqual(result.status,'unavailable');self.assertIsNone(result.data)
        path.write_bytes(original)
        self.assertIsNone(records.find(replace(f.ref,blob_ref='known-missing'),binding))
        self.assertEqual(path.read_bytes(),original)
        with patch('adapters.multimodal.production.read_json',side_effect=OSError('private IO')):
            with self.assertRaises(production.MaterialLookupUnavailable):records.find(f.ref,binding)

    def test_mm_read_exception_is_host_only_and_other_actions_stay_denied(self):
        from adapters.link_intake.host import MMExistingRecords,_MMReadAuthority,_MMReadRetention,read_mm_original
        from adapters.link_intake.retention import Retention,HostBinding,AuthorizationError
        ctx=self.context();f=self.fixture;guard=ctx['material_read_guard']
        binding=HostBinding('owner',guard.binding['task'],guard.binding['selector'])
        records=MMExistingRecords(f.registry);opaque=records.find(f.ref,binding)
        authority=_MMReadAuthority(guard,binding)
        generic=Retention(f.blobs,authority,existing_records=records)
        with self.assertRaises(AuthorizationError):generic.get(opaque,binding,'read')
        limited=_MMReadRetention(f.blobs,authority,existing_records=records)
        for action in ('retain','adopt','resolve','fetch','derive','export'):
            with self.subTest(action=action):
                self.assertFalse(authority.authorize(binding.selector,owner='owner',task=binding.task,
                    resource=f.ref.to_dict(),action=action))
                with self.assertRaises(AuthorizationError):limited.get(opaque,binding,action)
        with self.assertRaises(ValueError):limited.retain(f.ref,binding)
        with self.assertRaises(PermissionError):read_mm_original(f.ref,lambda _: b'',host_ctx=dict(ctx,material_authority_required=False))

    def test_record_change_inside_read_suppresses_the_parser(self):
        ctx=self.context();f=self.fixture;path=f.blobs/'materials.json'
        original_open=intake._open_controlled
        from contextlib import contextmanager
        @contextmanager
        def changing(file,root):
            with original_open(file,root) as (stream,fd,name):
                class Changed:
                    def __getattr__(self,key):return getattr(stream,key)
                    def read(self,*args):
                        data=stream.read(*args);rows=json.loads(path.read_text())
                        rows[f.ref.blob_ref]['material']['revision']='changed'
                        path.write_text(json.dumps(rows));return data
                yield Changed(),fd,name
        with patch.object(intake,'_open_controlled',changing):
            result=intake.inspect_media(f.ref,host_ctx=ctx)
        self.assertEqual(result.status,'needs_authorization');self.assertIsNone(result.data)

    def test_actual_stdio_precheck_preserves_unknown_owner_lookup(self):
        f=self.fixture;path=f.blobs/'materials.json'
        path.write_text('corrupt')
        result=f.stdio(f.envelope(self.source.binding))
        self.assertEqual(result['status'],'unavailable',result)
        self.assertEqual(result['capability_outcome'],'unavailable',result)
        self.assertIsNone(result['data'])


if __name__=='__main__':unittest.main()

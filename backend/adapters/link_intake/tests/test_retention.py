from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from adapters.capability_contracts import MaterialRef
from adapters.link_intake.retention import Retention, HostBinding, AuthorizationError
from adapters.link_intake.contracts import SHARE_TTL_SECONDS, LINK_TTL_SECONDS
from adapters.link_intake.tests.test_service import Authority, NoDomainRecords

class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp/assisthub-qle-20261007/L'); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'refs'; self.authority=Authority()
        self.retention=Retention(self.root,self.authority,existing_records=NoDomainRecords())
        self.binding=HostBinding('synthetic-owner','synthetic-task','current-source')
        self.ref=MaterialRef({'source':'fixture','source_id':'a','access':'private'},None,
                             hashlib.sha256(b'original').hexdigest(),'text/plain','a.txt',
                             'opaque-blob','2026-10-07T00:00:00+00:00',(),'original')
    def test_minimal_fallback_exact_ref_idempotency_and_restart(self):
        opaque=self.retention.retain(self.ref,self.binding)
        self.assertEqual(self.retention.retain(self.ref,self.binding),opaque)
        data=json.loads(next(self.root.iterdir()).read_text())
        self.assertEqual(set(data),{'opaqueRef','exactMaterialRef','hostBinding','authoritySourceSelector'})
        self.assertEqual(data['exactMaterialRef'],self.ref.to_dict())
        self.assertNotIn('grant',data)
        restarted=Retention(self.root,self.authority)
        self.assertEqual(restarted.get(opaque,self.binding,'read'),self.ref)
        self.assertEqual((SHARE_TTL_SECONDS,LINK_TTL_SECONDS),(86400,3600))
    def test_no_ttl_for_adopted_original_and_no_grant_as_permission(self):
        opaque=self.retention.retain(self.ref,self.binding)
        self.authority.allowed=False
        with self.assertRaises(AuthorizationError): self.retention.get(opaque,self.binding,'export')
        self.authority.allowed=None
        with self.assertRaises(AuthorizationError): self.retention.get(opaque,self.binding,'read')
        self.assertEqual(len(list(self.root.iterdir())),1)
    def test_other_host_task_or_selector_fails_closed(self):
        opaque=self.retention.retain(self.ref,self.binding)
        for binding in (replace(self.binding,owner='other'),replace(self.binding,task='other'),
                        replace(self.binding,selector='other')):
            with self.subTest(binding=binding),self.assertRaises(AuthorizationError):
                self.retention.get(opaque,binding,'read')
    def test_existing_domain_record_wins_no_duplicate_l_catalogue(self):
        calls=[]
        ref=self.ref
        class Existing:
            def find(self,m,b): calls.append((m,b)); return 'domain:artifact'
            def resolve(self,o,b): return ref if o=='domain:artifact' else None
        retention=Retention(self.root,self.authority,existing_records=Existing())
        opaque=retention.retain(ref,self.binding)
        self.assertEqual(opaque,'domain:artifact'); self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(retention.get(opaque,self.binding,'derive'),ref)
    def test_unknown_fields_corruption_symlinks_and_unknown_ref_fail_closed(self):
        opaque=self.retention.retain(self.ref,self.binding); path=next(self.root.iterdir())
        data=json.loads(path.read_text()); data['grant']=True; path.write_text(json.dumps(data))
        with self.assertRaises(AuthorizationError): self.retention.get(opaque,self.binding,'read')
        path.unlink(); path.symlink_to('/dev/null')
        with self.assertRaises(AuthorizationError): self.retention.get(opaque,self.binding,'read')
        for key in ('../escape','ref:missing','https://private.example.org'):
            with self.assertRaises(AuthorizationError): self.retention.get(key,self.binding,'read')
    def test_original_identity_and_access_must_be_explicit(self):
        for ref in (replace(self.ref,source_ref={'source':'fixture'}),replace(self.ref,kind='web_snapshot')):
            with self.assertRaises(ValueError): self.retention.retain(ref,self.binding)
    def test_missing_domain_lookup_cannot_prove_universal_ref_is_unowned(self):
        retention=Retention(self.root,self.authority)
        with self.assertRaisesRegex(ValueError,'domain_ownership_lookup_required'):
            retention.retain(self.ref,self.binding)
        self.assertFalse(list(self.root.iterdir()))

    def test_known_absence_and_unavailable_remain_distinct_without_fallback(self):
        from adapters.link_intake.retention import DomainReferenceNotFound,DomainReferenceUnavailable
        with self.assertRaises(DomainReferenceNotFound):self.retention.get('domain:missing',self.binding,'read')
        class Unavailable:
            def resolve(self,opaque,binding):raise OSError('private lookup failure')
        retention=Retention(self.root,self.authority,existing_records=Unavailable())
        with self.assertRaises(DomainReferenceUnavailable):retention.get('domain:missing',self.binding,'read')
        self.assertEqual(list(self.root.iterdir()),[])

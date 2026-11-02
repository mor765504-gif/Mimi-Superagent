"""Cross-boundary fixtures; no external request or subprocess decoder."""
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.fetch import SecureFetcher,FetchError
from adapters.link_intake.contracts import Candidate
from adapters.link_intake.media_backend import MediaBackend,MediaProvider,MediaStageFetcher
from adapters.link_intake.media_validate import validate_media
from adapters.link_intake.completeness import validate_completeness

PNG=Path(__file__).parents[1]/'link_intake/tests/fixtures/instagram/original.png'

class FixtureBackend(MediaBackend):
    expected=2
    def run(self,url,source,task,*,deadline=None):
        rows=[]
        for index in range(2):
            name=f'image-{index+1:03d}.png';path=task/name;path.write_bytes(PNG.read_bytes())
            artifact=validate_media(path,kind='image',deadline=deadline)
            rows.append(dict(artifact,axis='media',role='original',filename=name))
        data={'schema':'ytdlp-original-metadata-v1','canonical_url':url,'id':'123','title':'Fixture'}
        raw=json.dumps(data).encode();(task/'metadata.json').write_bytes(raw)
        rows.append(dict(axis='evidence',role='original',kind='text',filename='metadata.json',
            bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),mime='application/json',decode_status='ok'))
        return dict(phases=[],representation='images',captured_manifest=dict(source_snapshot_sha256=None,
            expected={'text':None,'media':self.expected,'attachments':None},artifacts=rows))

class MediaIntegrationTests(_IntakeHarness):
    def test_wrapper_keeps_capture_and_original_root_identity(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)/'stage';root.mkdir(mode=0o700)
            base=SecureFetcher(root)
            c=Candidate('image','image','image/png','image.png','locator:local',
                (datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat())
            f=MediaStageFetcher(base);stage=f.register(c,PNG)
            base.bind_capture(c,'https://example.org/image',stage)
            wrapped=MediaStageFetcher(base)
            self.assertEqual(wrapped.fetch(c,'https://example.org/image',allowed_hosts={'example.org'}),stage)
            self.assertFalse(base._captures)
            root.rename(Path(raw)/'old');root.mkdir(mode=0o700)
            replaced=MediaStageFetcher(base)
            with self.assertRaisesRegex(FetchError,'staging_changed'):replaced.register(c,PNG)
            self.assertEqual(list(root.iterdir()),[])

    def test_media_local_constraints_and_nullable_wire_hash(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700);f=MediaStageFetcher(SecureFetcher(root))
            c=Candidate('image','image','image/png','image.png','locator:local',
                (datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat())
            stage=f.register(c,PNG)
            with self.assertRaisesRegex(FetchError,'redirect_host_refused'):
                f.fetch(c,'https://example.org/a',allowed_hosts={'claude.ai'})
            self.assertEqual(f.fetch(c,'https://example.org/a',allowed_hosts={'example.org'}),stage)
        value=dict(requested_scope='media',required=['media'],source_snapshot_sha256=None,missing_reasons=[],
            **{a:dict(status='unknown',expected=None,observed=None) for a in ('text','media','attachments')})
        self.assertIsNone(validate_completeness(value,None)['source_snapshot_sha256'])
        with self.assertRaises(ValueError):validate_completeness(value,'a'*64)

    def test_media_manifest_does_not_adopt_generated_metadata_as_original(self):
        out,payloads,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/123/',
            media_backend_factory=FixtureBackend)
        self.assertEqual(out['status'],'partial')  # Native caption remains unproved.
        self.assertEqual(out['completeness']['text']['status'],'unknown')
        self.assertEqual(out['completeness']['media'],dict(status='complete',expected=2,observed=2))
        self.assertIsNone(out['completeness']['source_snapshot_sha256'])
        metadata=[f for f in out['files'] if f.get('representation')=='derived_metadata']
        self.assertEqual(len(metadata),1)
        self.assertTrue(metadata[0]['derived']);self.assertNotIn('material_ref',metadata[0])
        adopted=[p for p in out['phases'] if p.get('phase')=='adopt']
        self.assertEqual(len(adopted),2)
        self.assertNotIn('metadata.json',[p['result']['original_name'] for p in out['phases']
            if p.get('phase')=='adopt' and isinstance(p.get('result'),dict) and 'original_name' in p['result']])
        self.assertTrue(out['completeness']['manifest_sha256'])

    def test_media_expected_gap_and_unknown_are_not_hidden_by_metadata(self):
        for expected in (3,None):
            class Missing(FixtureBackend):pass
            Missing.expected=expected
            out,_,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/123/',media_backend_factory=Missing)
            self.assertEqual(out['status'],'partial')
            self.assertEqual(out['completeness']['media']['status'],'unknown' if expected is None else 'partial')
            self.assertEqual(out['completeness']['media']['expected'],expected)
            self.assertEqual(out['completeness']['media']['observed'],2)

    def test_wrapper_binary_validation_failure_prevents_core_adoption(self):
        with patch.object(MediaProvider,'validate_original',side_effect=ValueError('invalid bytes')):
            out,_,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/123/',media_backend_factory=FixtureBackend)
        self.assertNotEqual(out['status'],'ok')
        self.assertFalse(any(p.get('phase')=='adopt' for p in out['phases']))
        self.assertEqual(out['completeness']['media']['observed'],0)

class BinaryBoundaryTests(unittest.TestCase):
    # Reuse the established owned local Core fixture, not its test methods.
    from adapters.link_intake.tests.test_service import SemanticServiceTests
    setUp=SemanticServiceTests.setUp
    def configure(self):
        from dataclasses import replace
        from adapters.link_intake.service import LinkIntakeService
        base=self.provider.resolve('https://example.org/item',{})
        candidate=replace(base.candidates[0],kind='image',mime='image/png',original_name='image.png')
        resolution=replace(base,kind='image',candidates=(candidate,))
        self.provider.resolve=lambda *a:resolution
        self.service=LinkIntakeService(self.registry,self.fetcher,self.client,self.retention,self.binding,
            self.locators,clock=self.clock,binary_validation_sources={'fixture'})
        self.transport.responses=[__import__('adapters.link_intake.tests.test_fetch',fromlist=['Response']).Response(PNG.read_bytes())]
        return self.service.resolve('https://example.org/item').result
    def test_binary_validation_at_fetch_and_preadopt_and_tamper_never_calls_core(self):
        for phase,damage in (('fetch',False),('adopt',False),('adopt',True)):
            r=self.configure();self.provider.action=None
            if phase=='adopt':
                self.provider.action=lambda *args:None
                token=self.service.fetch(r,[r.candidates[0].candidate_id])[0].result
            def fail(r,c,stage):
                if damage:(self.stage/stage.name).write_bytes(b'changed')
                else:raise ValueError('validator failed')
            self.provider.action=fail
            with patch.object(self.client,'service',wraps=self.client.service) as calls:
                out=self.service.adopt(token) if phase=='adopt' else self.service.fetch(r,[r.candidates[0].candidate_id])[0]
            self.assertNotEqual(out.status,'ok');calls.assert_not_called()
            for p in self.stage.iterdir():p.unlink() # Test-owned damaged bytes only.
    def test_unknown_binary_source_is_rejected_and_validator_does_not_fallback(self):
        from adapters.link_intake.service import LinkIntakeService
        with self.assertRaisesRegex(ValueError,'binary_validation_sources_invalid'):
            LinkIntakeService(self.registry,self.fetcher,self.client,self.retention,self.binding,self.locators,
                binary_validation_sources={'other'})
        from unittest.mock import Mock
        r=self.configure();other=Mock();self.registry.providers=dict(self.registry.providers,other=other)
        self.provider.action=lambda *args:None
        fetched=self.service.fetch(r,[r.candidates[0].candidate_id])[0]
        self.assertEqual(fetched.status,'ok');self.assertEqual(self.service.adopt(fetched.result).status,'ok')
        other.validate_original.assert_not_called();other.resolve.assert_not_called()

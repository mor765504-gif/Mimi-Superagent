"""Archive check only; does not claim current Core/App authority coverage."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from adapters.capability_contracts import ProviderJob
from assisthub_core.asr_completion import ASRCompletion, _observe_webm_original
from assisthub_core.enterprise_meetings.asr_bridge import digest


@unittest.skipUnless(os.path.exists('/tmp/mimi-asr-en.webm'), 'generated WebM fixture unavailable')
class ArchiveTests(unittest.TestCase):
    def test_core_rechecks_original_and_result_and_provider(self):
        raw = Path('/tmp/mimi-asr-en.webm').read_bytes(); sha = hashlib.sha256(raw).hexdigest()
        original = {'sha256':sha, 'mime':'audio/webm', 'kind':'original'}
        class Ref:
            kind='original'; mime='audio/webm'; sha256=sha
            def to_dict(self): return original
        ref = Ref(); op = SimpleNamespace(store_id='s')
        observation = _observe_webm_original(raw, ref)
        result = {'transcripts':[{'text':'hello','sentences':[{'text':'hello','begin_time':0,'end_time':100}]}]}
        coverage = dict(version='local-webm-opus-coverage/1',store_id='s',attempt='a',task_ref='t',original=original,
            provider_binding_sha256='binding',input=observation,parts=[dict(start_frame=0,end_frame=observation['total_frames'],input_sha256=sha)],completion_sha256=digest(result))
        proc = {'arguments_sha256':'origin','principal':{'task':'t'}}
        meta = dict(phase='archived',material_ref=original,source_material_ref=None,gaps=[],
            processing_binding=proc, result=result,input_coverage=coverage,binding_fingerprint='binding',track_ids=[0])
        name='result-'+hashlib.sha256(b'a').hexdigest()+'.json'
        job = ProviderJob('t','a',None,'local-whisper','model','succeeded',('blob:'+name,),())
        with tempfile.TemporaryDirectory() as d:
            Path(d,name).write_text(json.dumps(result))
            service=ASRCompletion.__new__(ASRCompletion)
            service.jobs=SimpleNamespace(load=lambda _: (job,meta),guard=SimpleNamespace(root=d))
            registry=SimpleNamespace(content=lambda _: raw)
            self.assertEqual(service._archive(registry,ref,op,'a','t',proc,False,'origin')[1],coverage)
            registry.content=lambda _:raw+b'x'
            with self.assertRaises(PermissionError): service._archive(registry,ref,op,'a','t',proc,False,'origin')
            registry.content=lambda _:raw
            Path(d,name).write_text('{}')
            with self.assertRaises(PermissionError): service._archive(registry,ref,op,'a','t',proc,False,'origin')

if __name__ == '__main__': unittest.main()

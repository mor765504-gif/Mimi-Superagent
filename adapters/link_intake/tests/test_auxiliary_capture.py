"""Actual guarded original-byte capture with source plan; no external request."""
import hashlib,json,tempfile,time,unittest
from pathlib import Path
from adapters.link_intake.auxiliary_capture import capture_auxiliary
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
class AuxiliaryCaptureTests(unittest.TestCase):
 def test_native_json_is_original_and_private_locator_is_not_artifact_metadata(self):
  raw=json.dumps({'events':[{'tStartMs':0,'dDurationMs':1000,'segs':[{'utf8':'VISIBLE_TAIL'}]}]}).encode()
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700);t=Transport();t.responses=[Response(raw,headers={'content-type':'application/json'})]
   f=SecureFetcher(root,resolver=lambda *a:('93.184.216.34',),transport=t,deadline=time.monotonic()+20)
   info={'id':'dQw4w9WgXc','extractor_key':'Youtube','subtitles':{'en':[{'ext':'json3','url':'https://public.example.org/caption?signature=private'}]}}
   plan,artifacts=capture_auxiliary(info,'https://www.youtube.com/watch?v=dQw4w9WgXc','youtube',f,root)
   self.assertEqual(len(artifacts),1);a=artifacts[0]
   self.assertEqual((root/a['filename']).read_bytes(),raw);self.assertEqual(a['sha256'],hashlib.sha256(raw).hexdigest())
   self.assertEqual(a['cue_count'],1);self.assertNotIn('signature',json.dumps(a));self.assertEqual(plan['expected_subtitles'],1)
   self.assertFalse(list(root.glob('stage-*')))

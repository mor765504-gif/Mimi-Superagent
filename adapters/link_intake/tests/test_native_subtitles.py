"""Native original JSON validation and explicitly derived text conversion."""
import importlib,json,unittest,hashlib

def helper():return importlib.import_module('adapters.link_intake.youtube_auxiliary')
class NativeSubtitleTests(unittest.TestCase):
 def test_bili_json_timings_and_unicode_derive_with_source_hash(self):
  mod=helper();self.assertTrue(callable(getattr(mod,'validate_subtitle',None)))
  raw=json.dumps({'body':[{'from':0.25,'to':1.75,'content':'原文 中文🙂\n换行'}]},ensure_ascii=False).encode()
  result=mod.validate_subtitle(raw,'bilibili');self.assertEqual(result['cue_count'],1)
  derived=mod.derive_subtitle(raw,'bilibili',output='srt')
  self.assertTrue(derived['derived']);self.assertEqual(derived['source_sha256'],hashlib.sha256(raw).hexdigest())
  self.assertIn('00:00:00,250 --> 00:00:01,750',derived['text']);self.assertIn('原文 中文🙂\n换行',derived['text'])
 def test_youtube_json3_segments_are_native_text_not_transcription(self):
  mod=helper();self.assertTrue(callable(getattr(mod,'validate_subtitle',None)))
  raw=json.dumps({'wireMagic':'pb3','events':[{'tStartMs':1000,'dDurationMs':2000,'segs':[{'utf8':'Hello '},{'utf8':'中文'}]}]},ensure_ascii=False).encode()
  result=mod.validate_subtitle(raw,'youtube');self.assertEqual(result['cues'][0]['text'],'Hello 中文')
  derived=mod.derive_subtitle(raw,'youtube',output='vtt')
  self.assertTrue(derived['text'].startswith('WEBVTT\n'));self.assertEqual(derived['mime'],'text/vtt')
 def test_unknown_json_error_payload_and_invalid_time_never_become_valid_subtitle(self):
  mod=helper();self.assertTrue(callable(getattr(mod,'validate_subtitle',None)))
  for value,source in [({'error':'login'},'youtube'),({'body':[{'from':2,'to':1,'content':'bad'}]},'bilibili'),
                       ({'body':[{'from':True,'to':2,'content':'bad'}]},'bilibili')]:
   with self.assertRaises(ValueError):mod.validate_subtitle(json.dumps(value).encode(),source)
 def test_unknown_caption_nodes_keep_original_but_derived_is_partial(self):
  mod=helper();self.assertTrue(callable(getattr(mod,'validate_subtitle',None)))
  raw=json.dumps({'events':[{'tStartMs':0,'segs':[{'utf8':'text'}]},{'novelEvent':{'text':'retain source'}}]}).encode()
  result=mod.validate_subtitle(raw,'youtube')
  self.assertEqual(result['status'],'partial');self.assertEqual(len(result['unknown_nodes']),1)
  self.assertIn('subtitle_timing_unknown',result['missing_reasons'])
  self.assertEqual(mod.derive_subtitle(raw,'youtube')['status'],'partial')

if __name__=='__main__':unittest.main()

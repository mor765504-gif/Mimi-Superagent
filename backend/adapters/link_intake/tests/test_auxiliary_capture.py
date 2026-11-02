"""Actual guarded original-byte capture with source plan; no external request."""
import hashlib,json,tempfile,time,unittest
from unittest.mock import patch
from pathlib import Path
from adapters.link_intake.auxiliary_capture import capture_auxiliary,record_bilibili_selection
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
class AuxiliaryCaptureTests(unittest.TestCase):
 def test_native_json_is_original_and_private_locator_is_not_artifact_metadata(self):
  raw=json.dumps({'events':[{'tStartMs':0,'dDurationMs':1000,'segs':[{'utf8':'VISIBLE_TAIL'}]}]}).encode()
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700);t=Transport();t.responses=[Response(raw,headers={'content-type':'application/json'})]
   f=SecureFetcher(root,resolver=lambda *a:('93.184.216.34',),transport=t,deadline=time.monotonic()+20)
   info={'id':'jNQXAC9IVRw','extractor_key':'Youtube','subtitles':{'en':[{'ext':'json3','url':'https://public.example.org/caption?signature=private'}]}}
   plan,artifacts=capture_auxiliary(info,'https://www.youtube.com/watch?v=jNQXAC9IVRw','youtube',f,root)
   self.assertEqual(len(artifacts),1);a=artifacts[0]
   self.assertEqual((root/a['filename']).read_bytes(),raw);self.assertEqual(a['sha256'],hashlib.sha256(raw).hexdigest())
   self.assertEqual(a['cue_count'],1);self.assertNotIn('signature',json.dumps(a));self.assertIsNone(plan['expected_subtitles'])
   self.assertIn('subtitle_catalog_unconfirmed',plan['missing_reasons'])
   self.assertFalse(list(root.glob('stage-*')))

 def test_auxiliary_total_budget_preserves_media_and_does_not_start_extra_fetch(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700);t=Transport()
   f=SecureFetcher(root,resolver=lambda *a:('93.184.216.34',),transport=t,deadline=time.monotonic()+20)
   info={'id':'jNQXAC9IVRw','subtitles':{'en':[{'ext':'json3','url':'https://public.example.org/caption'}]}}
   plan,artifacts=capture_auxiliary(info,'https://www.youtube.com/watch?v=jNQXAC9IVRw','youtube',f,root,remaining_bytes=0)
   self.assertEqual(artifacts,[]);self.assertEqual(t.calls,[])
   self.assertIn('auxiliary_bytes_limit',plan['missing_reasons'])

 def test_selected_bilibili_call_gets_catalog_then_native_json_once(self):
  catalog=json.dumps({'code':0,'data':{'cid':123,'subtitle':{'subtitles':[{'lan':'zh-CN','ai_type':0,'subtitle_url':'//aisubtitle.hdslb.com/original.json'}]}}}).encode()
  subtitle=json.dumps({'body':[{'from':0,'to':1,'content':'NATIVE_END🙂'}]},ensure_ascii=False).encode()
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700);t=Transport()
   t.responses=[Response(catalog,headers={'content-type':'application/json'}),Response(subtitle,headers={'content-type':'application/json'})]
   f=SecureFetcher(root,resolver=lambda *a:('93.184.216.34',),transport=t,deadline=time.monotonic()+20)
   record_bilibili_selection(f,'BV1bK411W797',123)
   info={'id':'BV1bK411W797_p2','extractor_key':'BiliBili'}
   plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/BV1bK411W797?p=2','bilibili',f,root)
   self.assertEqual([call[0] for call in t.calls],['https://api.bilibili.com/x/player/wbi/v2?bvid=BV1bK411W797&cid=123','https://aisubtitle.hdslb.com/original.json'])
   self.assertEqual(plan['scope']['cid'],123);self.assertEqual(plan['scope']['selected_part'],2)
   self.assertEqual(plan['expected_subtitles'],1);self.assertEqual(plan['missing_reasons'],[])
   self.assertEqual([a['content_kind'] for a in artifacts],['subtitle_catalog','native_subtitle'])
   self.assertEqual((root/artifacts[1]['filename']).read_bytes(),subtitle)
   self.assertEqual(artifacts[1]['source_id'],'BV1bK411W797_p2')

 def test_unbound_page_wrong_bvid_or_conflicting_selected_cid_never_requests_catalog(self):
  for info,call in [({'id':'BV1bK411W797'},('BV1bK411W797',123)),
     ({'id':'BV1bK411W797_p2'},('BV1fYpn6SEk9',123)),
     ({'id':'BV1bK411W797_p2','cid':999},('BV1bK411W797',123))]:
   with self.subTest(info=info),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);root.chmod(0o700);t=Transport()
    f=SecureFetcher(root,resolver=lambda *a:('93.184.216.34',),transport=t,deadline=time.monotonic()+20)
    record_bilibili_selection(f,*call)
    plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/BV1bK411W797?p=2','bilibili',f,root)
    self.assertEqual(t.calls,[]);self.assertEqual(artifacts,[]);self.assertIsNone(plan['expected_subtitles'])

 def test_catalog_wrong_cid_rejects_and_timeout_does_not_fetch_subtitles(self):
  for wrong in (True,False):
   with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);root.chmod(0o700);t=Transport()
    t.responses=[Response(json.dumps({'code':0,'data':{'cid':999,'subtitle':{'subtitles':[]}}}).encode(),headers={'content-type':'application/json'})]
    f=SecureFetcher(root,resolver=lambda *a:('93.184.216.34',),transport=t,deadline=time.monotonic()+(20 if wrong else -1))
    record_bilibili_selection(f,'BV1bK411W797',123)
    if wrong:
     with self.assertRaisesRegex(ValueError,'subtitle_cid_mismatch'):
      capture_auxiliary({'id':'BV1bK411W797_p2'},'https://www.bilibili.com/video/BV1bK411W797?p=2','bilibili',f,root)
     self.assertEqual(len(t.calls),1)
    else:
     with self.assertRaisesRegex(ValueError,'request_deadline'):
      capture_auxiliary({'id':'BV1bK411W797_p2'},'https://www.bilibili.com/video/BV1bK411W797?p=2','bilibili',f,root)
     self.assertEqual(t.calls,[])
    self.assertFalse(list(root.glob('stage-*')))

class WorkerCaptureBoundaryTests(unittest.TestCase):
 def test_real_bilibili_extractor_records_selected_call_without_eager_http_conversion(self):
  from adapters.link_intake.media_backend import secure_ydl_class,ydl_options
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f=SecureFetcher(root,deadline=time.monotonic()+20)
   with secure_ydl_class(f)(ydl_options(root,'bilibili',1024,'/unused/ffmpeg')) as ydl:
    extractor=ydl.get_info_extractor('BiliBili')
    with patch.object(extractor,'_get_subtitles',side_effect=AssertionError('eager SRT conversion must not run')):
     self.assertEqual(extractor.extract_subtitles('BV1bK411W797',123),{})
    self.assertEqual(f.aux_selected_calls,[dict(bvid='BV1bK411W797',cid=123)])

 def test_validated_media_checkpoint_precedes_auxiliary_failure(self):
  from adapters.link_intake import media_backend
  class YDL:
   def __init__(self,opts):self.opts=opts
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def extract_info(self,*args,**kwargs):return dict(id='jNQXAC9IVRw',extractor_key='Youtube')
   def process_info(self,info):Path(self.opts['paths']['home'],'media.mp4').write_bytes(b'worker-control-fixture')
  with tempfile.TemporaryDirectory() as tmp:
   task=Path(tmp);task.chmod(0o700);tool=task/'tool';tool.write_bytes(b'not executed')
   artifact=dict(kind='video',mime='video/mp4',bytes=21,sha256=hashlib.sha256(b'worker-control-fixture').hexdigest(),
    audio_expected=None,audio_observed=True,duration=1,streams=[],decode_status='ok')
   def fail_after_media(*args,**kwargs):
    checkpoint=json.loads((task/'receipt.json').read_bytes())
    self.assertEqual(checkpoint['captured_manifest']['artifacts'][0]['sha256'],artifact['sha256'])
    raise ValueError('request_deadline')
   with patch.object(media_backend,'secure_ydl_class',return_value=YDL),patch('adapters.link_intake.media_validate.validate_media',return_value=artifact),patch('adapters.link_intake.auxiliary_capture.capture_auxiliary',side_effect=fail_after_media):
    result=media_backend._video_worker('https://www.youtube.com/watch?v=jNQXAC9IVRw','youtube',task,1024,time.monotonic()+20,str(tool),str(tool))
   self.assertEqual(result['status'],'failed');self.assertEqual(result['reason'],'timeout')
   checkpoint=json.loads((task/'receipt.json').read_bytes())
   self.assertEqual(checkpoint['status'],'partial')
   self.assertEqual(checkpoint['captured_manifest']['artifacts'][0]['sha256'],artifact['sha256'])
   self.assertTrue((task/'media.mp4').is_file())


class AuxiliaryRepairNegativeTests(unittest.TestCase):
 def test_ambiguous_or_wrong_selection_cannot_reuse_same_cid_catalog(self):
  catalog=json.dumps({'code':0,'data':{'cid':123,'subtitle':{'subtitles':[]}}}).encode()
  selections=[ [('BV1bK411W797',123),('BV1bK411W797',222)],
   [('BV1fYpn6SEk9',123)], [('BV1bK411W797',222)] ]
  for calls in selections:
   with self.subTest(calls=calls),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);root.chmod(0o700);t=Transport()
    f=SecureFetcher(root,transport=t,deadline=time.monotonic()+20)
    for bvid,cid in calls:record_bilibili_selection(f,bvid,cid)
    plan,artifacts=capture_auxiliary({'id':'BV1bK411W797_p1','cid':123},
     'https://www.bilibili.com/video/BV1bK411W797?p=1','bilibili',f,root,
     catalogs=[dict(bvid='BV1bK411W797',cid=123,raw=catalog)])
    self.assertEqual(t.calls,[]);self.assertEqual(artifacts,[]);self.assertIsNone(plan['expected_subtitles'])

 def test_no_native_selection_and_wrong_native_part_never_use_requested_p_to_guess_cid(self):
  for native_part in (None,1):
   with self.subTest(native_part=native_part),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);root.chmod(0o700);t=Transport();f=SecureFetcher(root,transport=t,deadline=time.monotonic()+20)
    if native_part is not None:record_bilibili_selection(f,'BV1bK411W797',123,selected_part=native_part)
    plan,artifacts=capture_auxiliary({'id':'BV1bK411W797'},
     'https://www.bilibili.com/video/BV1bK411W797?p=2','bilibili',f,root)
    self.assertEqual(t.calls,[]);self.assertEqual(artifacts,[]);self.assertIsNone(plan['scope']['cid'])

 def test_stage_integrity_and_network_authority_errors_propagate(self):
  for reason in ('staged_file_changed','staging_changed','unsafe_address','post_binding_mismatch','request_deadline'):
   with self.subTest(reason=reason),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);root.chmod(0o700);f=SecureFetcher(root,deadline=time.monotonic()+20)
    info={'id':'jNQXAC9IVRw','subtitles':{'en':[{'ext':'json3','url':'https://public.example.org/caption'}]}}
    with patch.object(f,'fetch',side_effect=ValueError(reason)),self.assertRaisesRegex(ValueError,reason):
     capture_auxiliary(info,'https://www.youtube.com/watch?v=jNQXAC9IVRw','youtube',f,root)

 def test_catalog_depth_node_and_decode_failures_remain_text_gaps(self):
  bodies=[b'['*65+b'0'+b']'*65,b'['+b'0,'*20000+b'0]',b'{"code":0,"code":0}',b'not-json',b'\xff']
  for raw in bodies:
   with self.subTest(body_size=len(raw)),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);root.chmod(0o700);t=Transport();f=SecureFetcher(root,transport=t,deadline=time.monotonic()+20)
    record_bilibili_selection(f,'BV1bK411W797',123)
    plan,artifacts=capture_auxiliary({'id':'BV1bK411W797_p1','cid':123},
     'https://www.bilibili.com/video/BV1bK411W797?p=1','bilibili',f,root,
     catalogs=[dict(bvid='BV1bK411W797',cid=123,raw=raw)])
    self.assertEqual(t.calls,[]);self.assertEqual(artifacts,[]);self.assertIsNone(plan['expected_subtitles'])
    self.assertTrue(set(plan['missing_reasons']) & {'subtitle_catalog_limit','subtitle_catalog_invalid'})

 def test_catalog_quoted_brackets_do_not_consume_depth_and_deadline_still_propagates(self):
  raw=json.dumps({'code':0,'data':{'cid':123,'subtitle':{'subtitles':[]}},'ignored':'['*100+'\\"'+']'*100}).encode()
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700);f=SecureFetcher(root,deadline=time.monotonic()+20)
   record_bilibili_selection(f,'BV1bK411W797',123)
   args=({'id':'BV1bK411W797_p1','cid':123},'https://www.bilibili.com/video/BV1bK411W797?p=1','bilibili',f,root)
   catalogs=[dict(bvid='BV1bK411W797',cid=123,raw=raw)]
   plan,artifacts=capture_auxiliary(*args,catalogs=catalogs)
   self.assertEqual(plan['expected_subtitles'],0);self.assertEqual(len(artifacts),1)
   with patch.object(f,'_check_deadline',side_effect=ValueError('request_deadline')),self.assertRaisesRegex(ValueError,'request_deadline'):
    capture_auxiliary(*args,catalogs=catalogs)

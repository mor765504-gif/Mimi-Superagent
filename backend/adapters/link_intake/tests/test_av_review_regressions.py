"""Astra e302e8ca P2 repros; local stages and synthetic nodes only."""
import copy,html,json,re,unittest,hashlib,tempfile,time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from dataclasses import replace
from adapters.link_intake import bilibili_auxiliary,bilibili_opus,youtube_auxiliary
from adapters.link_intake.contracts import Candidate
from adapters.link_intake.tests.test_bilibili_opus import payload
from adapters.link_intake.tests.test_instagram_provider_content import InstagramProviderContentTests
from adapters.link_intake.tests.test_instagram_content import native,modern

class InstagramBindingReviewTests(unittest.TestCase):
 provider=InstagramProviderContentTests.provider
 def test_same_shortcode_different_sha_is_rejected_by_describe_and_validate(self):
  provider,fetcher,body,calls=self.provider();resolution=provider.resolve('https://www.instagram.com/p/Leaf_1/',{'capture_original':True})
  source=next(c for c in resolution.candidates if c.candidate_id=='original_page')
  changed=native();changed['caption']['text']='Different source caption'
  foreign=replace(source,candidate_id='foreign-source',locator='locator:foreign')
  from adapters.link_intake.fetch import SecureFetcher
  class Transport:
   def open(self,url,addresses):
    class Response:
     status=200;headers={'content-type':'text/html'}
     def __init__(self):self.body=modern(changed);self.position=0
     def read(self,size):data=self.body[self.position:self.position+size];self.position+=len(data);return data
     def close(self):pass
    return Response()
  reader=SecureFetcher(fetcher.root,resolver=fetcher.resolver,transport=Transport(),clock=fetcher.clock,deadline=fetcher.deadline)
  stage=reader.fetch(foreign,'https://www.instagram.com/p/Leaf_1/')
  for method in [provider.describe_original,provider.validate_original]:
   with self.subTest(method=method.__name__):
    with self.assertRaises(ValueError):method(resolution,source,stage)
  fetcher.discard(stage)
 def test_another_resolution_is_rejected_and_same_hash_is_accepted(self):
  provider,fetcher,body,calls=self.provider();resolution=provider.resolve('https://www.instagram.com/p/Leaf_1/',{'capture_original':True})
  source=next(c for c in resolution.candidates if c.candidate_id=='original_page')
  stage=fetcher.fetch(source,provider.locators.resolve(source.locator,binding=provider.locators.binding))
  self.assertEqual(provider.describe_original(resolution,source,stage)['text']['status'],'complete')
  self.assertIsNone(provider.validate_original(resolution,source,stage))
  other=replace(resolution,title='Different resolution, same shortcode')
  for method in [provider.describe_original,provider.validate_original]:
   with self.subTest(method=method.__name__):
    with self.assertRaises(ValueError):method(other,source,stage)
  fetcher.discard(stage)

class OpusContainerReviewTests(unittest.TestCase):
 def parse(self,data):return bilibili_opus.parse_original(json.dumps(data,ensure_ascii=False).encode(),'123')
 def test_dict_list_items_is_raw_retained_partial_not_empty_complete(self):
  data=payload();data['data']['item']['modules'][1]['module_content']['paragraphs'].append(
    {'list':{'style':1,'items':{'text':'missing list item'}}})
  plan=self.parse(data)
  self.assertIn('missing list item',json.dumps(plan['unknown_nodes']))
  self.assertIn('list_items_unknown',plan['missing_reasons'])
  raw=json.dumps(data).encode()
  self.assertEqual(bilibili_opus.original_completeness(raw,'123')['text']['status'],'partial')
 def test_unknown_module_content_after_normal_body_is_preserved_partial(self):
  data=payload();data['data']['item']['modules'].append({'module_type':'MODULE_TYPE_CONTENT',
    'module_content':{'new_paragraph_schema':{'text':'missing original body'}}})
  plan=self.parse(data)
  self.assertIn('missing original body',json.dumps(plan['unknown_nodes']))
  self.assertIn('content_unknown',plan['missing_reasons'])
  self.assertEqual(bilibili_opus.original_completeness(json.dumps(data).encode(),'123')['text']['status'],'partial')
  good=payload();self.assertEqual(bilibili_opus.original_completeness(json.dumps(good).encode(),'123')['text']['status'],'complete')

class FormulaRenderReviewTests(unittest.TestCase):
 def test_html_dollars_backticks_and_normal_latex_use_safe_literal_representation(self):
  values=['<img src=x onerror=alert(1)>','cost $5 and $$display$$','x`[danger](javascript:bad)',r'\frac{a}{b}+\alpha']
  for value in values:
   with self.subTest(value=value):
    data=payload();data['data']['item']['modules'][1]['module_content']['paragraphs'].append(
      {'text':{'nodes':[{'formula':{'latex_content':value}}]}})
    plan=bilibili_opus.parse_original(json.dumps(data).encode(),'123');text=bilibili_opus.render_markdown(plan)
    self.assertNotIn('<img',text);self.assertNotIn('$'+value+'$',text)
    self.assertIn(html.escape(value,quote=False).replace('$','&#36;').replace('`','&#96;'),text)
    self.assertEqual(plan['blocks'][-1]['nodes'][0]['text'],value)

class SelectedPartReviewTests(unittest.TestCase):
 def test_conflicting_native_pages_cid_cannot_be_labelled_p2(self):
  info={'id':'BV1bK411W797','cid':111,'pages':[{'cid':111},{'cid':222}]}
  with self.assertRaises(ValueError):bilibili_auxiliary.describe(info,'https://www.bilibili.com/video/BV1bK411W797?p=2')
 def test_verified_page_and_bare_first_part_and_unknown_evidence(self):
  info={'id':'BV1bK411W797','cid':222,'pages':[{'page':1,'cid':111},{'page':2,'cid':222}]}
  plan=bilibili_auxiliary.describe(info,'https://www.bilibili.com/video/BV1bK411W797?p=2')
  self.assertEqual(plan['scope']['selected_part'],2);self.assertEqual(plan['scope']['cid'],222)
  info['cid']=111
  plan=bilibili_auxiliary.describe(info,'https://www.bilibili.com/video/BV1bK411W797')
  self.assertEqual(plan['scope']['selected_part'],1)
  unknown=bilibili_auxiliary.describe({'id':'BV1bK411W797','cid':111},'https://www.bilibili.com/video/BV1bK411W797?p=2')
  self.assertIsNone(unknown['scope']['selected_part']);self.assertIsNone(unknown['scope']['cid'])
  self.assertIn('selected_part_unconfirmed',unknown['missing_reasons'])

class SubtitleRenderReviewTests(unittest.TestCase):
 def test_literal_markup_entities_unicode_and_blank_paragraph_lines_cannot_split_cue(self):
  value='literal <sample> & entities\n\nsecond paragraph 中文🙂'
  raw=json.dumps({'body':[{'from':0,'to':3,'content':value}]},ensure_ascii=False).encode()
  for output in ['srt','vtt']:
   with self.subTest(output=output):
    result=youtube_auxiliary.derive_subtitle(raw,'bilibili',output=output)
    self.assertNotIn('<sample>',result['text'])
    self.assertIn('&lt;sample&gt; &amp; entities',result['text'])
    self.assertIn('中文🙂',result['text'])
    self.assertNotIn('entities\n\nsecond',result['text'])
    self.assertEqual(result['source_cues'][0]['text'],value)
    self.assertIn('cue_blank_lines_encoded',result['text_policy'])
    self.assertEqual(len(re.findall(r' --> ',result['text'])),1)



class FixedExtractorCatalogRepairTests(unittest.TestCase):
 """Pinned real extraction/chapters/handler, with every network edge in memory."""
 bvid='BV1bK411W797';cid=123;aid=456
 def fixture(self,root,body=None,*,chapters=True,aid_matches=True,native_aid=True,pages=True):
  import yt_dlp
  from adapters.link_intake.media_backend import secure_ydl_class,ydl_options
  from adapters.link_intake.fetch import SecureFetcher
  self.assertEqual(yt_dlp.version.__version__,'2026.08.19')
  f=SecureFetcher(root,max_bytes=8*1024*1024,resolver=lambda *a:('93.184.216.34',),deadline=time.monotonic()+20)
  f.aux_catalogs=[];sessions=[]
  raw=body if body is not None else json.dumps({'code':0,'data':{'cid':123,'subtitle':{'subtitles':[]}}}).encode()
  class Session:
   def __init__(self,**kwargs):self.closed=False;self.responses=[];sessions.append(self)
   def request(self,method,url,**kwargs):
    response=SimpleNamespace(status_code=200,headers={'content-type':'application/json'},url=url,reason='OK',closed=False)
    response.iter_content=lambda:iter([raw])
    response.close=lambda:setattr(response,'closed',True)
    self.responses.append(response);return response
   def close(self):self.closed=True
  ydl=secure_ydl_class(f)(ydl_options(root,'bilibili',f.max_bytes,'/unused/ffmpeg'))
  ie=ydl.get_info_extractor('BiliBili')
  native={'videoData':{'bvid':self.bvid,'aid':self.aid,'cid':self.cid,'title':'Fixture',
   'pages':[{'cid':self.cid,'page':1}]}}
  if not native_aid:native['videoData'].pop('aid')
  if pages is False:native['videoData'].pop('pages')
  elif isinstance(pages,list):native['videoData']['pages']=pages
  webpage='window.__INITIAL_STATE__='+json.dumps(native)+';'
  ie._download_webpage_handle=lambda url,*a,**k:(webpage,SimpleNamespace(url=url))
  ie._download_playinfo=lambda *a,**k:{'dash':{},'timelength':1000}
  ie.extract_formats=lambda *a,**k:[{'format_id':'memory','url':'https://public.example.org/media.mp4'}]
  def download_json(url,*args,**kwargs):
   if url.endswith('/pagelist'):return {'data':native['videoData'].get('pages',[])}
   query=kwargs.get('query',{})
   self.assertEqual(query,{'aid':self.aid,'cid':self.cid})
   from yt_dlp.networking import Request
   from urllib.parse import urlencode
   if not aid_matches:query=dict(query,aid=999)
   response=ydl.urlopen(Request(url+'?'+urlencode(query)))
   try:return json.loads(response.read())
   finally:response.close()
  ie._download_json=download_json
  if not chapters:ie._get_chapters=lambda *a:None
  return f,ydl,ie,Session,sessions,raw

 def test_real_bare_single_part_uses_exact_selected_cid(self):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,chapters=False)
   with ydl:
    info=ie._real_extract('https://www.bilibili.com/video/'+self.bvid)
   self.assertEqual(info['id'],self.bvid)
   t=Transport();t.responses=[Response(raw,headers={'content-type':'application/json'})];f.transport=t
   plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/'+self.bvid,'bilibili',f,root)
   self.assertEqual(len(t.calls),1);self.assertIn('cid=123',t.calls[0][0])
   self.assertEqual(plan['scope']['cid'],123);self.assertEqual(plan['expected_subtitles'],0)
   self.assertEqual(plan['missing_reasons'],[]);self.assertEqual(len(artifacts),1)

 def test_real_bare_single_part_without_pages_uses_native_selected_cid(self):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,pages=False)
   with ydl,patch('curl_cffi.requests.Session',Session):info=ie._real_extract('https://www.bilibili.com/video/'+self.bvid)
   with patch.object(f,'fetch',side_effect=AssertionError('duplicate GET')):
    plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/'+self.bvid,'bilibili',f,root,catalogs=f.aux_catalogs)
   self.assertEqual(plan['scope']['cid'],123);self.assertEqual(plan['expected_subtitles'],0)
   self.assertEqual(plan['missing_reasons'],[]);self.assertEqual(len(artifacts),1)

 def test_real_chapters_aid_catalog_is_reused_without_second_get(self):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   raw=json.dumps({'code':0,'data':{'cid':123,'subtitle':{'subtitles':[
    {'lan':'zh-CN','ai_type':0,'subtitle_url':'//aisubtitle.hdslb.com/original.json'}]}}}).encode()
   f,ydl,ie,Session,sessions,raw=self.fixture(root,raw)
   with ydl,patch('curl_cffi.requests.Session',Session):
    info=ie._real_extract('https://www.bilibili.com/video/'+self.bvid)
   from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
   subtitle=json.dumps({'body':[{'from':0,'to':1,'content':'NATIVE_END'}]}).encode()
   transport=Transport();transport.responses=[Response(subtitle,headers={'content-type':'application/json'})];f.transport=transport
   with patch.object(f,'fetch',wraps=f.fetch) as fetch:
    plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/'+self.bvid,'bilibili',f,root,catalogs=f.aux_catalogs)
   self.assertEqual(len(sessions),1);self.assertEqual(plan['expected_subtitles'],1)
   self.assertEqual(fetch.call_count,1);self.assertEqual(transport.calls[0][0],'https://aisubtitle.hdslb.com/original.json')
   self.assertEqual(len(artifacts),2);self.assertEqual((root/'subtitle-catalog.json').read_bytes(),raw)
   self.assertEqual((root/artifacts[1]['filename']).read_bytes(),subtitle)
   self.assertEqual(plan['missing_reasons'],[])

 def test_chapters_without_native_aid_binding_remains_partial(self):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,native_aid=False)
   with ydl,patch('curl_cffi.requests.Session',Session):
    info=ie._real_extract('https://www.bilibili.com/video/'+self.bvid)
    # A direct aid request outside the extractor's bound chapter call is unbound.
    ie._get_chapters(self.aid,self.cid)
   self.assertIsNone(f.aux_catalogs[0]['bvid'])
   with patch.object(f,'fetch',side_effect=ValueError('http_failed')):
    plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/'+self.bvid,'bilibili',f,root,catalogs=f.aux_catalogs)
   self.assertIsNone(plan['expected_subtitles']);self.assertEqual(artifacts,[])

 def test_wrong_aid_cannot_bind_catalog_even_when_cid_matches(self):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,aid_matches=False)
   with ydl,patch('curl_cffi.requests.Session',Session):info=ie._real_extract('https://www.bilibili.com/video/'+self.bvid)
   with patch.object(f,'fetch',side_effect=ValueError('http_failed')):
    plan,artifacts=capture_auxiliary(info,'https://www.bilibili.com/video/'+self.bvid,'bilibili',f,root,catalogs=f.aux_catalogs)
   self.assertIsNone(plan['expected_subtitles']);self.assertEqual(artifacts,[])

 def test_real_handler_catalog_cap_closes_response_and_session_immediately(self):
  from yt_dlp.networking import Request
  from adapters.link_intake.fetch import FetchError
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,b'x'*(2*1024*1024+2*65536))
   with ydl,patch('curl_cffi.requests.Session',Session):
    response=ydl.urlopen(Request('https://api.bilibili.com/x/player/wbi/v2?aid=456&cid=123'))
    with self.assertRaisesRegex(FetchError,'size_limit'):response.read()
    self.assertTrue(sessions[0].responses[0].closed);self.assertTrue(sessions[0].closed)

 def test_duplicate_native_cid_cannot_be_overridden_by_explicit_p2(self):
  self.assert_ambiguous_pages([{'cid':123,'page':1},{'cid':123,'page':2}],2)

 def test_duplicate_native_page_cannot_bind_closed_aid_catalog(self):
  self.assert_ambiguous_pages([{'cid':123,'page':1},{'cid':456,'page':1}],1)

 def assert_ambiguous_pages(self,pages,part):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,pages=pages)
   url='https://www.bilibili.com/video/'+self.bvid+'?p='+str(part)
   with ydl,patch('curl_cffi.requests.Session',Session):info=ie._real_extract(url)
   self.assertEqual(info['id'],self.bvid+'_p'+str(part))
   self.assertIsNone(f.aux_catalogs[0]['bvid'])
   # Even a supplied BV/CID catalog must not bypass contradictory native pages.
   for catalogs in (f.aux_catalogs,[dict(bvid=self.bvid,cid=self.cid,raw=raw),*f.aux_catalogs]):
    with self.subTest(bound_catalog=catalogs[0]['bvid'] is not None):
     with patch.object(f,'fetch',side_effect=AssertionError('ambiguous identity GET')) as fetch:
      plan,artifacts=capture_auxiliary(info,url,'bilibili',f,root,catalogs=catalogs)
     self.assertEqual(fetch.call_count,0);self.assertEqual(artifacts,[])
     self.assertIsNone(plan['scope']['cid']);self.assertIsNone(plan['scope']['selected_part'])
     self.assertIsNone(plan['expected_subtitles']);self.assertTrue(plan['missing_reasons'])

 def test_unique_native_pages_prove_explicit_requested_p2(self):
  from adapters.link_intake.auxiliary_capture import capture_auxiliary
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);root.chmod(0o700)
   f,ydl,ie,Session,sessions,raw=self.fixture(root,pages=[{'cid':456,'page':1},{'cid':123,'page':2}])
   url='https://www.bilibili.com/video/'+self.bvid+'?p=2'
   with ydl,patch('curl_cffi.requests.Session',Session):info=ie._real_extract(url)
   self.assertEqual(f.aux_selected_calls,[dict(bvid=self.bvid,cid=self.cid,selected_part=2)])
   with patch.object(f,'fetch',side_effect=AssertionError('duplicate GET')):
    plan,artifacts=capture_auxiliary(info,url,'bilibili',f,root,catalogs=f.aux_catalogs)
   self.assertEqual(plan['scope']['selected_part'],2);self.assertEqual(plan['scope']['cid'],123)
   self.assertEqual(plan['expected_subtitles'],0);self.assertEqual(plan['missing_reasons'],[])
   self.assertEqual(len(artifacts),1)

class CatalogLanguageRepairTests(unittest.TestCase):
 def test_list_language_is_typed_invalid_content(self):self.assert_invalid_language([])
 def test_object_language_is_typed_invalid_content(self):self.assert_invalid_language({})
 def assert_invalid_language(self,language):
  payload={'code':0,'data':{'cid':123,'subtitle':{'subtitles':[
   {'lan':language,'ai_type':0,'subtitle_url':'//aisubtitle.hdslb.com/original.json'}]}}}
  with self.assertRaisesRegex(ValueError,'^subtitle_catalog_invalid$'):
   bilibili_auxiliary.parse_subtitle_catalog(payload,bvid='BV1bK411W797',cid=123)

 def test_list_language_keeps_actual_worker_media(self):self.assert_worker_language([])
 def test_object_language_keeps_actual_worker_media(self):self.assert_worker_language({})
 def test_valid_native_and_auto_languages_keep_actual_worker_media_and_text(self):
  for language,ai,normalized in [('zh-CN',0,'zh-CN'),('en',0,'en'),('ai-zh',1,'zh')]:
   with self.subTest(language=language):self.assert_worker_language(language,ai=ai,normalized=normalized)

 def assert_worker_language(self,language,*,ai=0,normalized=None):
  from adapters.link_intake import media_backend as media
  from adapters.link_intake.auxiliary_capture import record_bilibili_selection
  from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
  body=json.dumps({'code':0,'data':{'cid':123,'subtitle':{'subtitles':[
   {'lan':language,'ai_type':ai,'subtitle_url':'//aisubtitle.hdslb.com/original.json'}]}}}).encode()
  subtitle=json.dumps({'body':[{'from':0,'to':1,'content':'LANGUAGE_CONTROL'}]}).encode()
  transport=Transport();transport.responses=[Response(subtitle,headers={'content-type':'application/json'})]
  class YDL:
   def __init__(self,opts):self.opts=opts
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def extract_info(self,*a,**k):return {'id':'BV1bK411W797_p1','extractor_key':'BiliBili','cid':123}
   def process_info(self,info):Path(self.opts['paths']['home'],'media.mp4').write_bytes(b'media-fixture')
  def ydl_class(policy):
   record_bilibili_selection(policy,'BV1bK411W797',123)
   policy.aux_catalogs=[dict(bvid='BV1bK411W797',cid=123,raw=body)]
   policy.resolver=lambda *a:('93.184.216.34',);policy.transport=transport
   return YDL
  with tempfile.TemporaryDirectory() as tmp:
   task=Path(tmp);task.chmod(0o700);tool=task/'tool';tool.write_bytes(b'not executed')
   artifact=dict(kind='video',mime='video/mp4',bytes=13,sha256=hashlib.sha256(b'media-fixture').hexdigest(),
    audio_expected=None,audio_observed=True,duration=1,streams=[],decode_status='ok')
   with patch.object(media,'secure_ydl_class',side_effect=ydl_class),patch('adapters.link_intake.media_validate.validate_media',return_value=artifact):
    result=media._video_worker('https://www.bilibili.com/video/BV1bK411W797?p=1','bilibili',task,1024*1024,time.monotonic()+20,str(tool),str(tool))
   self.assertEqual(result['status'],'ok')
   manifest=result['captured_manifest']
   self.assertEqual(manifest['artifacts'][0]['sha256'],artifact['sha256'])
   checkpoint=json.loads((task/'receipt.json').read_bytes())
   self.assertEqual(checkpoint['status'],'partial');self.assertEqual(checkpoint['captured_manifest']['artifacts'][0]['sha256'],artifact['sha256'])
   self.assertEqual((task/'media.mp4').read_bytes(),b'media-fixture')
   if normalized is None:
    self.assertIsNone(manifest['expected']['text'])
    self.assertIn('subtitle_catalog_invalid',manifest['missing_reasons']['text'])
    self.assertEqual(manifest['artifacts'],checkpoint['captured_manifest']['artifacts'])
    self.assertEqual(transport.calls,[])
   else:
    self.assertEqual(manifest['expected']['text'],1);self.assertEqual(manifest['missing_reasons']['text'],[])
    self.assertEqual(manifest['artifacts'][-1]['language'],normalized)
    self.assertEqual((task/manifest['artifacts'][-1]['filename']).read_bytes(),subtitle)
    self.assertEqual(len(transport.calls),1)

class CatalogIsolationRepairTests(unittest.TestCase):
 def test_deep_catalog_keeps_actual_worker_media_result_and_checkpoint(self):
  from adapters.link_intake import media_backend as media
  from adapters.link_intake.auxiliary_capture import record_bilibili_selection
  body=b'['*20000+b'0'+b']'*20000
  class YDL:
   def __init__(self,opts):self.opts=opts
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def extract_info(self,*a,**k):return {'id':'BV1bK411W797_p1','extractor_key':'BiliBili','cid':123}
   def process_info(self,info):Path(self.opts['paths']['home'],'media.mp4').write_bytes(b'media-fixture')
  def ydl_class(policy):
   record_bilibili_selection(policy,'BV1bK411W797',123)
   policy.aux_catalogs=[dict(bvid='BV1bK411W797',cid=123,raw=body)]
   return YDL
  with tempfile.TemporaryDirectory() as tmp:
   task=Path(tmp);task.chmod(0o700);tool=task/'tool';tool.write_bytes(b'not executed')
   artifact=dict(kind='video',mime='video/mp4',bytes=13,sha256=hashlib.sha256(b'media-fixture').hexdigest(),
    audio_expected=None,audio_observed=True,duration=1,streams=[],decode_status='ok')
   with patch.object(media,'secure_ydl_class',side_effect=ydl_class),patch('adapters.link_intake.media_validate.validate_media',return_value=artifact):
    result=media._video_worker('https://www.bilibili.com/video/BV1bK411W797?p=1','bilibili',task,1024*1024,time.monotonic()+20,str(tool),str(tool))
   self.assertEqual(result['status'],'ok')
   manifest=result['captured_manifest'];self.assertIsNone(manifest['expected'].get('text'))
   self.assertTrue(manifest['missing_reasons']['text'])
   self.assertEqual(manifest['artifacts'][0]['sha256'],artifact['sha256'])
   checkpoint=json.loads((task/'receipt.json').read_bytes())
   self.assertEqual(checkpoint['status'],'partial');self.assertEqual(checkpoint['captured_manifest']['artifacts'][0]['sha256'],artifact['sha256'])
   self.assertEqual((task/'media.mp4').read_bytes(),b'media-fixture')

if __name__=='__main__':unittest.main()

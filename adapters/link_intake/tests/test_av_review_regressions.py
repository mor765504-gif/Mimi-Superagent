"""Astra e302e8ca P2 repros; local stages and synthetic nodes only."""
import copy,html,json,re,unittest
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

if __name__=='__main__':unittest.main()

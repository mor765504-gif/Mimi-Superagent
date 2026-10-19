"""Synthetic projection of fixed BBDownNext parser cases with explicit identity."""
import copy,importlib,importlib.util,json,unittest

def helper():
 name='adapters.link_intake.bilibili_opus'
 if importlib.util.find_spec(name) is None:raise AssertionError('Opus port missing')
 return importlib.import_module(name)

def payload():
 return {'code':0,'data':{'item':{'id_str':'123','basic':{'title':'原标题','uid':1},'modules':[
  {'module_type':'MODULE_TYPE_TOP','module_top':{'display':{'album':{'pics':[{'url':'//i0.hdslb.com/top.jpg'}]}}}},
  {'module_type':'MODULE_TYPE_CONTENT','module_content':{'paragraphs':[
   {'para_type':1,'text':{'nodes':[{'word':{'words':'标题','font_size':24,'style':{'bold':True}}}]}},
   {'para_type':1,'text':{'nodes':[{'word':{'words':'完整 中文🙂\n换行'}},{'rich':{'orig_text':'链接','jump_url':'https://www.bilibili.com/video/BV1bK411W797'}}]}},
   {'para_type':3,'line':{'pic':{'url':'//i0.hdslb.com/figure.png','caption':'配图'}}},
   {'para_type':4,'text':{'nodes':[{'word':{'words':'引文'}}]}},
   {'para_type':5,'list':{'style':1,'items':[{'level':1,'order':2,'nodes':[{'word':{'words':'列表'}}]}]}},
   {'code':{'lang':'language-python','content':'print("````")'}},
   {'link_card':{'card':{'show_text':'卡片无 URL','biz_id':'20233251'}}}
  ]}}]}}}

class OpusPortTests(unittest.TestCase):
 def test_structured_markdown_images_and_source_binding(self):
  mod=helper();raw=json.dumps(payload(),ensure_ascii=False).encode();plan=mod.parse_original(raw,'123')
  self.assertEqual(plan['expected_media'],2)
  self.assertEqual([a['asset_id'] for a in plan['assets']],['image-01','image-02'])
  text=mod.render_markdown(plan,{'image-01':'top.jpg','image-02':'figure.png'})
  for fragment in ['## **标题**','完整 中文🙂\n换行','> 引文','2. 列表','卡片无 URL','figure.png','`````python']:
   self.assertIn(fragment,text)
  self.assertNotIn('https://i0.hdslb.com',text)
  receipt=mod.original_completeness(raw,'123')
  self.assertEqual(receipt['text']['status'],'complete');self.assertEqual(receipt['media']['status'],'partial')
  self.assertIsNone(receipt['media']['observed'])
 def test_unknown_rich_and_paragraph_nodes_are_retained_and_partial(self):
  mod=helper();data=payload();paras=data['data']['item']['modules'][1]['module_content']['paragraphs']
  paras.extend([{'para_type':88,'novel':{'words':'未知块'}},{'para_type':1,'text':{'nodes':[{'novel_rich':{'text':'未知节点'}}]}}])
  raw=json.dumps(data,ensure_ascii=False).encode();plan=mod.parse_original(raw,'123')
  self.assertEqual(len(plan['unknown_nodes']),2)
  self.assertIn('未知块',mod.render_markdown(plan));self.assertIn('未知节点',mod.render_markdown(plan))
  self.assertEqual(mod.original_completeness(raw,'123')['text']['status'],'partial')
 def test_identity_missing_mismatch_and_blocked_are_not_source_success(self):
  mod=helper()
  for mutation in ['missing','different','blocked']:
   data=payload();item=data['data']['item']
   if mutation=='missing':del item['id_str']
   elif mutation=='different':item['id_str']='999'
   else:item['modules'].append({'module_type':'MODULE_TYPE_BLOCKED','module_blocked':{'hint_message':'not an access proof'}})
   with self.assertRaises(ValueError):mod.parse_original(json.dumps(data).encode(),'123')
 def test_null_text_figure_shape_and_duplicate_image_positions(self):
  mod=helper();data=payload();paras=data['data']['item']['modules'][1]['module_content']['paragraphs']
  paras.append({'para_type':2,'text':None,'pic':{'pics':[{'url':'//i0.hdslb.com/top.jpg'}]}})
  plan=mod.parse_original(json.dumps(data).encode(),'123')
  self.assertEqual(plan['expected_media'],3)
  self.assertEqual(plan['assets'][0]['url'],plan['assets'][-1]['url'])
  self.assertNotEqual(plan['assets'][0]['asset_id'],plan['assets'][-1]['asset_id'])
 def test_html_native_snapshot_with_exact_id_and_legacy_html_is_partial(self):
  mod=helper();data=payload()['data'];article={'opusId':'123','detail':data['item']}
  raw=('<html><script>window.__INITIAL_STATE__='+json.dumps(article)+';</script></html>').encode()
  self.assertEqual(mod.parse_original(raw,'123')['expected_media'],2)
  cv={'code':0,'data':{'id':7,'title':'Old','content':'<p>正文</p><table><tr><td>保留</td></tr></table>','type':0}}
  plan=mod.parse_original(json.dumps(cv).encode(),'cv7')
  self.assertIn('保留',mod.render_markdown(plan))
  self.assertEqual(mod.original_completeness(json.dumps(cv).encode(),'cv7')['text']['status'],'partial')
 def test_asset_paths_cannot_escape_and_unknown_link_is_preserved(self):
  mod=helper();plan=mod.parse_original(json.dumps(payload()).encode(),'123')
  with self.assertRaises(ValueError):mod.render_markdown(plan,{'image-01':'../escape'})
  data=payload();data['data']['item']['modules'][1]['module_content']['paragraphs'][1]['text']['nodes'][1]['rich']['jump_url']='javascript:alert(1)'
  result=mod.parse_original(json.dumps(data).encode(),'123')
  self.assertIn('rich_link_unresolved',result['missing_reasons'])
  self.assertIn('javascript:alert',json.dumps(result['unknown_nodes']))


class OpusRenderSafetyTests(unittest.TestCase):
 def test_mappings_are_relative_files_and_decoded_code_fence_is_long_enough(self):
  mod=helper();plan=mod.parse_original(json.dumps(payload()).encode(),'123')
  for path in ['https://evil.test/x.jpg','x>evil.png','']:
   with self.subTest(path=path):
    with self.assertRaises(ValueError):mod.render_markdown(plan,{'image-01':path})
  data=payload();data['data']['item']['modules'][1]['module_content']['paragraphs'][5]['code']['content']='&#96;&#96;&#96;&#96;'
  rendered=mod.render_markdown(mod.parse_original(json.dumps(data).encode(),'123'))
  self.assertIn('`````python\n````\n`````',rendered)

if __name__=='__main__':unittest.main()

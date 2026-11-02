"""Pure native-node/caption tests, explicitly synthetic. No media/live claim."""
import importlib,importlib.util,json,unittest
from pathlib import Path
ROOT=Path(__file__).parent/'fixtures'/'instagram'

def helper():
 path='adapters.link_intake.instagram_content'
 if importlib.util.find_spec(path) is None:raise AssertionError('Instagram content helper missing')
 return importlib.import_module(path)

def modern(post):
 return ('<html><script data-sjs>'+json.dumps({'require':[['RelayPrefetchedStreamCache','next',[],[
  {'__bbox':{'result':{'data':{'xig_polaris_media':{'if_not_gated_logged_out':post}}}}}]]]},ensure_ascii=False)+'</script></html>').encode()

def native():
 return {'code':'Leaf_1','media_type':8,'user':{'is_private':False,'username':'synthetic'},
  'caption':{'text':'完整 caption\n第二行 中文🙂 https://example.org/a'},'carousel_media':[
   {'pk':'one','media_type':1,'image_versions2':{'candidates':[
    {'url':'https://scontent.cdninstagram.com/small.jpg','width':100,'height':100},
    {'url':'https://scontent.cdninstagram.com/large.webp','width':1000,'height':800}]}},
   {'pk':'two','media_type':2,'video_versions':[{'url':'https://scontent.cdninstagram.com/video.mp4','width':720,'height':1280}],
    'image_versions2':{'candidates':[{'url':'https://scontent.cdninstagram.com/poster.jpg','width':200,'height':300}]}}]}

class InstagramContentTests(unittest.TestCase):
 def test_complete_caption_is_preserved_and_preview_is_cover(self):
  mod=helper();post=native();plan=mod.parse_original(modern(post),'Leaf_1')
  self.assertEqual(plan['caption'],post['caption']['text'])
  self.assertEqual(plan['expected_media'],2)
  self.assertEqual([(a['asset_id'],a['role'],a['kind']) for a in plan['assets']],
    [('item-01','content','image'),('item-02','content','video'),('item-02-preview','cover','image')])
  self.assertEqual(plan['assets'][0]['width'],1000)
  self.assertEqual(plan['assets'][0]['mime'],'image/webp')
  self.assertEqual(plan['image_quality'],'best_available_anonymous')
  self.assertNotIn('transcript',plan)
 def test_same_bytes_in_distinct_positions_remain_two_assets(self):
  mod=helper();post=native();post['carousel_media']=[post['carousel_media'][0]]*2
  plan=mod.parse_original(modern(post),'Leaf_1')
  self.assertEqual([a['asset_id'] for a in plan['assets']],['item-01','item-02'])
 def test_unknown_node_preserves_raw_and_requires_partial(self):
  mod=helper();post=native();post['carousel_media'].append({'media_type':99,'novel_field':{'text':'keep me'}})
  plan=mod.parse_original(modern(post),'Leaf_1')
  self.assertEqual(plan['expected_media'],3)
  self.assertEqual(plan['unknown_nodes'][0]['raw']['novel_field']['text'],'keep me')
  self.assertIn('media_node_unknown',plan['missing_reasons'])
  receipt=mod.original_completeness(modern(post),'Leaf_1')
  self.assertEqual(receipt['text']['status'],'complete');self.assertEqual(receipt['media']['status'],'partial')
  self.assertIsNone(receipt['media']['observed'])
 def test_private_unknown_and_wrong_identity_never_grant_access(self):
  mod=helper()
  for field,value in [('is_private',True),('is_private',None)]:
   post=native();post['user'][field]=value
   with self.assertRaises(ValueError):mod.parse_original(modern(post),'Leaf_1')
  with self.assertRaises(ValueError):mod.parse_original(modern(native()),'other')
  with self.assertRaises(ValueError):mod.parse_original(b'<html>login shell</html>','Leaf_1')
 def test_missing_caption_and_explicit_no_caption_are_different(self):
  mod=helper();post=native();del post['caption']
  self.assertEqual(mod.parse_original(modern(post),'Leaf_1')['caption_status'],'unknown')
  self.assertIsNone(mod.original_completeness(modern(post),'Leaf_1')['text']['expected'])
  post['caption']=None
  self.assertEqual(mod.parse_original(modern(post),'Leaf_1')['caption_status'],'absent')
  self.assertEqual(mod.original_completeness(modern(post),'Leaf_1')['text']['expected'],0)
 def test_existing_legacy_and_modern_nodes_are_pure_without_lazy_network(self):
  mod=helper()
  for filename in ['public.html','modern.html','carousel.html']:
   with self.subTest(filename=filename):
    plan=mod.parse_original((ROOT/filename).read_bytes(),'Leaf_1')
    self.assertTrue(plan['assets']);self.assertTrue(plan['source_snapshot_sha256'])


class InstagramRawInfoTests(unittest.TestCase):
 def test_private_native_product_hook_and_raw_info_without_catalog_are_distinct(self):
  mod=helper();info={'id':'Leaf_1','extractor_key':'Instagram','_type':'playlist','entries':[{'id':'child-video'}],
     'description':'完整\ncaption https://example.org/','_native_schema':'modern','_native_media':native()}
  self.assertTrue(callable(getattr(mod,'describe',None)))
  plan=mod.describe(info,'https://www.instagram.com/p/Leaf_1/')
  self.assertEqual(plan['expected_media'],2);self.assertEqual(plan['caption'],native()['caption']['text'])
  del info['_native_media'];del info['_native_schema']
  plan=mod.describe(info,'https://www.instagram.com/p/Leaf_1/')
  self.assertIsNone(plan['expected_media']);self.assertEqual(plan['caption'],info['description'])
  self.assertIn('carousel_native_catalog_required',plan['missing_reasons'])
  self.assertEqual(plan['assets'],[])
 def test_generic_playlist_and_wrong_parent_are_not_single_post(self):
  mod=helper();self.assertTrue(callable(getattr(mod,'describe',None)))
  for info in [{'id':'profile','extractor_key':'InstagramUser','_type':'playlist','entries':[]},
               {'id':'other','extractor_key':'Instagram','_type':'playlist','entries':[]}]:
   with self.assertRaises(ValueError):mod.describe(info,'https://www.instagram.com/p/Leaf_1/')

class InstagramExpectationTests(unittest.TestCase):
 def test_literal_native_audio_and_duration_expectations_remain_nullable(self):
  mod=helper();post=native();video=post['carousel_media'][1]
  video['has_audio']=True;video['video_duration']=3.25
  plan=mod.parse_original(modern(post),'Leaf_1');asset=next(a for a in plan['assets'] if a['kind']=='video')
  self.assertIs(asset.get('audio_expected'),True);self.assertEqual(asset.get('duration'),3.25)
  video['has_audio']='yes';video['video_duration']=False
  asset=next(a for a in mod.parse_original(modern(post),'Leaf_1')['assets'] if a['kind']=='video')
  self.assertIsNone(asset.get('audio_expected'));self.assertIsNone(asset.get('duration'))

if __name__=='__main__':unittest.main()

class InstagramChildPrivacyTests(unittest.TestCase):
 def test_explicit_nonboolean_child_privacy_is_not_false(self):
  mod=helper();post=native();post['carousel_media'][0]['user']={'is_private':0}
  with self.assertRaises(ValueError):mod.parse_original(modern(post),'Leaf_1')

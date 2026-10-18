"""Local synthetic transport -> real SecureFetcher/captured-source boundaries."""
import hashlib,json,tempfile,time,unittest,shutil
from pathlib import Path
from adapters.link_intake.fetch import SecureFetcher,FetchError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers.bilibili import BilibiliProvider
from adapters.link_intake.tests.test_bilibili_opus import payload

URL='https://www.bilibili.com/opus/123'
class BilibiliProviderOpusTests(unittest.TestCase):
 def provider(self,status=200,unknown=False):
  root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup);path=Path(root.name);path.chmod(0o700)
  data=payload()['data']
  if unknown:data['item']['modules'][1]['module_content']['paragraphs'].append({'para_type':99,'novel':{'text':'retain source'}})
  body=('<html><script>window.__INITIAL_STATE__='+json.dumps({'opusId':'123','detail':data['item']})+';</script></html>').encode()
  calls=[]
  class Transport:
   def open(self,url,addresses):
    calls.append(url)
    class Response:
     headers={'content-type':'text/html'}
     def __init__(self):self.status=status;self.pos=0
     def read(self,size):part=body[self.pos:self.pos+size];self.pos+=len(part);return part
     def close(self):pass
    return Response()
  fetcher=SecureFetcher(path,resolver=lambda h,p:('93.184.216.34',),transport=Transport(),deadline=time.monotonic()+30)
  vault=EphemeralLocators(HostBinding('synthetic','synthetic','synthetic'))
  return BilibiliProvider(fetcher,vault),fetcher,body,calls
 def test_native_snapshot_and_original_images_are_production_candidates(self):
  provider,fetcher,body,calls=self.provider()
  self.assertTrue(provider.can_handle(URL),'Opus selector missing')
  result=provider.resolve(URL,{'capture_original':True})
  self.assertEqual(result.source_id,'123');self.assertEqual(len(result.candidates),3)
  source=next(c for c in result.candidates if c.candidate_id=='original_page')
  stage=fetcher.fetch(source,provider.locators.resolve(source.locator,binding=provider.locators.binding))
  self.assertEqual(stage.sha256,hashlib.sha256(body).hexdigest());self.assertEqual(calls,[URL])
  receipt=provider.describe_original(result,source,stage)
  self.assertEqual(receipt['text']['status'],'complete');self.assertEqual(receipt['source_snapshot_sha256'],stage.sha256)
  self.assertEqual(provider.describe_candidates(result)['original_page']['role'],'evidence')
  fetcher.discard(stage)
 def test_412_remains_typed_and_no_wait_retry_or_cookie(self):
  provider,fetcher,body,calls=self.provider(412)
  self.assertTrue(provider.can_handle(URL))
  with self.assertRaises(FetchError) as error:provider.resolve(URL,{})
  self.assertEqual(error.exception.http_status,412);self.assertEqual(calls,[URL])
 def test_unknown_rich_structure_is_source_partial_not_discarded(self):
  provider,fetcher,body,calls=self.provider(unknown=True)
  self.assertTrue(provider.can_handle(URL))
  result=provider.resolve(URL,{})
  source=next(c for c in result.candidates if c.candidate_id=='original_page')
  stage=fetcher.fetch(source,provider.locators.resolve(source.locator,binding=provider.locators.binding))
  self.assertEqual(provider.describe_original(result,source,stage)['text']['status'],'partial')
  self.assertIn('retain source',json.dumps(provider.content_plan(result)['unknown_nodes']))
  fetcher.discard(stage)
 def test_inode_replacement_before_opus_clone_is_not_retrusted(self):
  provider,fetcher,body,calls=self.provider();path=fetcher.root;saved=path.with_name(path.name+'-saved')
  path.rename(saved);path.mkdir(mode=0o700);self.addCleanup(shutil.rmtree,saved)
  self.assertTrue(provider.can_handle(URL))
  with self.assertRaises(FetchError):provider.resolve(URL,{})
  self.assertEqual(calls,[])


class NativeCatalogReadPortTests(unittest.TestCase):
 def test_actual_catalog_bytes_and_stage_are_reused_under_host_deadline(self):
  helper=__import__('adapters.link_intake.bilibili_auxiliary',fromlist=['parse_subtitle_catalog'])
  root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup);path=Path(root.name);path.chmod(0o700)
  body=b'{"code":0,"data":{"cid":123,"subtitle":{"subtitles":[]}}}'
  calls=[]
  class Transport:
   def open_with_deadline(self,url,addresses,*,deadline=None):
    calls.append((url,deadline))
    class Response:
     status=200;headers={'content-type':'application/json'}
     def __init__(self):self.pos=0
     def read(self,size):part=body[self.pos:self.pos+size];self.pos+=len(part);return part
     def close(self):pass
    return Response()
   def open(self,url,addresses):return self.open_with_deadline(url,addresses)
  fetcher=SecureFetcher(path,resolver=lambda h,p:('93.184.216.34',),transport=Transport(),deadline=time.monotonic()+30)
  provider=BilibiliProvider(fetcher,EphemeralLocators(HostBinding('s','s','s')))
  self.assertTrue(callable(getattr(provider,'read_subtitle_catalog',None)))
  captured=provider.read_subtitle_catalog(bvid='BV1bK411W797',cid=123)
  self.assertEqual(captured['raw'],body);self.assertEqual(captured['stage'].sha256,hashlib.sha256(body).hexdigest())
  self.assertEqual(captured['plan']['expected_subtitles'],0)
  self.assertEqual(calls[0][1],fetcher.deadline);self.assertEqual(len(calls),1)
  fetcher.discard(captured['stage'])

if __name__=='__main__':unittest.main()

"""Actual secure staging boundary, synthetic transport, no network or decode."""
import hashlib,tempfile,time,unittest
from pathlib import Path
from datetime import datetime,timezone
from types import SimpleNamespace
from adapters.link_intake.fetch import SecureFetcher,FetchError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers.instagram import InstagramProvider
from adapters.link_intake.tests.test_instagram_content import modern,native

class InstagramProviderContentTests(unittest.TestCase):
 def provider(self):
  root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup);path=Path(root.name);path.chmod(0o700)
  body=b'\xef\xbb\xbf'+modern(native());calls=[]
  class Transport:
   def open(self,url,addresses):
    calls.append(url)
    class Response:
     status=200;headers={'content-type':'text/html'}
     def __init__(self):self.pos=0
     def read(self,size):part=body[self.pos:self.pos+size];self.pos+=len(part);return part
     def close(self):pass
    return Response()
  fetcher=SecureFetcher(path,resolver=lambda h,p:('93.184.216.34',),transport=Transport(),deadline=time.monotonic()+30)
  return InstagramProvider(fetcher,EphemeralLocators(HostBinding('synthetic','synthetic','synthetic'))),fetcher,body,calls
 def test_captured_source_is_reused_once_and_caption_binding_is_exact(self):
  provider,fetcher,body,calls=self.provider()
  resolution=provider.resolve('https://www.instagram.com/p/Leaf_1/',{'capture_original':True})
  source=next((c for c in resolution.candidates if c.candidate_id=='original_page'),None)
  self.assertIsNotNone(source,'no caption/source original candidate')
  stage=fetcher.fetch(source,provider.locators.resolve(source.locator,binding=provider.locators.binding))
  self.assertEqual(stage.sha256,hashlib.sha256(body).hexdigest());self.assertEqual(len(calls),1)
  receipt=provider.describe_original(resolution,source,stage)
  self.assertEqual(receipt['source_snapshot_sha256'],stage.sha256)
  self.assertEqual(receipt['text']['status'],'complete')
  hints=provider.describe_candidates(resolution)
  self.assertEqual(hints['item-02-preview']['role'],'cover')
  self.assertEqual(hints['item-01']['asset_id'],'item-01')
  fetcher.discard(stage)
 def test_original_staging_inode_is_bound_when_provider_is_constructed(self):
  provider,fetcher,body,calls=self.provider()
  import shutil
  path=fetcher.root;saved=path.with_name(path.name+'-saved');path.rename(saved);path.mkdir(mode=0o700)
  self.addCleanup(shutil.rmtree,saved)
  with self.assertRaises(FetchError):InstagramProvider(fetcher,provider.locators)


class InstagramDeadlineTests(unittest.TestCase):
 provider=InstagramProviderContentTests.provider
 def test_post_parse_exhausted_budget_cannot_issue_original_candidates(self):
  from unittest.mock import patch
  from adapters.link_intake import instagram_content
  provider,fetcher,body,calls=self.provider();original=instagram_content.parse_original
  def exhausted(*args,**kwargs):
   result=original(*args,**kwargs);fetcher.deadline=time.monotonic()-1;return result
  with patch.object(instagram_content,'parse_original',side_effect=exhausted):
   with self.assertRaises(FetchError):provider.resolve('https://www.instagram.com/p/Leaf_1/',{'capture_original':True})
  self.assertEqual(len(calls),1);self.assertFalse(list(fetcher.root.iterdir()))

if __name__=='__main__':unittest.main()

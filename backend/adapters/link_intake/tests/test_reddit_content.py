"""Self-authored Listing bodies and bounded comment/gallery scope."""
import json
import unittest
from datetime import datetime,timezone
from pathlib import Path
import tempfile
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers import reddit

ID='abc123'
def payload(**values):
    post={'id':ID,'title':'Post','author':'fixture','subreddit':'fixture','subreddit_type':'public',
          'permalink':'/r/fixture/comments/'+ID+'/','selftext':'first\n\nPOST_TAIL_SENTINEL',
          'is_self':True,'is_video':False,**values}
    return [{'kind':'Listing','data':{'children':[{'kind':'t3','data':post}]}},
            {'kind':'Listing','data':{'children':[]}}]
def encoded(value):return json.dumps(value).encode()

class RedditContentTests(unittest.TestCase):
    def api(self,name):
        fn=getattr(reddit,name,None);self.assertTrue(callable(fn),'Missing Reddit content API: '+name);return fn

    def test_full_body_and_more_range_are_kept_without_claiming_full_comments(self):
        data=payload()
        data[1]['data']['children']=[{'kind':'t1','data':{'id':'def456','link_id':'t3_'+ID,'author':'commenter','body':'COMMENT_TAIL_SENTINEL','replies':''}},
                                  {'kind':'more','data':{'id':'more1','count':3,'children':['ghi789','jkl012'],'parent_id':'t3_'+ID}}]
        p=self.api('parse_original')(encoded(data),'t3_'+ID)
        md=self.api('to_markdown')(p)
        self.assertIn('POST_TAIL_SENTINEL',md);self.assertIn('COMMENT_TAIL_SENTINEL',md)
        self.assertEqual(p['comment_scope'],'loaded_snapshot')
        self.assertFalse(p['comments_complete'])
        self.assertEqual(p['observed_comment_ids'],['def456'])
        self.assertEqual(p['more_ranges'][0]['children'],['ghi789','jkl012'])
        self.assertEqual(self.api('original_completeness')(encoded(data),'t3_'+ID)['text']['status'],'partial')

    def test_body_only_can_complete_text_without_all_content_claim(self):
        raw=encoded(payload())
        p=self.api('parse_original')(raw,'t3_'+ID,comment_scope='none')
        self.assertEqual(p['comment_scope'],'none')
        self.assertFalse(p['comments_complete'])
        c=self.api('original_completeness')(raw,'t3_'+ID,comment_scope='none')
        self.assertEqual(c['text']['status'],'complete')
        self.assertEqual(c['requested_scope'],'reddit_post_body_only')

    def test_actual_gallery_slice_keeps_source_order_original_urls_and_missing_position(self):
        raw=encoded(payload(is_self=False,is_gallery=True,gallery_data={'items':[{'media_id':'second'},{'media_id':'first'},{'media_id':'missing'}]},
            media_metadata={'second':{'status':'valid','s':{'u':'https://preview.redd.it/second.png?width=640'}},
                            'first':{'status':'valid','s':{'u':'https://i.redd.it/first.jpg'}}}))
        p=self.api('parse_original')(raw,'t3_'+ID)
        self.assertEqual([a['asset_id'] for a in p['assets']],['gallery_second','gallery_first','gallery_missing'])
        self.assertEqual(p['assets'][0]['url'],'https://i.redd.it/second.png')
        self.assertIsNone(p['assets'][2]['url'])
        c=self.api('original_completeness')(raw,'t3_'+ID)
        self.assertEqual(c['media']['expected'],3)
        self.assertIn('media_source_unresolved',c['missing_reasons'])

    def test_unknown_gallery_or_comment_schema_never_turns_into_empty_complete(self):
        for values in ({'is_self':False,'is_gallery':True,'gallery_data':None},
                       {'is_self':False,'is_gallery':True,'gallery_data':{'items':{'bad':'shape'}}}):
            c=self.api('original_completeness')(encoded(payload(**values)),'t3_'+ID)
            self.assertIn('media',c['required']);self.assertIsNone(c['media']['expected'])
            self.assertIn('gallery_schema_unrecognized',c['missing_reasons'])
        data=payload();data[1]['data']['children']=[{'kind':'future-comment','data':{'body':'unknown'}}]
        c=self.api('original_completeness')(encoded(data),'t3_'+ID)
        self.assertEqual(c['text']['status'],'partial')
        self.assertIn('comment_schema_unrecognized',c['missing_reasons'])

    def test_identity_negative_and_evil_html_are_safe_offline(self):
        raw=encoded(payload(selftext='<script>alert(1)</script> BODY_TAIL'))
        with self.assertRaises(ValueError):self.api('parse_original')(raw,'t3_other')
        p=self.api('parse_original')(raw,'t3_'+ID)
        out=self.api('render_offline')(p,{})
        self.assertNotIn('<script',out['html']);self.assertIn('BODY_TAIL',out['html'])

    def test_inline_images_cannot_be_erased_by_self_post_classification(self):
        raw=encoded(payload(selftext='caption ![picture](https://i.redd.it/one.png)',num_comments=0))
        c=self.api('original_completeness')(raw,'t3_'+ID)
        self.assertIn('media',c['required'])
        self.assertIsNone(c['media']['expected'])
        self.assertIn('inline_media_unverified',c['missing_reasons'])

    def test_listing_capture_transfers_exact_source_without_a_second_fetch(self):
        raw=encoded(payload(num_comments=0));now=datetime(2026,10,13,tzinfo=timezone.utc)
        class Response:
            status=200;headers={'content-type':'application/json'}
            def __init__(self):self.body=raw
            def read(self,n):out,self.body=self.body[:n],self.body[n:];return out
            def close(self):pass
        class Transport:
            def __init__(self):self.calls=[]
            def open(self,url,addresses):self.calls.append(url);return Response()
        class CaptureFetcher(SecureFetcher):
            def bind_capture(self,candidate,url,stage):self.verify(stage);self.capture=(candidate,url,stage)
        with tempfile.TemporaryDirectory() as root:
            t=Transport();f=CaptureFetcher(Path(root),transport=t,resolver=lambda h,p:('93.184.216.34',),clock=lambda:now)
            p=reddit.RedditProvider(fetcher=f,locators=EphemeralLocators(HostBinding('owner','task','selector'),clock=lambda:now),clock=lambda:now)
            r=p.resolve('https://www.reddit.com/r/fixture/comments/'+ID+'/',{'capture_original':True})
            self.assertTrue(hasattr(f,'capture'),'The inspected listing was discarded')
            c,url,stage=f.capture
            self.assertEqual(len(t.calls),1)
            self.assertEqual(p.describe_candidates(r)[c.candidate_id]['role'],'evidence')
            self.assertEqual(p.describe_original(r,c,stage)['source_snapshot_sha256'],stage.sha256)
            f.discard(stage)

if __name__=='__main__':unittest.main()

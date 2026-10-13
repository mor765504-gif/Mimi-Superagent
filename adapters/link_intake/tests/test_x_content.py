"""Synthetic source shapes; no credentials, platform calls or video decoding."""
import json
import unittest
from datetime import datetime,timezone
from pathlib import Path
import tempfile
import time
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers import x

ID='1000000000000000001'
ARTICLE='1000000000000000002'
def encoded(post):return json.dumps(post).encode()
def tweet(**values):
    return {'__typename':'Tweet','id_str':ID,'text':'first\nEND_SENTINEL',
            'created_at':'2026-10-13T00:00:00+00:00','user':{'screen_name':'fixture','protected':False},
            'mediaDetails':[],**values}

class XContentTests(unittest.TestCase):
    def api(self,name):
        fn=getattr(x,name,None);self.assertTrue(callable(fn),'Missing X content API: '+name);return fn

    def test_long_note_text_is_used_without_metadata_title_truncation(self):
        full='paragraph\n'*3000+'LONG_TAIL_SENTINEL'
        raw=encoded(tweet(text='short excerpt',note_tweet={'note_tweet_results':{'result':{'text':full}}}))
        p=self.api('parse_original')(raw,ID)
        md=self.api('to_markdown')(p)
        self.assertIn('LONG_TAIL_SENTINEL',md)
        self.assertGreater(len(md),27000)
        self.assertNotIn('short excerpt',md)
        self.assertEqual(p['status_id'],ID)

    def test_article_renderer_keeps_last_block_and_typed_id(self):
        article={'rest_id':ARTICLE,'title':'Article','content_state':{
            'blocks':[{'key':'a','type':'header-one','text':'Heading','data':{},'inlineStyleRanges':[],'entityRanges':[]},
                      {'key':'b','type':'unstyled','text':'ARTICLE_TAIL_SENTINEL','data':{},'inlineStyleRanges':[],'entityRanges':[]}],
            'entityMap':[]},'media_entities':[]}
        raw=encoded(tweet(article={'article_results':{'result':article}}))
        p=self.api('parse_original')(raw,ID)
        self.assertEqual(p['article']['article_id'],ARTICLE)
        self.assertEqual(p['article']['carrier_status_id'],ID)
        self.assertIn('ARTICLE_TAIL_SENTINEL',self.api('to_markdown')(p))
        self.assertNotIn(ARTICLE,p['status_id'])
        with self.assertRaises(ValueError):self.api('parse_original')(raw,ARTICLE)

    def test_missing_article_blocks_and_reference_quote_do_not_claim_complete(self):
        raw=encoded(tweet(article={'article_results':{'result':{'rest_id':ARTICLE,'title':'Article preview'}}},quoted_tweet_id_str='1000000000000000003'))
        p=self.api('parse_original')(raw,ID)
        self.assertIn('END_SENTINEL',self.api('to_markdown')(p))
        c=self.api('original_completeness')(raw,ID)
        self.assertEqual(c['text']['status'],'partial')
        self.assertIn('article_body_missing',c['missing_reasons'])
        self.assertIn('quote_body_missing',c['missing_reasons'])
        self.assertEqual(p['thread_scope'],'single_post')

    def test_unknown_media_shape_stays_required_with_unknown_count(self):
        raw=encoded(tweet(mediaDetails={'bad':'shape'}))
        c=self.api('original_completeness')(raw,ID)
        self.assertIn('media',c['required'])
        self.assertIsNone(c['media']['expected'])
        self.assertIn('media_schema_unrecognized',c['missing_reasons'])

    def test_absent_media_schema_is_not_known_empty(self):
        post=tweet();del post['mediaDetails']
        c=self.api('original_completeness')(encoded(post),ID)
        self.assertIn('media',c['required'])
        self.assertIsNone(c['media']['expected'])
        self.assertIn('media_schema_missing',c['missing_reasons'])

    def test_quote_long_text_excerpt_cannot_be_promoted_to_full_quote(self):
        raw=encoded(tweet(quoted_tweet={'id_str':'1000000000000000003','text':'QUOTE_EXCERPT',
                                       'note_tweet':{},'mediaDetails':[]}))
        p=self.api('parse_original')(raw,ID)
        self.assertIsNone(p['quote'])
        self.assertIn('quote_body_missing',p['missing_reasons'])
        self.assertNotIn('QUOTE_EXCERPT',self.api('to_markdown')(p))

    def test_renderer_honors_expired_host_deadline(self):
        from adapters.link_intake.x_content import render_article
        article={'content':{'blocks':[],'entityMap':[]},'media_entities':[]}
        with self.assertRaisesRegex(ValueError,'article_renderer_deadline'):
            render_article(article,[],deadline=time.monotonic()-1)

    def test_actual_article_renderer_cannot_release_active_or_remote_user_html(self):
        from lxml import html
        article={'rest_id':ARTICLE,'title':'Article','content_state':{'blocks':[{
            'key':'evil','type':'unstyled','text':'<script>throw 1</script><img src="https://evil.example/a" onerror="throw 2"> ART_SAFE_TAIL',
            'data':{},'inlineStyleRanges':[{'offset':0,'length':10,'style':'Bold'}],'entityRanges':[]}],'entityMap':[]},'media_entities':[]}
        p=self.api('parse_original')(encoded(tweet(article={'article_results':{'result':article}})),ID)
        out=self.api('render_offline')(p,{})
        self.assertNotIn('<script',out['html'])
        tree=html.fromstring(out['html'])
        self.assertEqual(tree.xpath('.//script|.//*[@onerror]'),[])
        self.assertEqual(tree.xpath('.//img/@src'),[])
        self.assertIn('ART_SAFE_TAIL',out['html'])
        self.assertIn('throw 1',tree.text_content())

    def test_evil_html_in_article_or_post_never_executes_or_loads_remote_offline(self):
        raw=encoded(tweet(text='<script>throw 1</script> END_SENTINEL',mediaDetails=[{
            'type':'photo','media_url_https':'https://pbs.twimg.com/media/a.jpg'}]))
        p=self.api('parse_original')(raw,ID)
        out=self.api('render_offline')(p,{'photo_1':'assets/a.jpg'})
        self.assertNotIn('<script',out['html'])
        self.assertIn('END_SENTINEL',out['html'])
        self.assertNotIn('src="https:',out['html'])
        self.assertIn('src="assets/a.jpg"',out['html'])
        with self.assertRaises(ValueError):self.api('render_offline')(p,{'photo_1':'../evil.jpg'})

    def test_oembed_full_paragraphs_from_original_not_the_capped_title(self):
        full='a'*5000+'OEMBED_TAIL_SENTINEL'
        data={'type':'rich','version':'1.0','provider_name':'X','provider_url':'https://x.com',
              'url':'https://x.com/fixture/status/'+ID,'author_url':'https://x.com/fixture','author_name':'Fixture',
              'html':'<blockquote class="twitter-tweet"><p>'+full+'</p><a href="https://x.com/fixture/status/'+ID+'">date</a></blockquote>'}
        raw=encoded(data);p=self.api('parse_original')(raw,ID)
        self.assertIn('OEMBED_TAIL_SENTINEL',self.api('to_markdown')(p))
        self.assertGreater(len(p['text']),5000)
        self.assertEqual(self.api('original_completeness')(raw,ID)['requested_scope'],'single_public_embed_snapshot')

    def test_capture_uses_one_oembed_request_and_transfers_exact_original(self):
        data={'type':'rich','version':'1.0','provider_name':'X','provider_url':'https://x.com',
              'url':'https://x.com/fixture/status/'+ID,'author_url':'https://x.com/fixture','author_name':'Fixture',
              'html':'<blockquote class="twitter-tweet"><p>BODY_TAIL</p><p>SECOND_PARAGRAPH</p><a href="https://x.com/fixture/status/'+ID+'">date</a></blockquote>'}
        raw=encoded(data);now=datetime(2026,10,13,tzinfo=timezone.utc)
        class Response:
            headers={'content-type':'application/json'}
            def __init__(self,good):self.status=200 if good else 400;self.body=raw if good else b''
            def read(self,n):out,self.body=self.body[:n],self.body[n:];return out
            def close(self):pass
        class Transport:
            def __init__(self):self.calls=[]
            def open(self,url,addresses):self.calls.append(url);return Response('publish.x.com' in url)
        class CaptureFetcher(SecureFetcher):
            def bind_capture(self,candidate,url,stage):self.verify(stage);self.capture=(candidate,url,stage)
        with tempfile.TemporaryDirectory() as root:
            t=Transport();f=CaptureFetcher(Path(root),transport=t,resolver=lambda h,p:('93.184.216.34',),clock=lambda:now)
            p=x.XProvider(f,EphemeralLocators(HostBinding('owner','task','selector'),clock=lambda:now),clock=lambda:now)
            r=p.resolve('https://x.com/fixture/status/'+ID,{'capture_original':True})
            self.assertTrue(hasattr(f,'capture'),'The inspected source was discarded')
            self.assertEqual(len(t.calls),1)
            c,url,stage=f.capture
            self.assertEqual(p.describe_candidates(r)[c.candidate_id]['role'],'evidence')
            self.assertEqual(p.describe_original(r,c,stage)['source_snapshot_sha256'],stage.sha256)
            self.assertIsNone(p.validate_original(r,c,stage))
            f.discard(stage)

if __name__=='__main__':unittest.main()

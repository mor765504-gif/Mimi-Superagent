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

def atomic_article(kind,data,media=None):
    return {'rest_id':ARTICLE,'title':'Article','content_state':{'blocks':[{
        'key':'a','type':'atomic','text':' ','data':{},'inlineStyleRanges':[],
        'entityRanges':[{'offset':0,'length':1,'key':0}]}],
        'entityMap':[{'key':'0','value':{'type':kind,'data':data}}]},'media_entities':media or []}

def attached(article):return encoded(tweet(article={'article_results':{'result':article}}))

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

    def test_truncated_native_note_is_partial_and_keeps_acquired_excerpt(self):
        raw=encoded(tweet(note_tweet={'note_tweet_results':{'result':{'text':'NOTE_EXCERPT','isTruncated':True}}}))
        parsed=self.api('parse_original')(raw,ID)
        self.assertIn('NOTE_EXCERPT',self.api('to_markdown')(parsed))
        c=self.api('original_completeness')(raw,ID)
        self.assertEqual(c['text']['status'],'partial');self.assertIsNone(c['text']['expected'])
        self.assertIn('long_text_truncated',c['missing_reasons'])

    def test_empty_native_note_cannot_prove_full_text(self):
        for note in (None,{'note_tweet_results':{'result':{'text':''}}}):
            with self.subTest(note=note):
                raw=encoded(tweet(note_tweet=note))
                c=self.api('original_completeness')(raw,ID)
                self.assertEqual(c['text']['status'],'partial')
                self.assertIn('long_text_source_missing',c['missing_reasons'])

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

    def quote_snapshot(self,parent_id,nested_id,*,fx=False,text='VERIFIED_QUOTE'):
        quoted={'text':text,'mediaDetails':[]}
        if nested_id is not None:quoted['id']=nested_id
        post=tweet(quoted_tweet=quoted)
        if parent_id is not None:post['quoted_tweet_id_str']=parent_id
        if fx:
            post.update(id=ID,url='https://x.com/fixture/status/'+ID,
                        author={'screen_name':'fixture'},is_note_tweet=False)
            quoted.update(url='https://x.com/fixture/status/'+(nested_id or ARTICLE),
                          author={'screen_name':'fixture'},is_note_tweet=False)
            post={'code':200,'tweet':post}
        return encoded(post)

    def test_parent_quote_identity_conflict_keeps_reference_and_partial_snapshot(self):
        for fx in (False,True):
            with self.subTest(fx=fx):
                raw=self.quote_snapshot(ARTICLE,'1000000000000000003',fx=fx,text='WRONG_QUOTE')
                parsed=self.api('parse_original')(raw,ID)
                self.assertEqual(parsed['quote_reference'],ARTICLE)
                self.assertIsNone(parsed['quote'])
                self.assertIn('quote_identity_unverified',parsed['missing_reasons'])
                self.assertIn('quote_body_missing',parsed['missing_reasons'])
                self.assertNotIn('WRONG_QUOTE',self.api('to_markdown')(parsed))
                self.assertNotIn('WRONG_QUOTE',self.api('render_offline')(parsed,{})['html'])
                self.assertEqual(parsed['thread_scope'],'single_post')
                c=self.api('original_completeness')(raw,ID)
                self.assertEqual(c['text'],{'status':'partial','expected':None,'observed':1})

    def test_matching_parent_quote_identity_exports_verified_body(self):
        for fx in (False,True):
            with self.subTest(fx=fx):
                raw=self.quote_snapshot(ARTICLE,ARTICLE,fx=fx)
                parsed=self.api('parse_original')(raw,ID)
                self.assertEqual(parsed['quote_reference'],ARTICLE)
                self.assertEqual(parsed['quote']['status_id'],ARTICLE)
                self.assertIn('VERIFIED_QUOTE',self.api('to_markdown')(parsed))
                self.assertEqual(self.api('original_completeness')(raw,ID)['text'],
                                 {'status':'complete','expected':2,'observed':2})

    def test_missing_quote_id_keeps_truthful_reference_and_coverage(self):
        for fx in (False,True):
            for parent_id,nested_id in ((None,ARTICLE),(ARTICLE,None),(None,None)):
                with self.subTest(fx=fx,parent_id=parent_id,nested_id=nested_id):
                    raw=self.quote_snapshot(parent_id,nested_id,fx=fx)
                    parsed=self.api('parse_original')(raw,ID)
                    self.assertEqual(parsed['quote_reference'],parent_id or nested_id or '')
                    c=self.api('original_completeness')(raw,ID)
                    if nested_id:
                        self.assertEqual(parsed['quote']['status_id'],nested_id)
                        self.assertEqual(c['text'],{'status':'complete','expected':2,'observed':2})
                    else:
                        self.assertIsNone(parsed['quote'])
                        self.assertNotIn('VERIFIED_QUOTE',self.api('to_markdown')(parsed))
                        self.assertEqual(c['text'],{'status':'partial','expected':None,'observed':1})

    def test_renderer_honors_expired_host_deadline(self):
        from adapters.link_intake.x_content import render_article
        article={'content':{'blocks':[],'entityMap':[]},'media_entities':[]}
        with self.assertRaisesRegex(ValueError,'article_renderer_deadline'):
            render_article(article,[],deadline=time.monotonic()-1)

    def test_variant_url_injection_never_becomes_markup_or_a_missing_id(self):
        payload='https://video.twimg.com/v.mp4"></source></video><img src="https://evil.example/a?token=SECRET"><video><source src="'
        media=[{'media_id':'media1','media_info':{'__typename':'ApiVideo','variants':[{'url':payload}]}}]
        raw=attached(atomic_article('MEDIA',{'mediaItems':[{'mediaId':'media1'}]},media))
        p=self.api('parse_original')(raw,ID)
        md=self.api('to_markdown')(p);out=self.api('render_offline')(p,{})
        for result in (md,out['html'],str(out['missing_asset_ids'])):
            self.assertNotIn('evil.example',result);self.assertNotIn('SECRET',result)
            self.assertNotIn('https://video.twimg.com',result)
        self.assertTrue(all('/' not in value and '?' not in value for value in out['missing_asset_ids']))
        self.assertEqual(self.api('original_completeness')(raw,ID)['text']['status'],'partial')

    def test_tweet_entity_id_injection_is_not_rendered_as_html_or_a_link(self):
        payload='1000000000000000003"><img src="https://evil.example/t?token=SECRET"><a href="'
        raw=attached(atomic_article('TWEET',{'tweetId':payload}))
        p=self.api('parse_original')(raw,ID)
        md=self.api('to_markdown')(p);out=self.api('render_offline')(p,{})
        self.assertNotIn('evil.example',md+out['html']+str(out['missing_asset_ids']))
        self.assertNotIn('SECRET',md+out['html']+str(out['missing_asset_ids']))
        self.assertEqual(self.api('original_completeness')(raw,ID)['text']['status'],'partial')

    def test_normal_video_and_tweet_entities_use_safe_known_references(self):
        from lxml import html
        media=[{'media_id':'media1','media_info':{'__typename':'ApiVideo','variants':[{'url':'https://video.twimg.com/clip/video.mp4'}]}}]
        p=self.api('parse_original')(attached(atomic_article('MEDIA',{'mediaItems':[{'mediaId':'media1'}]},media)),ID)
        out=self.api('render_offline')(p,{'article_video_1':'assets/video.mp4'})
        self.assertEqual(html.fromstring(out['html']).xpath('.//video/@src'),['assets/video.mp4'])
        self.assertEqual(out['missing_asset_ids'],[])
        self.assertEqual(self.api('render_offline')(p,{})['missing_asset_ids'],['article_video_1'])
        p=self.api('parse_original')(attached(atomic_article('TWEET',{'tweetId':'1000000000000000003'})),ID)
        md=self.api('to_markdown')(p)
        self.assertIn('https://twitter.com/i/status/1000000000000000003',md)

    def test_video_container_must_not_hide_a_truly_unknown_source_child(self):
        from unittest.mock import patch
        from adapters.link_intake import x_content
        media=[{'media_id':'media1','media_info':{'__typename':'ApiVideo','variants':[{'url':'https://video.twimg.com/clip/video.mp4'}]}}]
        p=self.api('parse_original')(attached(atomic_article('MEDIA',{'mediaItems':[{'mediaId':'media1'}]},media)),ID)
        # Inject malformed renderer output to exercise the real DOM guard.
        malformed='<video controls><source src="article_video_1"><source src="https://evil.example/a?token=SECRET"></video>'
        with patch.object(x_content,'render_article',return_value=malformed):
            out=self.api('render_offline')(p,{'article_video_1':'assets/video.mp4'})
        self.assertEqual(len(out['missing_asset_ids']),1)
        self.assertTrue(out['missing_asset_ids'][0].startswith('unresolved_media_'))
        self.assertNotIn('evil.example',str(out));self.assertNotIn('SECRET',str(out))

    def test_empty_article_unknown_entity_and_missing_key_are_partial(self):
        empty={'rest_id':ARTICLE,'title':'Title only','content_state':{'blocks':[],'entityMap':[]},'media_entities':[]}
        unknown=atomic_article('FUTURE_WIDGET',{'url':'https://evil.example/a?token=SECRET'})
        missing=atomic_article('TWEET',{'tweetId':'1000000000000000003'});missing['content_state']['entityMap']=[]
        for article in (empty,unknown,missing):
            raw=attached(article);c=self.api('original_completeness')(raw,ID)
            self.assertEqual(c['text']['status'],'partial')
            self.assertEqual(c['text']['observed'],1)
            self.assertIsNone(c['text']['expected'])
            self.assertTrue(any(reason.startswith('article_') for reason in c['missing_reasons']))

    def test_truncated_quote_requires_a_complete_note_text(self):
        quoted={'id_str':'1000000000000000003','text':'TRUNCATED_QUOTE','isTruncated':True,'mediaDetails':[]}
        raw=encoded(tweet(quoted_tweet=quoted));p=self.api('parse_original')(raw,ID)
        self.assertIsNone(p['quote']);self.assertNotIn('TRUNCATED_QUOTE',self.api('to_markdown')(p))
        self.assertEqual(self.api('original_completeness')(raw,ID)['text']['status'],'partial')
        quoted['note_tweet']={'note_tweet_results':{'result':{'text':'COMPLETE_QUOTE_TAIL'}}}
        p=self.api('parse_original')(encoded(tweet(quoted_tweet=quoted)),ID)
        self.assertEqual(p['quote']['text'],'COMPLETE_QUOTE_TAIL')
        quoted['note_tweet']['note_tweet_results']['result']['isTruncated']=True
        self.assertIsNone(self.api('parse_original')(encoded(tweet(quoted_tweet=quoted)),ID)['quote'])

    def test_other_nontext_url_sinks_are_projected_or_rejected(self):
        payload='https://video.twimg.com/v.mp4"><img src="https://evil.example/x?token=SECRET">'
        cases=[{'__typename':'ApiVideo','video_info':{'variants':[{'url':payload}]}},
               {'__typename':'ApiVideo','media_url_https':payload},
               {'__typename':'ApiImage','original_img_url':payload}]
        for info in cases:
            media=[{'media_id':'media1','media_info':info}]
            raw=attached(atomic_article('MEDIA',{'mediaItems':[{'mediaId':'media1'}]},media))
            p=self.api('parse_original')(raw,ID)
            combined=self.api('to_markdown')(p)+str(self.api('render_offline')(p,{}))
            self.assertNotIn('evil.example',combined);self.assertNotIn('SECRET',combined)

    def test_unknown_link_entities_and_title_markup_cannot_make_active_nodes(self):
        from lxml import html
        article={'rest_id':ARTICLE,'title':'<img src="https://evil.example/title" onerror="throw 1">',
            'content_state':{'blocks':[{'key':'a','type':'unstyled','text':'LINK_LABEL',
                'inlineStyleRanges':[],'entityRanges':[],
                'data':{'urls':[{'fromIndex':0,'toIndex':10,'text':'javascript:throw(1)'}],
                        'mentions':[{'fromIndex':0,'toIndex':10,'text':'x"><img src="https://evil.example/m?token=SECRET">'}]}}],
                'entityMap':[]},'media_entities':[]}
        raw=attached(article);p=self.api('parse_original')(raw,ID)
        out=self.api('render_offline')(p,{})
        tree=html.fromstring(out['html'])
        self.assertEqual(tree.xpath('.//img|.//script|.//*[@onerror]'),[])
        self.assertNotIn('SECRET',self.api('to_markdown')(p)+str(out['missing_asset_ids']))
        self.assertEqual(self.api('original_completeness')(raw,ID)['text']['status'],'partial')

    def test_normal_image_and_markdown_entities_keep_known_content(self):
        from lxml import html
        media=[{'media_id':'media1','media_info':{'__typename':'ApiImage','original_img_url':'https://pbs.twimg.com/media/image.jpg'}}]
        raw=attached(atomic_article('MEDIA',{'mediaItems':[{'mediaId':'media1'}]},media))
        p=self.api('parse_original')(raw,ID)
        out=self.api('render_offline')(p,{'article_image_1':'assets/image.jpg'})
        self.assertEqual(html.fromstring(out['html']).xpath('.//img/@src'),['assets/image.jpg'])
        self.assertEqual(self.api('original_completeness')(raw,ID)['text']['status'],'complete')
        raw=attached(atomic_article('MARKDOWN',{'markdown':'```python\nprint("CODE_TAIL")\n```'}))
        self.assertIn('CODE_TAIL',self.api('to_markdown')(self.api('parse_original')(raw,ID)))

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

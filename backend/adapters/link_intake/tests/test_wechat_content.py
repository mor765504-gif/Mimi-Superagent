"""Pure parsing and offline rendering; self-authored specimens, no network."""
import hashlib
import unittest
from datetime import datetime,timezone
from pathlib import Path
import tempfile
from adapters.link_intake.providers import wechat
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding

SOURCE = 'synthetic_article'
URL = 'https://mp.weixin.qq.com/s/' + SOURCE

def page(inner):
    return ('<!doctype html><html><head><meta property="og:url" content="'+URL+'"></head>'
            '<body><h1 class="rich_media_title">Title</h1><div id="js_content">'+inner+
            '</div></body></html>').encode()

class WeChatContentTests(unittest.TestCase):
    def api(self, name):
        function = getattr(wechat, name, None)
        self.assertTrue(callable(function), 'Missing content API: '+name)
        return function

    def test_complete_body_keeps_code_list_quote_table_link_and_tail(self):
        raw=page('<p>First <a href="https://example.org/reference">link</a></p>'
                 '<pre><code>  x = 1\n  print(x)</code></pre><ul><li>one</li><li>two</li></ul>'
                 '<blockquote>quoted</blockquote><table><tr><th>A</th><th>B</th></tr>'
                 '<tr><td>left</td><td>right</td></tr></table><p>END_SENTINEL</p>')
        parsed=self.api('parse_original')(raw,SOURCE)
        md=self.api('to_markdown')(parsed)
        for value in ('[link](https://example.org/reference)','x = 1','print(x)','one','two','> quoted','left','right','END_SENTINEL'):
            self.assertIn(value,md)
        self.assertTrue(md.rstrip().endswith('END_SENTINEL'))

    def test_image_positions_survive_without_remote_offline_resources(self):
        raw=page('<p>before</p><img data-src="https://mmbiz.qpic.cn/mmbiz_jpg/a/0?wx_fmt=jpeg">'
                 '<p>middle</p><img data-src="https://mmbiz.qpic.cn/mmbiz_png/b/0?wx_fmt=png">'
                 '<p>END_SENTINEL</p><script>alert(1)</script>')
        parsed=self.api('parse_original')(raw,SOURCE)
        rendered=self.api('render_offline')(parsed,{'image_001':'assets/one.jpg'})
        self.assertIn('src="assets/one.jpg"',rendered['html'])
        self.assertNotIn('src="https:',rendered['html'])
        self.assertNotIn('<script',rendered['html'])
        self.assertEqual(rendered['missing_asset_ids'],['image_002'])
        self.assertLess(rendered['html'].find('assets/one.jpg'),rendered['html'].find('middle'))
        self.assertLess(rendered['html'].find('middle'),rendered['html'].find('image_002'))

    def test_safe_asset_paths_required(self):
        parsed=self.api('parse_original')(page('<img src="https://mmbiz.qpic.cn/mmbiz_png/a/0?wx_fmt=png">'),SOURCE)
        for path in ('https://example.org/a.png','../a.png','/tmp/a.png','assets/../a.png','a\\b.png','a.png?x','data:image/png,1'):
            with self.subTest(path=path),self.assertRaises(ValueError):
                self.api('render_offline')(parsed,{'image_001':path})

    def test_unknown_and_over_budget_images_are_counted_not_truncated(self):
        raw=page(''.join('<img src="https://mmbiz.qpic.cn/mmbiz_jpg/i%d/0">'%i for i in range(70))+'<p>END_SENTINEL</p>')
        parsed=self.api('parse_original')(raw,SOURCE)
        self.assertEqual(len(parsed['assets']),70)
        c=self.api('original_completeness')(raw,SOURCE)
        self.assertEqual(c['media']['expected'],70)
        self.assertEqual(c['media']['observed'],None)
        self.assertEqual(c['media']['status'],'partial')
        self.assertEqual(c['source_snapshot_sha256'],hashlib.sha256(raw).hexdigest())

    def test_embedded_media_not_falsely_complete_and_shell_refused(self):
        raw=page('<p>text</p><iframe src="https://v.qq.com/iframe/player.html?vid=test"></iframe>')
        c=self.api('original_completeness')(raw,SOURCE)
        self.assertEqual(c['required'],['text','media'])
        self.assertEqual(c['text']['status'],'complete')
        self.assertEqual(c['media']['status'],'partial')
        self.assertIn('embedded_media_unresolved',c['missing_reasons'])
        with self.assertRaises(ValueError):self.api('parse_original')(page(''),SOURCE)

    def test_nested_title_optional_paragraph_closure_and_hidden_markup(self):
        raw=page('<p>first<p>END_SENTINEL').replace(b'Title</h1>',b'Title <span>Part Two</span></h1>')
        parsed=self.api('parse_original')(raw,SOURCE)
        self.assertEqual(parsed['title'],'Title Part Two')
        self.assertIn('END_SENTINEL',self.api('to_markdown')(parsed))
        for raw in (page('body').replace(b'<body>',b'<body><body>'),page('body')[:-7]):
            with self.assertRaises(ValueError):self.api('parse_original')(raw,SOURCE)

    def test_merged_table_cells_keep_their_structure_in_markdown(self):
        raw=page('<table><tr><td rowspan="2">merged</td><td>A</td></tr><tr><td>B</td></tr></table><p>END_SENTINEL</p>')
        md=self.api('to_markdown')(self.api('parse_original')(raw,SOURCE))
        self.assertIn('rowspan="2"',md)
        self.assertIn('<table>',md)
        self.assertTrue(md.rstrip().endswith('END_SENTINEL'))

    def test_lxml_depth_recovery_cannot_turn_truncated_text_into_complete(self):
        deep=page('LEAD'+('<section>'*254)+'INNER_SENTINEL'+('</section>'*254)+'TAIL_SENTINEL')
        with self.assertRaisesRegex(ValueError,'wechat_parser_resource_limit'):
            self.api('parse_original')(deep,SOURCE)
        with self.assertRaises(ValueError):self.api('original_completeness')(deep,SOURCE)
        ordinary=page('LEAD'+('<section>'*20)+'INNER_SENTINEL'+('</section>'*20)+'TAIL_SENTINEL')
        markdown=self.api('to_markdown')(self.api('parse_original')(ordinary,SOURCE))
        self.assertIn('INNER_SENTINEL',markdown)
        self.assertIn('TAIL_SENTINEL',markdown)
        optional=page('<ul><li>one<li>two</ul><p>before<p>TAIL_SENTINEL')
        self.assertIn('TAIL_SENTINEL',self.api('to_markdown')(self.api('parse_original')(optional,SOURCE)))

    def test_capture_retains_exact_html_and_more_than_32_candidates(self):
        raw=page(''.join('<img src="https://mmbiz.qpic.cn/mmbiz_png/i%d/0?wx_fmt=png">'%i for i in range(40))+'<p>END_SENTINEL</p>')
        now=datetime(2026,10,13,tzinfo=timezone.utc)
        class Response:
            status=200;headers={'content-type':'text/html'}
            def __init__(self):self.body=raw
            def read(self,n):out,self.body=self.body[:n],self.body[n:];return out
            def close(self):pass
        class Transport:
            def __init__(self):self.calls=[]
            def open(self,url,addresses):self.calls.append(url);return Response()
        class CaptureFetcher(SecureFetcher):
            def bind_capture(self,candidate,url,stage):self.verify(stage);self.capture=(candidate,url,stage)
        with tempfile.TemporaryDirectory() as root:
            transport=Transport();fetcher=CaptureFetcher(Path(root),transport=transport,resolver=lambda h,p:('93.184.216.34',),clock=lambda:now)
            provider=wechat.WeChatProvider(fetcher,EphemeralLocators(HostBinding('synthetic-owner','synthetic-task','current-selector'),clock=lambda:now),clock=lambda:now)
            result=provider.resolve(URL,{'capture_original':True})
            self.assertEqual(len(result.candidates),41)
            self.assertTrue(hasattr(fetcher,'capture'),'resolve discarded the requested original capture')
            candidate,url,stage=fetcher.capture
            self.assertEqual(stage.sha256,hashlib.sha256(raw).hexdigest())
            self.assertEqual(transport.calls,[URL])
            self.assertEqual(provider.describe_candidates(result)['article']['role'],'evidence')
            self.assertEqual(provider.describe_original(result,candidate,stage)['media']['expected'],40)
            fetcher.discard(stage)

if __name__=='__main__':unittest.main()

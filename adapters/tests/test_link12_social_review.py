"""Real extractor identity shapes and trusted comment scope; no external call."""
import io,json,zipfile,unittest
from unittest.mock import patch
from adapters.tests.test_link12_social_host import Backend,SourceTransport,decoder,ID
from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.tests.test_reddit_content import payload,encoded
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
from adapters.link_intake.media_backend import clean_metadata

class SocialIdentityTests(unittest.TestCase):
    def test_platform_post_and_media_identity_are_separate_and_bound(self):
        from adapters.link_intake.media_backend import bound_source_identity
        cases=[('x',ID,'https://x.com/fixture/status/'+ID,dict(extractor_key='Twitter',id='643211948184596480',display_id=ID,webpage_url='https://x.com/fixture/status/'+ID)),
               ('reddit','t3_6rrwyj','https://www.reddit.com/r/videos/comments/6rrwyj/title/',dict(extractor_key='Reddit',id='zv89llsvexdz',display_id='6rrwyj',webpage_url='https://www.reddit.com/r/videos/comments/6rrwyj/title/'))]
        for source,sid,url,info in cases:
            metadata=clean_metadata(info,url)
            identity=bound_source_identity(metadata,source,sid,url)
            self.assertEqual(identity['source_post_id'],sid);self.assertEqual(identity['media_id'],info['id'])
            for altered in (dict(info,display_id='999' if source=='x' else 'other'),dict(info,webpage_url='https://x.com/quote/status/999' if source=='x' else 'https://www.reddit.com/r/x/comments/other/title/'),{k:v for k,v in info.items() if k!='display_id'}):
                with self.assertRaises(ValueError):bound_source_identity(clean_metadata(altered,url),source,sid,url)
            with self.assertRaises(ValueError):bound_source_identity(metadata,source,sid,url,expected_media_id='wrong-media')

class RedditScopeTests(_IntakeHarness):
    def test_host_none_is_body_only_in_markdown_canonical_zip_and_receipt(self):
        data=payload();data[1]['data']['children']=[{'kind':'t1','data':{'id':'def456','link_id':'t3_abc123','author':'c','body':'SHOULD_NOT_ARCHIVE_COMMENT','replies':''}}, {'kind':'more','data':{'id':'more','children':['ghi789'],'count':1,'parent_id':'t3_abc123'}}]
        class Wire(Transport):
            def open(self,url,addresses):self.calls.append((url,addresses));return Response(encoded(data),headers={'content-type':'application/json'})
        for scope in ('none','loaded_snapshot'):
            out,payloads,_,_=self.exercise(b'unused',url='https://www.reddit.com/r/fixture/comments/abc123/',transport=Wire(),social_context={'reddit_comment_scope':scope})
            md=payloads['text/markdown'].decode()
            canonical=next(json.loads(v) for k,v in self.payload_by_filename.items() if k.endswith('-canonical.json'))
            self.assertEqual(canonical['comment_scope'],scope)
            if scope=='none':
                self.assertNotIn('SHOULD_NOT_ARCHIVE_COMMENT',md)
                self.assertEqual(out['completeness']['requested_scope'],'reddit_post_body_only')
                for k,v in self.payload_by_filename.items():
                    if k.endswith('.zip'):
                        with zipfile.ZipFile(io.BytesIO(v)) as archive:self.assertNotIn('SHOULD_NOT_ARCHIVE_COMMENT',archive.read('index.html').decode())
            else:
                self.assertIn('SHOULD_NOT_ARCHIVE_COMMENT',md)
                self.assertEqual(out['status'],'partial');self.assertEqual(out['completeness']['text']['status'],'partial')

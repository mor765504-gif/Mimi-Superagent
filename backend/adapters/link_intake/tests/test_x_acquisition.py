"""Bounded source acquisition; tiny synthetic envelopes, no live platform calls."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from datetime import datetime, timezone
from dataclasses import replace
from unittest.mock import patch
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.providers.x import XProvider, _oembed_url
from adapters.link_intake.service import ProviderRegistry
from adapters.link_intake.x_content import parse_original, original_completeness, to_markdown

ID='1000000000000000001'
OTHER='1000000000000000002'
NOW=datetime(2026,10,13,tzinfo=timezone.utc)
FX='https://api.fxtwitter.com/status/'+ID

def post(**kw):
    return dict(id=ID,url='https://x.com/fixture/status/'+ID,text='START\nNOTE_TAIL',
                author={'screen_name':'fixture'},media={},is_note_tweet=False,**kw)
def raw(p=None,**kw):return json.dumps(dict(code=200,message='OK',tweet=p or post(),**kw)).encode()
def embed():
    return json.dumps(dict(type='rich',version='1.0',provider_name='X',provider_url='https://x.com',
        url='https://x.com/fixture/status/'+ID,author_url='https://x.com/fixture',
        html='<blockquote class="twitter-tweet"><p>EXCERPT…</p><a href="https://x.com/fixture/status/'+ID+'">date</a></blockquote>')).encode()

class Response:
    def __init__(self,status=200,body=b'',location=None):
        self.status=status;self.body=body;self.headers={'content-type':'application/json'}
        if location:self.headers['location']=location
    def read(self,n):b,self.body=self.body[:n],self.body[n:];return b
    def close(self):pass
class Transport:
    def __init__(self,responses):self.responses=list(responses);self.calls=[];self.deadlines=[]
    def open_with_deadline(self,url,addresses,*,deadline):
        self.deadlines.append(deadline);return self.open(url,addresses)
    def open(self,url,addresses):
        self.calls.append(url)
        if not self.responses:raise AssertionError('unexpected duplicate source request')
        return self.responses.pop(0)

class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
    def provider(self,responses,deadline=None):
        t=Transport(responses);f=SecureFetcher(Path(self.tmp.name),transport=t,
            resolver=lambda h,p:('93.184.216.34',),clock=lambda:NOW,deadline=deadline)
        p=XProvider(f,EphemeralLocators(HostBinding('owner','task','selector'),clock=lambda:NOW),clock=lambda:NOW)
        self.addCleanup(f.discard_captures);return p,f,t
    def resolve(self,p):return p.resolve('https://x.com/fixture/status/'+ID,{'capture_original':True,'x_content_source':'fxembed'})
    def test_fx_exact_raw_stage_one_request_and_opaque_locator(self):
        b=raw();p,f,t=self.provider([Response(body=b)])
        r=self.resolve(p);c=r.candidates[0];stage=f.fetch(c,FX)
        self.assertEqual(t.calls,[FX]);self.assertEqual(c.candidate_id,'original_fxembed')
        self.assertEqual(stage.sha256,hashlib.sha256(b).hexdigest())
        self.assertEqual((Path(self.tmp.name)/stage.name).read_bytes(),b)
        self.assertIsNone(p.validate_original(r,c,stage))
        self.assertNotIn('api.fxtwitter',c.locator)
        self.assertEqual(p.describe_original(r,c,stage)['text']['status'],'complete');f.discard(stage)
    def test_same_id_redirect_retains_exact_source_and_deadline(self):
        end=time.monotonic()+30
        target='https://api.fxtwitter.com/fixture/status/'+ID
        p,f,t=self.provider([Response(302,location=target),Response(body=raw())],deadline=end)
        r=self.resolve(p);self.assertEqual(r.source_id,ID);self.assertEqual(t.calls,[FX,target]);self.assertEqual(t.deadlines,[end,end])
    def test_wrong_id_redirect_refused_before_second_network_call(self):
        p,f,t=self.provider([Response(302,location='https://api.fxtwitter.com/status/'+OTHER)])
        with self.assertRaisesRegex(FetchError,'page_target_refused'):self.resolve(p)
        self.assertEqual(t.calls,[FX]);self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
    def test_duplicate_query_or_untrusted_host_redirect_refused(self):
        for target in (FX+'?token=SECRET',FX.replace('api.fxtwitter.com','evil.example')):
            p,f,t=self.provider([Response(302,location=target)])
            with self.assertRaisesRegex(FetchError,'page_target_refused'):self.resolve(p)
            self.assertEqual(len(t.calls),1)
    def test_api_200_error_is_never_success_or_fallback(self):
        for b in (json.dumps({'code':404,'tweet':post()}).encode(),raw(error='SECRET'),json.dumps({'code':200,'tweet':None}).encode(),embed()):
            p,f,t=self.provider([Response(body=b)])
            with self.assertRaises(ProviderResolutionError):self.resolve(p)
            self.assertEqual(len(t.calls),1)
    def test_wrong_post_payload_cannot_be_substituted_from_quote(self):
        wrong=post();wrong['id']=OTHER;wrong['quote']=post()
        p,f,t=self.provider([Response(body=raw(wrong))])
        with self.assertRaises(ProviderResolutionError):self.resolve(p)
        self.assertEqual(len(t.calls),1)
    def test_400_or_404_permits_one_official_fallback_with_unknown_whole_post(self):
        for status in (400,404):
            p,f,t=self.provider([Response(status),Response(body=embed())]);r=self.resolve(p)
            self.assertEqual(len(t.calls),2);self.assertEqual(r.candidates[0].candidate_id,'original_oembed')
            stage=f.fetch(r.candidates[0],t.calls[-1]);c=p.describe_original(r,r.candidates[0],stage)
            self.assertEqual(c['text']['status'],'partial');self.assertIsNone(c['text']['expected']);f.discard(stage)
    def test_403_429_and_challenge_do_not_retry_or_fallback(self):
        for status,body in ((403,b'challenge'),(429,b''),(200,b'<html>challenge</html>')):
            p,f,t=self.provider([Response(status,body)])
            with self.assertRaises((FetchError,ProviderResolutionError)):self.resolve(p)
            self.assertEqual(len(t.calls),1)
    def test_expired_deadline_prevents_every_network_request(self):
        p,f,t=self.provider([Response(body=raw())],deadline=time.monotonic()-1)
        with self.assertRaisesRegex(FetchError,'request_deadline'):self.resolve(p)
        self.assertEqual(t.calls,[])
    def test_partial_article_is_kept_without_duplicate_source_or_fallback(self):
        value=post();value['article']={'id':OTHER,'title':'Only preview'}
        p,f,t=self.provider([Response(body=raw(value))]);r=self.resolve(p)
        stage=f.fetch(r.candidates[0],FX)
        self.assertEqual(p.describe_original(r,r.candidates[0],stage)['text']['status'],'partial')
        self.assertEqual(t.calls,[FX]);f.discard(stage)
    def test_media_query_url_never_leaks_into_resolution_or_derived_markdown(self):
        value=post();value['media']={'photos':[{'url':'https://pbs.twimg.com/media/photo.jpg?token=SECRET'}]}
        p,f,t=self.provider([Response(body=raw(value))]);r=self.resolve(p)
        self.assertNotIn('SECRET',str(r.to_dict()))
        self.assertNotIn('SECRET',to_markdown(parse_original(raw(value),ID)))
    def test_tampered_bound_stage_is_refused(self):
        p,f,t=self.provider([Response(body=raw())]);r=self.resolve(p)
        stage=next(iter(f._captures.values()))[2];(Path(self.tmp.name)/stage.name).write_bytes(b'changed')
        with self.assertRaises(FetchError):p.validate_original(r,r.candidates[0],stage)
        # The registry sanitizes leaf errors; the host's independent stage check
        # still detects corruption, irrespective of the semantic error category.
        registry=ProviderRegistry({'x':p})
        with self.assertRaises(ProviderResolutionError):registry.validate_original(r,r.candidates[0],stage)
        with self.assertRaisesRegex(FetchError,'staged_file_changed'):f.verify(stage)
        self.assertEqual(t.calls,[FX])
    def test_acquisition_stage_integrity_error_keeps_fetch_contract(self):
        p,f,t=self.provider([Response(body=raw())])
        with patch.object(p,'_stage_json',side_effect=FetchError('staged_file_changed')):
            with self.assertRaisesRegex(FetchError,'staged_file_changed'):self.resolve(p)
        self.assertEqual(t.calls,[FX]);self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
    def test_original_effective_url_is_bound_to_fx_id_and_endpoint(self):
        p,f,t=self.provider([Response(body=raw())]);r=self.resolve(p)
        stage=f.fetch(r.candidates[0],FX);self.addCleanup(f.discard,stage)
        for target in (FX.replace(ID,OTHER),FX+'?token=SECRET','https://evil.example/status/'+ID):
            with self.subTest(target=target):
                changed=replace(stage,effective_url=target)
                with self.assertRaises((FetchError,ProviderResolutionError)):p.validate_original(r,r.candidates[0],changed)
                with self.assertRaises((FetchError,ProviderResolutionError)):p.describe_original(r,r.candidates[0],changed)
        self.assertEqual(t.calls,[FX])

    def test_default_oembed_no_redirect_binds_stage_and_registry(self):
        b=embed();p,f,t=self.provider([Response(body=b)])
        r=p.resolve('https://x.com/fixture/status/'+ID,{'capture_original':True})
        c=r.candidates[0];stage=f.fetch(c,_oembed_url(ID));self.addCleanup(f.discard,stage)
        self.assertEqual(c.candidate_id,'original_oembed')
        self.assertEqual(stage.effective_url,_oembed_url(ID))
        self.assertEqual(stage.sha256,hashlib.sha256(b).hexdigest())
        self.assertEqual((Path(self.tmp.name)/stage.name).read_bytes(),b)
        self.assertIsNone(p.validate_original(r,c,stage))
        self.assertIsNone(ProviderRegistry({'x':p}).validate_original(r,c,stage))
        description=p.describe_original(r,c,stage)
        self.assertEqual(description['source_snapshot_sha256'],stage.sha256)
        self.assertEqual(description['text']['status'],'partial')
        self.assertEqual(t.calls,[_oembed_url(ID)])

    def test_oembed_valid_effective_endpoints_preserve_stage_and_partial_coverage(self):
        target=_oembed_url(ID).replace('publish.x.com','publish.twitter.com')
        p,f,t=self.provider([Response(404),Response(302,location=target),Response(body=embed())])
        r=self.resolve(p);c=r.candidates[0];stage=f.fetch(c,target);self.addCleanup(f.discard,stage)
        self.assertEqual(stage.effective_url,target)
        for endpoint in (_oembed_url(ID),target):
            with self.subTest(endpoint=endpoint):
                changed=replace(stage,effective_url=endpoint)
                self.assertIsNone(p.validate_original(r,c,changed))
                self.assertIsNone(ProviderRegistry({'x':p}).validate_original(r,c,changed))
                self.assertEqual(p.describe_original(r,c,changed)['text']['status'],'partial')
        self.assertEqual(t.calls,[FX,_oembed_url(ID),target])

    def test_oembed_invalid_effective_endpoints_refuse_original_and_registry(self):
        p,f,t=self.provider([Response(404),Response(body=embed())]);r=self.resolve(p)
        c=r.candidates[0];stage=f.fetch(c,_oembed_url(ID));self.addCleanup(f.discard,stage)
        for target in ('https://evil.example/oembed',_oembed_url(OTHER),
                       _oembed_url(ID).replace('/oembed?','/other?'),
                       _oembed_url(ID).replace('https:','http:'),None):
            with self.subTest(target=target):
                changed=replace(stage,effective_url=target)
                for method in (p.validate_original,p.describe_original):
                    with self.subTest(method=method.__name__):
                        with self.assertRaisesRegex(FetchError,'page_target_refused'):method(r,c,changed)
                with self.subTest(method='registry.validate_original'):
                    with self.assertRaises(ProviderResolutionError) as raised:
                        ProviderRegistry({'x':p}).validate_original(r,c,changed)
                    self.assertEqual(raised.exception.reason,'unavailable')
        self.assertEqual(t.calls,[FX,_oembed_url(ID)])

    def test_oembed_original_integrity_errors_keep_fetch_contract(self):
        p,f,t=self.provider([Response(404),Response(body=embed())]);r=self.resolve(p)
        c=r.candidates[0];stage=f.fetch(c,_oembed_url(ID));self.addCleanup(f.discard,stage)
        changed=replace(stage,sha256='0'*64)
        for method in (p.validate_original,p.describe_original):
            with self.assertRaisesRegex(FetchError,'staged_file_changed'):method(r,c,changed)
        with self.assertRaises(ProviderResolutionError) as raised:
            ProviderRegistry({'x':p}).validate_original(r,c,changed)
        self.assertEqual(raised.exception.reason,'unavailable')
        self.assertEqual(t.calls,[FX,_oembed_url(ID)])
    def test_fallback_failure_terminates_without_third_request(self):
        for response in (Response(404),Response(429),Response(body=raw()),Response(body=b'challenge')):
            p,f,t=self.provider([Response(404),response])
            with self.assertRaises((FetchError,ProviderResolutionError)):self.resolve(p)
            self.assertEqual(len(t.calls),2);self.assertFalse(f._captures)
    def test_private_dns_on_first_or_redirect_hop_never_opens_target(self):
        for first in (True,False):
            p,f,t=self.provider([Response(302,location='https://api.fxtwitter.com/fixture/status/'+ID)])
            calls=[]
            def resolver(h,port):
                calls.append(h);return ('127.0.0.1',) if first or len(calls)>1 else ('93.184.216.34',)
            f.resolver=resolver
            with self.assertRaisesRegex(FetchError,'unsafe_address'):self.resolve(p)
            self.assertEqual(t.calls,[] if first else [FX]);self.assertFalse(f._captures)
    def test_byte_and_redirect_budgets_are_inherited_and_cleaned(self):
        for budget in ('bytes','redirects'):
            p,f,t=self.provider([Response(body=raw())] if budget=='bytes' else [Response(302,location=FX)])
            if budget=='bytes':f.max_bytes=16
            else:f.max_redirects=0
            with self.assertRaisesRegex(FetchError,'size_limit' if budget=='bytes' else 'redirect_limit'):self.resolve(p)
            self.assertEqual(t.calls,[FX]);self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
    def test_deadline_after_not_found_prevents_fallback_open(self):
        p,f,t=self.provider([Response(404)],deadline=time.monotonic()+30)
        def expired_fallback(source_id):
            f.deadline=time.monotonic()-1
            return _oembed_url(source_id)
        with patch('adapters.link_intake.providers.x._oembed_url',side_effect=expired_fallback):
            with self.assertRaisesRegex(FetchError,'request_deadline'):self.resolve(p)
        self.assertEqual(t.calls,[FX]);self.assertFalse(f._captures)
    def test_duplicate_envelope_keys_are_not_success_or_fallback(self):
        b=raw().replace(b'"code": 200',b'"code": 404, "code": 200')
        p,f,t=self.provider([Response(body=b)])
        with self.assertRaises(ProviderResolutionError):self.resolve(p)
        self.assertEqual(t.calls,[FX]);self.assertFalse(f._captures)

class CompletenessTests(unittest.TestCase):
    def test_fx_empty_media_object_is_verified_empty_not_unknown(self):
        c=original_completeness(raw(),ID);self.assertNotIn('media',c['required']);self.assertNotIn('media_schema_missing',c['missing_reasons'])
    def test_fx_note_uses_full_text_and_retains_tail(self):
        p=post();p.update(text='EXCERPT',is_note_tweet=True,raw_text={'text':'PARAGRAPH\n'*1000+'FULL_NOTE_TAIL','facets':[]})
        b=raw(p);self.assertIn('FULL_NOTE_TAIL',to_markdown(parse_original(b,ID)))
        self.assertEqual(original_completeness(b,ID)['text']['status'],'complete')
    def test_fx_missing_note_evidence_is_partial(self):
        p=post();p.update(is_note_tweet=True,text='EXCERPT')
        c=original_completeness(raw(p),ID);self.assertEqual(c['text']['status'],'partial');self.assertIn('long_text_source_missing',c['missing_reasons'])
    def test_missing_article_content_keeps_partial_lower_bound_without_fallback(self):
        p=post();p['article']={'id':OTHER,'title':'Preview'};c=original_completeness(raw(p),ID)
        self.assertEqual(c['text']['observed'],1);self.assertIsNone(c['text']['expected']);self.assertEqual(c['text']['status'],'partial')
    def test_missing_fx_media_field_stays_unknown(self):
        p=post();del p['media'];c=original_completeness(raw(p),ID)
        self.assertIn('media',c['required']);self.assertIsNone(c['media']['expected'])
    def test_fx_note_marked_truncated_is_partial(self):
        p=post();p.update(is_note_tweet=True,raw_text={'text':'EXCERPT','isTruncated':True})
        self.assertEqual(original_completeness(raw(p),ID)['text']['status'],'partial')
    def test_fx_quote_missing_note_body_is_not_promoted(self):
        p=post();q=post();q.update(id=OTHER,url='https://x.com/fixture/status/'+OTHER,is_note_tweet=True,text='QUOTE_EXCERPT')
        p['quote']=q;parsed=parse_original(raw(p),ID)
        self.assertIsNone(parsed['quote']);self.assertNotIn('QUOTE_EXCERPT',to_markdown(parsed))
    def test_fx_canonical_url_wrong_id_rejected(self):
        p=post();p['url']='https://x.com/fixture/status/'+OTHER
        with self.assertRaises(ValueError):parse_original(raw(p),ID)
    def test_fx_conflicting_id_alias_is_rejected(self):
        p=post();p.update(id=OTHER,id_str=ID)
        with self.assertRaises(ValueError):parse_original(raw(p),ID)
    def test_fx_quote_note_uses_verified_full_tail_and_rejects_truncation(self):
        for truncated in (False,True):
            p=post();q=post();q.update(id=OTHER,url='https://x.com/fixture/status/'+OTHER,is_note_tweet=True,
                text='QUOTE_EXCERPT',raw_text={'text':'QUOTE_FULL_TAIL','isTruncated':truncated})
            p['quote']=q;parsed=parse_original(raw(p),ID)
            if truncated:
                self.assertIsNone(parsed['quote']);self.assertEqual(original_completeness(raw(p),ID)['text']['status'],'partial')
            else:self.assertEqual(parsed['quote']['text'],'QUOTE_FULL_TAIL')
    def test_fx_quote_identity_conflict_is_reference_only(self):
        p=post();q=post();q.update(id=OTHER);p['quote']=q
        parsed=parse_original(raw(p),ID)
        self.assertIsNone(parsed['quote']);self.assertEqual(original_completeness(raw(p),ID)['text']['status'],'partial')
    def test_fx_quote_unavailable_or_empty_body_is_reference_only(self):
        for changes in ({'error':'unavailable'},{'author':{'screen_name':'fixture','protected':True}},
                        {'__typename':'TweetTombstone'},{'text':'   '}):
            with self.subTest(changes=changes):
                p=post();q=post();q.update(id=OTHER,url='https://x.com/fixture/status/'+OTHER,**changes);p['quote']=q
                parsed=parse_original(raw(p),ID)
                self.assertIsNone(parsed['quote']);self.assertEqual(original_completeness(raw(p),ID)['text']['status'],'partial')
    def test_oembed_is_always_unknown_full_post_even_without_visible_ellipsis(self):
        c=original_completeness(embed(),ID);self.assertEqual(c['text']['status'],'partial')
        self.assertEqual(c['requested_scope'],'single_public_embed_snapshot');self.assertIn('source_text_completeness_unverified',c['missing_reasons'])

if __name__=='__main__':unittest.main()

"""Actual shell projection plus explicitly synthetic backend/guest boundaries."""
import importlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from urllib.parse import quote,parse_qs,urlsplit

FIXTURES=Path(__file__).parent/'fixtures'/'douyin'

class DouyinBackendTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.douyin_backend'),
                             'public-page-first backend missing')
        return importlib.import_module('adapters.link_intake.douyin_backend')

    def test_actual_public_render_shell_has_identity_hint_but_no_detail(self):
        media=self.module();body=(FIXTURES/'public-shell-20261013.html').read_bytes()
        result=media.inspect_page(body,'7624879255386331109')
        self.assertEqual(result.source_id,'7624879255386331109')
        self.assertIsNone(result.detail)
        self.assertEqual(result.reason,'page_missing_detail')

    def test_render_identity_mismatch_never_issues_payload(self):
        media=self.module();body=(FIXTURES/'public-shell-20261013.html').read_bytes()
        with self.assertRaisesRegex(media.DouyinError,'source_id_mismatch'):
            media.inspect_page(body,'123')

    def test_render_native_detail_reuses_already_present_same_snapshot(self):
        media=self.module();payload=json.loads((FIXTURES/'public.json').read_text())
        body=('<script id="RENDER_DATA">'+quote(json.dumps({'app':{'pathname':'/video/6961737553342991651',
                   'detail':payload}}))+'</script>').encode()
        result=media.inspect_page(body,'6961737553342991651')
        self.assertEqual(result.detail['aweme_id'],'6961737553342991651')
        self.assertIsNone(result.reason)

    def test_missing_private_status_is_unknown_not_public(self):
        media=self.module();payload=json.loads((FIXTURES/'public.json').read_text());del payload['aweme_detail']['status']['private_status']
        with self.assertRaisesRegex(media.DouyinError,'access_unknown'):
            media.confirm_public_detail(payload,'6961737553342991651')

    def test_note_path_with_native_images_is_confirmed_without_guessing_urls(self):
        media=self.module();payload=json.loads((FIXTURES/'public.json').read_text())
        payload['aweme_detail']['images']=[{'url_list':['https://public.example.test/original.png']}]
        body=('<script id="RENDER_DATA">'+quote(json.dumps({'app':{
            'pathname':'/note/6961737553342991651','detail':payload}}))+'</script>').encode()
        result=media.inspect_page(body,'6961737553342991651')
        self.assertEqual(len(result.detail['images']),1)

    def test_unconfirmed_visibility_or_partial_access_is_not_public(self):
        media=self.module()
        for field,value in [('is_private',None),('part_see',1)]:
            with self.subTest(field=field):
                payload=json.loads((FIXTURES/'public.json').read_text())
                payload['aweme_detail']['status'][field]=value
                with self.assertRaisesRegex(media.DouyinError,'access_unknown'):
                    media.confirm_public_detail(payload,'6961737553342991651')

class GuestJarTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.douyin_backend'))
        return importlib.import_module('adapters.link_intake.douyin_backend')

    def response(self,headers,status=200):
        return SimpleNamespace(status=status,response=SimpleNamespace(getheaders=lambda:headers))

    def test_actual_header_list_observer_allows_only_valid_same_origin_guest(self):
        media=self.module();guest=media.DouyinGuest()
        response=self.response([('Set-Cookie','ttwid=synthetic; Domain=.douyin.com; Path=/; Secure'),
          ('Set-Cookie','UIFID_TEMP=synthetic-visitor; Domain=.douyin.com; Path=/; Secure'),
          ('Set-Cookie','sessionid=must-not-import; Domain=.douyin.com; Path=/; Secure'),
          ('Set-Cookie','s_v_web_id=bad; Domain=evil.test; Path=/; Secure')])
        guest.observe('https://www.douyin.com/video/123',response)
        self.assertEqual(guest.presence(),['UIFID_TEMP','ttwid'])
        headers=guest.request_headers('https://www.douyin.com/aweme/v1/web/aweme/detail/')
        self.assertIn('Cookie',headers);self.assertNotIn('sessionid',headers['Cookie'])
        for url in ('http://www.douyin.com/','https://v.douyin.com/','https://www.douyin.com:8443/',
                    'https://cdn.douyinvod.com/video','https://www.douyin.com.evil.test/'):
            self.assertEqual(guest.request_headers(url),{})
        self.assertNotIn('synthetic',repr(guest));guest.clear();self.assertEqual(guest.presence(),[])

    def test_insecure_wrong_path_expired_or_refused_cookie_is_not_used(self):
        media=self.module();guest=media.DouyinGuest()
        guest.observe('https://www.douyin.com/video/123',self.response([
          ('Set-Cookie','UIFID_TEMP=insecure; Domain=.douyin.com; Path=/'),
          ('Set-Cookie','ttwid=expired; Domain=.douyin.com; Path=/; Secure; Max-Age=0'),
          ('Set-Cookie','s_v_web_id=path-only; Domain=.douyin.com; Path=/video/; Secure')]))
        self.assertEqual(guest.cookie_values_for('https://www.douyin.com/aweme/v1/web/aweme/detail/'),{})
        guest.observe('https://www.douyin.com/',self.response([
          ('Set-Cookie','UIFID_TEMP=refused; Domain=.douyin.com; Path=/; Secure')],403))
        self.assertNotIn('UIFID_TEMP',guest.presence())

    def set_cookie(self,guest,*headers):
        guest.observe('https://www.douyin.com/video/123',self.response([('Set-Cookie',h) for h in headers]))

    def test_empty_expiry_removes_an_existing_root_cookie(self):
        media=self.module()
        for expiry in ('Max-Age=0','Expires=Thu, 01 Jan 1970 00:00:00 GMT'):
            with self.subTest(expiry=expiry):
                guest=media.DouyinGuest()
                self.set_cookie(guest,'UIFID_TEMP=old-synthetic; Domain=.douyin.com; Path=/; Secure')
                self.set_cookie(guest,'UIFID_TEMP=; Domain=.douyin.com; Path=/; Secure; '+expiry)
                self.assertEqual(guest.cookie_values_for(media.DETAIL_URL),{})
                self.assertNotIn('Cookie',guest.request_headers(media.DETAIL_URL))

    def test_empty_deletion_value_removes_only_its_domain_path_identity(self):
        media=self.module()
        for expiry in ('Max-Age=0','Expires=Thu, 01 Jan 1970 00:00:00 GMT'):
            with self.subTest(expiry=expiry):
                guest=media.DouyinGuest()
                self.set_cookie(guest,'UIFID_TEMP=root-synthetic; Domain=.douyin.com; Path=/; Secure',
                    'UIFID_TEMP=video-synthetic; Domain=.douyin.com; Path=/video/; Secure')
                self.set_cookie(guest,'UIFID_TEMP=; Domain=.douyin.com; Path=/video/; Secure; '+expiry)
                self.assertEqual(guest.cookie_values_for(media.DETAIL_URL),{'UIFID_TEMP':'root-synthetic'})
                self.assertEqual(guest.cookie_values_for('https://www.douyin.com/video/123'),{'UIFID_TEMP':'root-synthetic'})
                self.set_cookie(guest,'UIFID_TEMP=; Domain=.douyin.com; Path=/; Secure; '+expiry)
                self.assertEqual(guest.cookie_values_for(media.DETAIL_URL),{})
                self.assertNotIn('Cookie',guest.request_headers(media.DETAIL_URL))

    def test_same_name_specific_path_does_not_replace_root_cookie(self):
        media=self.module();guest=media.DouyinGuest()
        self.set_cookie(guest,'UIFID_TEMP=root-synthetic; Domain=.douyin.com; Path=/; Secure',
            'UIFID_TEMP=video-synthetic; Domain=.douyin.com; Path=/video; Secure')
        self.assertEqual(guest.cookie_values_for(media.DETAIL_URL),{'UIFID_TEMP':'root-synthetic'})
        self.assertEqual(guest.cookie_values_for('https://www.douyin.com/video/123'),{'UIFID_TEMP':'video-synthetic'})
        self.assertEqual(guest.cookie_values_for('https://www.douyin.com/videos'),{'UIFID_TEMP':'root-synthetic'})

    def test_domain_specific_cookie_deletion_preserves_other_identity(self):
        media=self.module();guest=media.DouyinGuest()
        self.set_cookie(guest,'UIFID_TEMP=domain-synthetic; Domain=.douyin.com; Path=/; Secure',
            'UIFID_TEMP=host-synthetic; Domain=www.douyin.com; Path=/; Secure')
        self.assertEqual(guest.cookie_values_for(media.DETAIL_URL),{'UIFID_TEMP':'host-synthetic'})
        self.set_cookie(guest,'UIFID_TEMP=; Domain=www.douyin.com; Path=/; Secure; Max-Age=0')
        self.assertEqual(guest.cookie_values_for(media.DETAIL_URL),{'UIFID_TEMP':'domain-synthetic'})

    def test_detail_cookie_and_signature_use_same_selected_instance(self):
        media=self.module();guest=media.DouyinGuest()
        self.set_cookie(guest,'UIFID_TEMP=root-synthetic; Domain=.douyin.com; Path=/; Secure',
            'UIFID_TEMP=api-synthetic; Domain=.douyin.com; Path=/aweme/; Secure')
        query,headers=media.sign_detail('123',guest.cookie_values_for(media.DETAIL_URL),timestamp=1700000000)
        signed=media.DETAIL_URL+'?'+query;guest.bind_signed(signed,headers)
        outgoing=guest.request_headers(signed)
        self.assertEqual(outgoing['uifid'],'api-synthetic')
        self.assertEqual(outgoing['Cookie'],'UIFID_TEMP=api-synthetic')
        self.assertEqual(parse_qs(urlsplit(signed).query)['uifid'],['api-synthetic'])
        self.set_cookie(guest,'UIFID_TEMP=; Domain=.douyin.com; Path=/aweme/; Secure; Max-Age=0')
        with self.assertRaisesRegex(media.DouyinError,'guest_signature_mismatch'):
            guest.request_headers(signed)

class SigningTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.douyin_signing'),
                             'native real-guest signing adapter missing')
        return importlib.import_module('adapters.link_intake.douyin_signing')

    def test_real_guest_field_is_required_and_absent_fingerprint_is_not_fabricated(self):
        media=self.module()
        with self.assertRaisesRegex(media.SigningError,'guest_context_missing'):
            media.sign_detail('123',{})
        query,headers=media.sign_detail('123',{'UIFID_TEMP':'synthetic-visitor'},timestamp=1700000000)
        params=parse_qs(query)
        self.assertEqual(params['aweme_id'],['123'])
        self.assertEqual(params['uifid'],['synthetic-visitor'])
        self.assertNotIn('verifyFp',params);self.assertNotIn('fp',params);self.assertNotIn('msToken',params)
        self.assertNotIn('x-tt-argus',headers)
        self.assertEqual(len(params['x-secsdk-web-signature'][0]),32)

class InvocationTests(unittest.TestCase):
    def backend(self,mode):
        self.assertTrue(callable(getattr(importlib.import_module('adapters.link_intake.douyin_backend'),'DouyinBackend',None)),
                        'per-invocation page/detail production backend missing')
        from adapters.link_intake import douyin_backend as media
        from adapters.link_intake.fetch import SecureFetcher
        from datetime import datetime,timezone
        import tempfile,time
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup);path=Path(root.name);path.chmod(0o700)
        calls=[];holder=[]
        payload=json.loads((FIXTURES/'public.json').read_text())
        class Response:
            def __init__(self,body,mime,headers=(),status=200):
                self.body=body;self.status=status;self.headers={'Content-Type':mime};self.pos=0
                self.response=SimpleNamespace(getheaders=lambda:headers)
            def read(self,size):part=self.body[self.pos:self.pos+size];self.pos+=len(part);return part
            def close(self):pass
        class Transport:
            def __init__(self,guest):self.guest=guest;holder.append(guest)
            def open_with_deadline(self,url,addresses,*,deadline=None):
                calls.append({'url':url,'headers':dict(self.guest.request_headers(url)),'deadline':deadline})
                if len(calls)==1:
                    if mode=='inline':body=('<script>window._ROUTER_DATA='+json.dumps({'loaderData':{'video_test':{'videoInfoRes':payload}}})+';</script>').encode()
                    else:body=(FIXTURES/'public-shell-20261013.html').read_bytes().replace(b'7624879255386331109',b'6961737553342991651')
                    response=Response(body,'text/html',[('Set-Cookie','UIFID_TEMP=synthetic; Domain=.douyin.com; Path=/; Secure')])
                else:response=Response(json.dumps(payload).encode(),'application/json',status=403 if mode=='refused' else 200)
                self.guest.observe(url,response);return response
            def open(self,url,addresses):return self.open_with_deadline(url,addresses)
        fetcher=SecureFetcher(path,resolver=lambda h,p:('93.184.216.34',),deadline=time.monotonic()+30)
        return media.DouyinBackend(fetcher,transport_factory=Transport),calls,holder

    def test_inline_source_detail_never_fetches_another_copy(self):
        backend,calls,holder=self.backend('inline')
        result=backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(result.source_id,'6961737553342991651')
        self.assertEqual(len(calls),1)
        self.assertEqual(holder[0].presence(),[])

    def test_one_native_guest_detail_request_and_clear_on_return(self):
        backend,calls,holder=self.backend('detail')
        result=backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(result.source_id,'6961737553342991651')
        self.assertEqual(len(calls),2)
        self.assertIn('Cookie',calls[1]['headers'])
        self.assertIn('x-secsdk-web-signature',calls[1]['headers'])
        self.assertEqual(calls[0]['deadline'],calls[1]['deadline'])
        self.assertEqual(holder[0].presence(),[])
        self.assertNotIn('synthetic',repr(result))

    def test_detail_403_has_no_guest_refresh_or_retry(self):
        from adapters.link_intake.fetch import FetchError
        backend,calls,holder=self.backend('refused')
        with self.assertRaises(FetchError) as error:backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(error.exception.http_status,403)
        self.assertEqual(len(calls),2)
        self.assertEqual(holder[0].presence(),[])

    def test_source_parse_cannot_return_after_host_budget_is_exhausted(self):
        from adapters.link_intake import douyin_backend as media
        from adapters.link_intake.fetch import FetchError
        from unittest.mock import patch
        import time
        backend,calls,holder=self.backend('inline');original=media.inspect_page
        def exhausted(*args):
            result=original(*args)
            backend.fetcher.deadline=time.monotonic()-1
            return result
        with patch.object(media,'inspect_page',side_effect=exhausted):
            with self.assertRaisesRegex(FetchError,'request_deadline'):
                backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(len(calls),1);self.assertEqual(holder[0].presence(),[])

    def test_replaced_staging_inode_is_not_retrusted_by_child_fetcher(self):
        from adapters.link_intake.fetch import FetchError
        import os,shutil
        backend,calls,holder=self.backend('inline');path=backend.fetcher.root
        saved=path.with_name(path.name+'-original');path.rename(saved);path.mkdir(mode=0o700)
        self.addCleanup(shutil.rmtree,saved)
        with self.assertRaisesRegex(FetchError,'staging_changed'):
            os.close(backend.fetcher._root_fd())
        with self.assertRaisesRegex(FetchError,'staging_changed'):
            backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(calls,[])

    def test_inode_swap_during_child_construction_retains_host_identity(self):
        from adapters.link_intake.fetch import FetchError
        import shutil
        backend,calls,holder=self.backend('inline');path=backend.fetcher.root
        original_factory=backend.transport_factory;saved=path.with_name(path.name+'-original')
        def swapping_factory(guest):
            path.rename(saved);path.mkdir(mode=0o700);self.addCleanup(shutil.rmtree,saved)
            return original_factory(guest)
        backend.transport_factory=swapping_factory
        with self.assertRaisesRegex(FetchError,'staging_changed'):
            backend.resolve('https://www.douyin.com/video/6961737553342991651')
        self.assertEqual(calls,[]);self.assertEqual(holder[0].presence(),[])

class ShortLinkTests(unittest.TestCase):
    def test_checked_redirect_is_an_identity_hint_not_a_second_page_fetch(self):
        from adapters.link_intake import douyin_backend as media
        self.assertTrue(callable(getattr(media,'source_url',None)),'short/share selector missing')
        self.assertEqual(media.source_url('https://www.douyin.com/note/123'),('https://www.douyin.com/note/123','123'))
        self.assertEqual(media.source_url('https://www.iesdouyin.com/share/video/123/'),('https://www.iesdouyin.com/share/video/123/','123'))
        self.assertEqual(media.source_url('https://v.douyin.com/ABC123/'),('https://v.douyin.com/ABC123/',None))
        self.assertIsNone(media.source_url('https://www.douyin.com/user/123'))
        self.assertIsNone(media.source_url('https://www.douyin.com.evil.test/video/123'))

class GuestObservationTests(unittest.TestCase):
    def test_multi_header_field_list_records_rules_without_values(self):
        from adapters.link_intake import douyin_backend as media
        guest=media.DouyinGuest()
        self.assertTrue(callable(getattr(guest,'observations',None)),'cookie rule diagnostics missing')
        response=SimpleNamespace(status=200,header_fields=(
            ('Set-Cookie','UIFID_TEMP=do-not-print; Domain=.douyin.com; Path=/; Secure'),
            ('Set-Cookie','ttwid=expired-value; Domain=.douyin.com; Path=/; Secure; Max-Age=0'),
            ('Set-Cookie','s_v_web_id=insecure-value; Domain=.douyin.com; Path=/'),
            ('Set-Cookie','sessionid=account-not-imported; Domain=.douyin.com; Path=/; Secure')),
            headers={'set-cookie':'collapsed-is-not-authoritative'})
        guest.observe('https://www.douyin.com/video/123',response)
        records=guest.observations()
        self.assertEqual(records,[{'name':'UIFID_TEMP','decision':'accepted','reason':'native_cookie_valid'},
            {'name':'ttwid','decision':'rejected','reason':'expired'},
            {'name':'s_v_web_id','decision':'rejected','reason':'secure_required'},
            {'name':'sessionid','decision':'rejected','reason':'name_not_allowed'}])
        self.assertNotIn('do-not-print',json.dumps(records))
        guest.clear();self.assertEqual(guest.presence(),[])

    def test_no_set_cookie_is_distinct_from_cookie_validation_refusal(self):
        from adapters.link_intake import douyin_backend as media
        guest=media.DouyinGuest()
        self.assertTrue(callable(getattr(guest,'observations',None)),'cookie rule diagnostics missing')
        guest.observe('https://www.douyin.com/video/123',SimpleNamespace(status=200,header_fields=(('Content-Type','text/html'),)))
        self.assertEqual(guest.observations(),[{'name':None,'decision':'absent','reason':'set_cookie_not_present'}])

    def test_missing_native_list_is_unknown_not_absent_and_path_is_scoped(self):
        from adapters.link_intake import douyin_backend as media
        guest=media.DouyinGuest()
        guest.observe('https://www.douyin.com/video/123',SimpleNamespace(status=200,headers={'set-cookie':'not-native'}))
        self.assertEqual(guest.observations(),[{'name':None,'decision':'unknown','reason':'native_header_list_unavailable'}])
        guest.observe('https://www.douyin.com/video/123',SimpleNamespace(status=200,header_fields=(
            ('Set-Cookie','UIFID_TEMP=path-value; Domain=.douyin.com; Path=/video/; Secure'),)))
        self.assertTrue(callable(getattr(guest,'observations_for',None)))
        self.assertEqual(guest.observations_for(media.DETAIL_URL)[-1],
            {'name':'UIFID_TEMP','decision':'not_sent','reason':'path_scope_mismatch'})

    def test_signing_headers_never_cross_origin_or_bind_another_query(self):
        from adapters.link_intake import douyin_backend as media
        guest=media.DouyinGuest();url=media.DETAIL_URL+'?aweme_id=123'
        guest.observe('https://www.douyin.com/video/123',SimpleNamespace(status=200,header_fields=(
            ('Set-Cookie','UIFID_TEMP=synthetic-signing-id; Domain=.douyin.com; Path=/; Secure'),)))
        guest.bind_signed(url,{'uifid':'synthetic-signing-id','x-secsdk-web-signature':'synthetic-signature'})
        self.assertIn('uifid',guest.request_headers(url))
        self.assertNotIn('uifid',guest.request_headers(media.DETAIL_URL+'?aweme_id=124'))
        self.assertEqual(guest.request_headers('https://cdn.douyinvod.com/video'),{})
        guest.clear();self.assertEqual(guest.observations(),[])

if __name__=='__main__':unittest.main()

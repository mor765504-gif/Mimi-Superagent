"""Synthetic raw extractor/native-catalog contracts; no live/media proof."""
import importlib,importlib.util,unittest

YURL='https://www.youtube.com/watch?v=jNQXAC9IVRw&list=PLignored'
BURL='https://www.bilibili.com/video/BV1bK411W797?p=2'

def module(name):
    path='adapters.link_intake.'+name
    if importlib.util.find_spec(path) is None:raise AssertionError(name+' missing')
    return importlib.import_module(path)

class YouTubeAuxiliaryTests(unittest.TestCase):
    def info(self,**extra):
        return dict(id='jNQXAC9IVRw',extractor_key='Youtube',duration=19,**extra)
    def test_native_original_format_language_dedupe_excludes_translation(self):
        helper=module('youtube_auxiliary')
        plan=helper.describe(self.info(subtitles={'en':[{'ext':'vtt','url':'https://www.youtube.com/api/timedtext?v=jNQXAC9IVRw&lang=en'},
            {'ext':'json3','url':'https://www.youtube.com/api/timedtext?v=jNQXAC9IVRw&lang=en&fmt=json3'}]},
            automatic_captions={'en-orig':[{'ext':'json3','url':'https://www.youtube.com/api/timedtext?lang=en&kind=asr'}],
                'fr':[{'ext':'json3','url':'https://www.youtube.com/api/timedtext?lang=en&tlang=fr'}],
                'zh-Hans-orig':[{'ext':'vtt','url':'https://www.youtube.com/api/timedtext?lang=zh-Hans&kind=asr'}]}),YURL,subtitle_query_status='available')
        self.assertEqual(plan['expected_subtitles'],2)
        self.assertEqual([(r['language'],r['origin'],r['mime']) for r in plan['subtitles']],
                         [('en','native','application/json')])
        self.assertIn('unsupported_original_mime',plan['missing_reasons'])
        self.assertEqual(plan['scope']['video_id'],'jNQXAC9IVRw')
        self.assertFalse(plan['scope']['expand_playlist'])
        self.assertNotIn('locator',str(plan.get('public_metadata',{})))
    def test_not_queried_empty_unknown_explicit_absent_and_login_are_distinct(self):
        helper=module('youtube_auxiliary')
        for info,status,expected,label in [(self.info(),None,None,'unqueried'),(self.info(subtitles={}),None,None,'unknown'),
            (self.info(subtitles={}), 'absent',0,'absent'),(self.info(subtitles={}), 'login_required',None,'login_required')]:
            plan=helper.describe(info,YURL,**({'subtitle_query_status':status} if status else {}))
            self.assertEqual((plan['expected_subtitles'],plan['subtitle_query_status']),(expected,label))
    def test_selected_audio_comes_only_from_actual_selection_and_unknown_is_null(self):
        helper=module('youtube_auxiliary')
        info=self.info(formats=[{'format_id':'available-only','acodec':'aac','language':'en'}])
        self.assertIsNone(helper.describe(info,YURL)['selected_audio'])
        info['requested_formats']=[{'format_id':'video','acodec':'none'},
            {'format_id':'audio-selected','acodec':'aac','language':'ja','format_note':'Japanese original'}]
        audio=helper.describe(info,YURL)['selected_audio']
        self.assertEqual(audio['format_id'],'audio-selected');self.assertEqual(audio['language'],'ja')
        self.assertIsNone(audio['role'])
    def test_identity_and_playlist_do_not_expand(self):
        helper=module('youtube_auxiliary')
        for info,url in [(self.info(_type='playlist',entries=[]),YURL),
            (self.info(),'https://www.youtube.com/playlist?list=PLx'),(dict(id='abcdefghijk'),YURL)]:
            with self.assertRaises(ValueError):helper.describe(info,url)
    def test_inline_converted_subtitle_and_unsafe_url_are_missing_originals(self):
        helper=module('youtube_auxiliary')
        info=self.info(subtitles={'en':[{'ext':'srt','data':'converted local text'}],
            'ja':[{'ext':'json3','url':'http://www.youtube.com/api/timedtext?lang=ja'}]})
        plan=helper.describe(info,YURL,subtitle_query_status='available')
        self.assertEqual(plan['expected_subtitles'],2);self.assertEqual(plan['subtitles'],[])
        self.assertIn('subtitle_original_unavailable',plan['missing_reasons'])

class BilibiliAuxiliaryTests(unittest.TestCase):
    def test_selected_part_identity_and_nullable_native_fields(self):
        helper=module('bilibili_auxiliary')
        info={'id':'BV1bK411W797_p2','extractor_key':'BiliBili','cid':123,'pages':[{'cid':1},{'cid':123}]}
        plan=helper.describe(info,BURL,subtitle_query_status='available')
        self.assertEqual(plan['scope'],dict(bvid='BV1bK411W797',cid=123,selected_part=2,part_count=2,expand_playlist=False))
        info.pop('cid');info.pop('pages')
        scope=helper.describe(info,BURL)['scope'];self.assertIsNone(scope['cid']);self.assertIsNone(scope['part_count'])
        with self.assertRaises(ValueError):helper.describe(info,BURL.replace('p=2','p=1'))
    def test_pinned_ytdlp_srt_conversion_is_not_called_original_json(self):
        helper=module('bilibili_auxiliary')
        info={'id':'BV1bK411W797_p2','extractor_key':'BiliBili','subtitles':{
            'danmaku':[{'ext':'xml','url':'https://comment.bilibili.com/123.xml'}],
            'zh':[{'ext':'srt','data':'generated from source JSON'}]}}
        plan=helper.describe(info,BURL,subtitle_query_status='available')
        self.assertEqual(plan['expected_subtitles'],1);self.assertEqual(plan['subtitles'],[])
        self.assertIn('subtitle_original_unavailable',plan['missing_reasons'])
    def test_native_catalog_json_login_and_explicit_empty(self):
        helper=module('bilibili_auxiliary')
        payload={'code':0,'data':{'subtitle':{'subtitles':[{'id':7,'lan':'zh-CN','ai_type':0,
            'subtitle_url':'//aisubtitle.hdslb.com/actual.json'}]}}}
        plan=helper.parse_subtitle_catalog(payload,bvid='BV1bK411W797',cid=123)
        self.assertEqual(plan['subtitles'][0]['mime'],'application/json')
        self.assertEqual(plan['subtitles'][0]['locator'],'https://aisubtitle.hdslb.com/actual.json')
        self.assertEqual(plan['expected_subtitles'],1)
        payload['data']['subtitle']['subtitles']=[]
        self.assertEqual(helper.parse_subtitle_catalog(payload,bvid='BV1bK411W797',cid=123)['expected_subtitles'],0)
        payload['data']['need_login_subtitle']=True
        self.assertIsNone(helper.parse_subtitle_catalog(payload,bvid='BV1bK411W797',cid=123)['expected_subtitles'])

    def test_native_catalog_does_not_guess_missing_origin_or_missing_rows(self):
        helper=module('bilibili_auxiliary')
        row={'lan':'zh','subtitle_url':'https://aisubtitle.hdslb.com/actual.json'}
        plan=helper.parse_subtitle_catalog({'code':0,'data':{'subtitle':{'subtitles':[row]}}},bvid='BV1bK411W797',cid=123)
        self.assertIsNone(plan['subtitles'][0]['origin'])
        self.assertIn('subtitle_origin_unknown',plan['missing_reasons'])
        plan=helper.parse_subtitle_catalog({'code':0,'data':{}},bvid='BV1bK411W797',cid=123)
        self.assertIsNone(plan['expected_subtitles'])

class AuxiliaryCatalogUncertaintyTests(unittest.TestCase):
    def test_info_dictionary_is_not_proof_of_complete_source_catalog(self):
        helper=module('youtube_auxiliary')
        info={'id':'jNQXAC9IVRw','subtitles':{'en':[{'ext':'json3','url':'https://www.youtube.com/api/timedtext?lang=en'}]}}
        plan=helper.describe(info,YURL)
        self.assertIsNone(plan['expected_subtitles'])
        self.assertIn('subtitle_catalog_unconfirmed',plan['missing_reasons'])
        self.assertEqual(len(plan['subtitles']),1)


class NativeCatalogScopeTests(unittest.TestCase):
    def test_mismatched_cid_or_malformed_access_flag_does_not_confirm_catalog(self):
        helper=module('bilibili_auxiliary')
        with self.assertRaises(ValueError):
            helper.parse_subtitle_catalog({'code':0,'data':{'cid':999,'subtitle':{'subtitles':[]}}},bvid='BV1bK411W797',cid=123)
        result=helper.parse_subtitle_catalog({'code':0,'data':{'need_login_subtitle':1,'subtitle':{'subtitles':[]}}},bvid='BV1bK411W797',cid=123)
        self.assertIsNone(result['expected_subtitles'])

if __name__=='__main__':unittest.main()

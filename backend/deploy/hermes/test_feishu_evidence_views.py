"""D2 offline views: fixtures are built exclusively from capability/v1 types."""
import copy
import importlib
import json
import unittest
from adapters.capability_contracts import CapabilityResult, EvidenceItem, EvidencePack, MaterialRef, SourceProfile
from feishu_result_cards import validate_result, render_result, card_metrics


def fixture(count=1, *, coverage='complete', missing=(), conflicts=()):
    profile = SourceProfile('synthetic', None, 'MY', None, None, (), None, None, None, None, None)
    material = MaterialRef({'source_id':'synthetic', 'source_profile':profile.to_dict()}, 'r1',
        'a'*64, 'text/plain', 'synthetic.txt', 'private:synthetic-blob',
        '2026-10-03T10:00:00Z', (), 'original')
    items = tuple(EvidenceItem('e'+str(i), material, {'kind':'paragraph','paragraph':i+1},
        '合成原文 '+str(i), 'original', 'zh', None, None, None,
        '2026-10-03T10:00:00Z', ()) for i in range(count))
    pack = EvidencePack('synthetic-task', items, conflicts, missing,
        {'status':coverage,'scope':'合成范围'}, None).to_dict()
    result = CapabilityResult('ok' if coverage=='complete' else 'partial',
        {'coverage':pack['coverage']}, (), (), (), None).to_dict()
    export = CapabilityResult('ok', {'artifact_state':'generated_local',
        'task_ref':'synthetic-task','format':'research','zip':'/synthetic/private/export.zip',
        'directory':'/synthetic/private/export','sha256':'b'*64,'size':1234,
        'files':['README.md','evidence.jsonl'],'coverage':pack['coverage']}, (), (), (), None).to_dict()
    return result, pack, export


def rows(payload):
    return [row for group in payload['groups'] for row in group['rows']]


def serialized(value):
    return json.dumps(value, ensure_ascii=False)


class EvidenceViewTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('feishu_evidence_views'), 'D2 views missing')
        self.views = importlib.import_module('feishu_evidence_views')
        self.result, self.pack, self.export = fixture()

    def build(self, view, **kwargs):
        return self.views.build_evidence_view(view, result=self.result, pack=self.pack,
            export=self.export, **kwargs)

    def plain(self, view):
        return self.views.evidence_plain(view, result=self.result, pack=self.pack, export=self.export)

    def test_seven_views_validate_render_and_use_standard_icons_without_emoji(self):
        self.assertEqual(self.views.VIEWS, ('evidence','applicability','timing','gaps','original','export','corrections'))
        def walk(value):
            if isinstance(value,dict):
                if 'icon' in value and isinstance(value['icon'],dict):
                    self.assertEqual(value['icon']['tag'],'standard_icon')
                for child in value.values():walk(child)
            elif isinstance(value,list):
                for child in value:walk(child)
        for view in self.views.VIEWS:
            with self.subTest(view=view):
                card = render_result(validate_result(self.build(view)))
                self.assertEqual(card['schema'],'2.0')
                self.assertFalse(any(0x1F000 <= ord(c) <= 0x1FAFF for c in serialized(card)))
                walk(card)

    def test_nullable_fields_are_unknown_and_national_scope_does_not_infer_campus(self):
        payload = self.build('applicability')
        text = serialized(payload) + self.plain('applicability')
        for label in ('适用范围','校区','有效起始','有效截止'):
            self.assertIn(label+'：未知',text)
        self.assertIn('司法辖区：MY',text)
        for bad in ('：否','：不适用','：无'):self.assertNotIn(bad,text)
        self.pack['items'][0]['excerpt']=None
        self.pack['items'][0]['locator']=None
        self.assertIn('未知',serialized(self.build('original')))

    def test_three_times_are_independent_and_material_fetch_is_only_acquisition(self):
        text=serialized(self.build('timing'))+self.plain('timing')
        for label in ('发布时间','生效时间'):self.assertIn(label+'：未知',text)
        self.assertIn('检索时间：2026-10-03T10:00:00Z',text)
        self.assertIn('取得时间：2026-10-03T10:00:00Z',text)
        self.pack['items'][0]['retrieved_at']=None
        self.assertIn('检索时间：未知',self.plain('timing'))

    def test_original_without_locator_has_no_invented_page(self):
        self.pack['items'][0]['locator']=None
        for view in ('evidence','original'):
            payload=self.build(view)
            self.assertIn('无定位',[r['status_text'] for r in rows(payload)])
            self.assertNotIn('页码',serialized(render_result(validate_result(payload))))

    def test_gap_codes_unknown_and_conflicts_have_distinct_statuses(self):
        self.result,self.pack,self.export=fixture(coverage='partial',
            missing=tuple({'code':code} for code in ('body_unread','fetch_failed','search_failed','other')),
            conflicts=({'evidence_ids':['e0','e1']},))
        statuses={r['status_text']:r['status_class'] for r in rows(self.build('gaps'))}
        for text,cls in [('未读','todo'),('读取失败','bad'),('检索失败','bad'),('未知','info'),('有冲突','maybe')]:
            self.assertEqual(statuses[text],cls)
        empty=CapabilityResult('empty',None,(),(),(),None).to_dict()
        value=self.views.build_evidence_view('gaps',result=empty)
        self.assertNotEqual(value['conclusion'],self.build('gaps')['conclusion'])
        self.assertIn('无结果',serialized(value))

    def test_conclusions_never_overstate_status_or_coverage(self):
        for status in ('partial','running','unknown','unavailable','failed','needs_authorization'):
            self.result=CapabilityResult(status,None,(),(),(),'job' if status=='running' else None).to_dict()
            value=self.build('evidence')['conclusion']
            self.assertNotIn('已齐',value)
            if status=='running':self.assertEqual(value,'还在处理');self.assertNotIn('完成',value)
            if status=='unknown':self.assertEqual(value,'结果未知')
        self.result,self.pack,self.export=fixture(coverage='partial')
        self.result['status']='ok'
        self.assertEqual(self.build('evidence')['conclusion'],'部分取得')
        self.pack['coverage']['status']='unknown'
        self.assertNotIn('已齐',self.build('evidence')['conclusion'])

    def test_syndication_is_one_group_but_correction_keeps_own_time(self):
        self.result,self.pack,self.export=fixture(3)
        for item in self.pack['items']:
            item['derivation_refs']=[{'kind':'syndication','group_id':'syndicated'}]
        self.pack['items'][2]['derivation_refs'].append({'kind':'corrects','evidence_id':'e0'})
        self.pack['items'][0]['published_at']='2026-10-01T10:00:00Z'
        self.pack['items'][2]['published_at']='2026-10-02T10:00:00Z'
        payload=self.build('corrections');text=serialized(payload)+self.plain('corrections')
        self.assertEqual(sum('转载组' in r['title'] for r in rows(payload)),1)
        original=next(r for r in rows(payload) if r['title'].startswith('原版'))
        corrected=next(r for r in rows(payload) if r['title'].startswith('更正版'))
        self.assertIn('2026-10-01T10:00:00Z',serialized(original))
        self.assertIn('2026-10-02T10:00:00Z',serialized(corrected))
        self.assertIn('更正版',text)

    def test_export_is_generated_not_delivered_and_does_not_leak_private_references(self):
        for view in self.views.VIEWS:
            text=serialized(self.build(view))+self.plain(view)
            for secret in ('/synthetic/private','private:synthetic-blob','blob_ref','已发送','已送达'):
                self.assertNotIn(secret,text)
        text=serialized(self.build('export'))+self.plain('export')
        for expected in ('已生成','bbbbbbbbbbbb','1234','2'):self.assertIn(expected,text)
        self.assertNotIn('b'*64,text)

    def test_large_table_has_bounded_summary_no_late_excerpt_and_uncovered(self):
        self.result,self.pack,self.export=fixture(200)
        for view in self.views.VIEWS:
            payload=self.build(view)
            self.assertLessEqual(len(rows(payload)),30)
            card=render_result(validate_result(payload))
            self.assertLessEqual(card_metrics(card)['components'],200)
            text=serialized(card)+self.plain(view)
            for item in self.pack['items'][30:]:self.assertNotIn(item['excerpt'],text)
        self.export=None
        self.assertIn('large_table_requires_document_or_attachment',serialized(self.build('evidence')))
        payload=self.build('evidence',detail_document_url='https://example.test/detail')
        self.assertIn('打开明细',serialized(render_result(validate_result(payload))))

    def test_table_cell_locator_always_summarizes_even_small_table(self):
        self.pack['items'][0]['locator']={'kind':'table_cell','table':1,'row':1,'column':1}
        payload=self.build('original')
        self.assertNotIn(self.pack['items'][0]['excerpt'],serialized(payload)+self.plain('original'))
        self.assertIn('摘要',serialized(payload))

    def test_long_excerpt_is_not_truncated_into_apparent_full_text(self):
        self.pack['items'][0]['excerpt']='原'*201
        text=serialized(self.build('original'))+self.plain('original')
        self.assertIn('原文较长',text)
        self.assertIn('导出包',text)
        self.assertNotIn('原'*200,text)

    def test_component_budget_preserves_attention_via_summary(self):
        self.result,self.pack,self.export=fixture(30,coverage='partial',
            missing=({'code':'body_unread','detail':'合成关注项'},))
        card=render_result(validate_result(self.build('evidence')))
        self.assertLessEqual(card_metrics(card)['components'],200)
        self.assertIn('未读',serialized(card))

    def test_inputs_reject_missing_fields_unknown_status_bad_coverage(self):
        cases=[]
        bad=copy.deepcopy(self.result);del bad['gaps'];cases.append((bad,self.pack))
        bad=copy.deepcopy(self.result);bad['status']='delivered';cases.append((bad,self.pack))
        for coverage in ({'status':'complete'},{'status':'bad','scope':'x'},None):
            bad=copy.deepcopy(self.pack);bad['coverage']=coverage;cases.append((self.result,bad))
        bad=copy.deepcopy(self.pack);del bad['items'][0]['retrieved_at'];cases.append((self.result,bad))
        for result,pack in cases:
            with self.subTest(result=result,pack=pack):
                with self.assertRaises(ValueError):self.views.build_evidence_view('evidence',result=result,pack=pack)
        with self.assertRaises(ValueError):self.build('invented')

    def test_signed_urls_blob_refs_and_emoji_never_enter_cards_or_plain(self):
        self.pack['items'][0]['excerpt']='合成 😀 https://example.test/file?sig=secret private:synthetic-blob'
        self.pack['items'][0]['material_ref']['source_ref']['url']='https://example.test/?token=secret'
        self.result,self.pack,self.export=copy.deepcopy((self.result,self.pack,self.export))
        for view in self.views.VIEWS:
            text=serialized(render_result(validate_result(self.build(view))))+self.plain(view)
            for secret in ('😀','sig=secret','token=secret','private:synthetic-blob'):
                self.assertNotIn(secret,text)


if __name__=='__main__':unittest.main()


class EvidenceBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.views=importlib.import_module('feishu_evidence_views')

    def test_large_export_keeps_generated_manifest_facts(self):
        result,pack,export=fixture(200)
        payload=self.views.build_evidence_view('export',result=result,pack=pack,export=export)
        text=serialized(payload)+self.views.evidence_plain('export',result=result,pack=pack,export=export)
        for fact in ('已生成','bbbbbbbbbbbb','字节数：1234','文件数：2'):
            self.assertIn(fact,text)
        self.assertLessEqual(card_metrics(render_result(validate_result(payload)))['components'],200)

    def test_opaque_blob_and_export_paths_in_selected_text_are_redacted(self):
        result,pack,export=fixture()
        pack['items'][0]['material_ref']['blob_ref']='opaque-object-ref'
        pack['items'][0]['excerpt']='合成 opaque-object-ref /synthetic/private/export.zip'
        for view in self.views.VIEWS:
            text=serialized(self.views.build_evidence_view(view,result=result,pack=pack,export=export))
            text+=self.views.evidence_plain(view,result=result,pack=pack,export=export)
            for private in ('opaque-object-ref','/synthetic/private/export'):
                self.assertNotIn(private,text)

    def test_profile_and_locator_bad_structures_raise_value_error(self):
        result,pack,export=fixture()
        pack['items'][0]['material_ref']['source_ref']['source_profile']['official_urls']=['https://user:password@example.test']
        with self.assertRaises(ValueError):self.views.build_evidence_view('applicability',result=result,pack=pack)
        for locator in ({'kind':'page','page':True},{'kind':'table_cell','table':0,'row':1,'column':1},
                        {'kind':'time_range','start_s':2,'end_s':1}):
            result,pack,export=fixture();pack['items'][0]['locator']=locator
            with self.assertRaises(ValueError):self.views.build_evidence_view('original',result=result,pack=pack)

    def test_json_fixtures_are_exact_contract_roundtrips(self):
        from pathlib import Path
        root=Path(__file__).parent/'fixtures/evidence_views'
        for name,contract in [('result',CapabilityResult),('pack',EvidencePack),('export',CapabilityResult)]:
            payload=json.loads((root/(name+'.json')).read_text())
            self.assertEqual(contract.from_dict(payload).to_dict(),payload)
            validate_result(self.views.build_evidence_view('evidence',result=payload if name=='result' else fixture()[0],
                pack=payload if name=='pack' else fixture()[1],export=payload if name=='export' else None))


class EvidenceSummaryTests(unittest.TestCase):
    def test_summary_retains_independent_correction_count(self):
        views=importlib.import_module('feishu_evidence_views')
        result,pack,export=fixture(200)
        pack['items'][199]['derivation_refs']=[{'kind':'corrects','evidence_id':'e0'}]
        payload=views.build_evidence_view('corrections',result=result,pack=pack,export=export)
        self.assertIn('独立更正：1 组',serialized(payload))

    def test_export_result_itself_counts_as_generated_package_for_large_summary(self):
        views=importlib.import_module('feishu_evidence_views')
        result,pack,export=fixture(200)
        payload=views.build_evidence_view('export',result=export,pack=pack)
        self.assertNotIn('large_table_requires_document_or_attachment',serialized(payload))
        for fact in ('已生成','bbbbbbbbbbbb'):self.assertIn(fact,serialized(payload))


class EvidenceNullableProfileTests(unittest.TestCase):
    def test_absent_host_profile_as_null_remains_unknown(self):
        views=importlib.import_module('feishu_evidence_views')
        result,pack,export=fixture()
        pack['items'][0]['material_ref']['source_ref']['source_profile']=None
        for data in ({'source_profile':None},{'source_profiles':None}):
            result['data']=data
            text=serialized(views.build_evidence_view('applicability',result=result,pack=pack))
            self.assertIn('校区：未知',text)
            self.assertIn('司法辖区：未知',text)

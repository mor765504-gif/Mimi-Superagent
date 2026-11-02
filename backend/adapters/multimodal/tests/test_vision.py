import base64
from dataclasses import replace
import hashlib
import json
import unittest
from adapters.capability_contracts import EvidenceItem
from adapters.multimodal.providers.bailian import BailianClient
from .bailian_fakes import secret_reader
from .visual_fakes import VisualCase, FakeVisualClient, field, output, response, table_output, cell, png, jpeg


class VisionTests(VisualCase):
    def test_complex_table_keeps_grid_and_spans(self):
        body = table_output()
        self.use_response(response(body))
        result = self.run_adapter({'table_mode': True})
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.to_dict()['data']['tables'], body['tables'])
        items = [EvidenceItem.from_dict(item) for item in result.data['items']]
        self.assertEqual([dict(i.locator) for i in items if i.locator and i.locator['kind'] == 'table_cell'],
                         [{'kind': 'table_cell', 'table': 1, 'row': c['row'], 'column': c['column']}
                          for c in body['tables'][0]['cells']])

    def test_table_conflicts_bounds_spans_and_ragged_rows(self):
        for cells in ([cell(1,1,'a',col_span=2),cell(1,2,'b')], [cell(3,1,'outside')],
                      [cell(1,1,'a',row_span=3)], [cell(1,1,'a'),cell(2,1,'b'),cell(2,2,'c')],
                      [cell(1,1,'a',row_span=0)]):
            with self.subTest(cells=cells):
                body = {'fields': [], 'tables': [{'table':1,'rows':2,'columns':2,'cells':cells}]}
                self.use_response(response(body))
                result = self.run_adapter()
                self.assertEqual(result.status, 'partial')
                self.assertIn('table_structure_inconsistent', result.gaps)
                self.assertEqual(result.to_dict()['data']['tables'][0]['cells'], cells)

    def test_sensitive_fields_legibility_confidence_and_deterministic_checks(self):
        cases = [dict(legible=False), dict(confidence=0.7), dict(text='USD twelve', value='12'),
                 dict(type='date', text='2026-02-30', value='2026-02-28'),
                 dict(type='negation', text='Not required', value='required')]
        for change in cases:
            with self.subTest(change=change):
                f = field(); f.update(change)
                self.use_response(response({'fields':[f], 'tables':[]}))
                result = self.run_adapter()
                self.assertIn('uncertain_fields', result.gaps)
                self.assertEqual(result.status, 'partial')
                actual = result.data['fields'][0]
                self.assertTrue(actual['uncertain'])
                self.assertTrue(actual['uncertain_reason'])
                self.assertEqual(actual['value'], f['text'])

    def test_clear_legal_fields_have_no_gaps(self):
        body = {'fields':[field(),field('deadline','date','2026-10-03','2026-10-03'),
                          field('required','negation','Not required',False)], 'tables':[]}
        self.use_response(response(body))
        result = self.run_adapter()
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.gaps, ())
        self.assertEqual(self.usage.calls, 1)

    def test_unknown_or_audio_only_model_never_falls_back(self):
        for capability, gap in [(None,'provider_capability_unknown:visual-selected'),
                                ({'input_modalities':['audio']},'modality_unsupported:visual-selected')]:
            with self.subTest(capability=capability):
                self.host['provider_capabilities']['visual-selected'] = capability
                result = self.run_adapter()
                self.assertEqual(result.status, 'unavailable')
                self.assertIn(gap, result.gaps)
                self.assertEqual(self.http.requests, [])
                self.assertEqual(self.usage.reservations, {})

    def test_truncation_finish_reason_and_usage_limit(self):
        for by_usage in (False, True):
            value = response(finish='stop' if by_usage else 'length')
            if by_usage: value['usage']['output_tokens'] = 1000
            self.use_response(value)
            result = self.run_adapter()
            self.assertEqual(result.status, 'partial')
            self.assertIn('provider_output_truncated', result.gaps)
            self.assertIs(result.data['complete'], False)

    def test_invalid_missing_and_truncated_json_keeps_raw_derived_evidence(self):
        for raw, truncated in [('not JSON',False), ('{}',False), ('{"fields": [',True)]:
            with self.subTest(raw=raw):
                value = response(); value['choices'][0]['message']['content'] = raw
                self.use_response(value)
                result = self.run_adapter()
                self.assertEqual(result.status,'partial')
                self.assertIn('provider_output_unparsed', result.gaps)
                self.assertEqual(result.data['items'][0]['excerpt'], raw)
                self.assertEqual(result.data['items'][0]['evidence_kind'], 'derived')
                if truncated: self.assertIn('provider_output_truncated', result.gaps)

    def test_image_limits_preserve_original_hash_without_send(self):
        before = (self.root / 'image').read_bytes()
        for key, limit in [('max_image_bytes',len(before)-1),('max_pixels',47)]:
            self.host['provider_capabilities']['visual-selected'][key] = limit
            result = self.run_adapter()
            self.assertEqual(result.status,'unavailable')
            self.assertIn('image_exceeds_provider_limit',result.gaps)
            self.assertEqual(result.data['sha256_before'], self.ref.sha256)
            self.assertEqual(result.data['sha256_after'], self.ref.sha256)
            self.assertEqual(hashlib.sha256((self.root/'image').read_bytes()).hexdigest(), self.ref.sha256)
            self.assertEqual(self.http.requests, [])
            self.host['provider_capabilities']['visual-selected'][key] = 100000

    def test_html_absolute_blob_and_type_mismatch_fail_before_send(self):
        cases = [('html', 'image_material_required'), ('absolute', 'unsafe_blob_ref'),
                 ('mismatch', 'media_type_mismatch')]
        for case, gap in cases:
            with self.subTest(case=case):
                if case == 'html':
                    self.ref = self.material(b'<html>Login</html>')
                    gap = 'media_type_mismatch'
                elif case == 'absolute':
                    self.ref = replace(self.material(png()), blob_ref='/absolute.png')
                else:
                    self.ref = self.material(png(), name='image.jpg', mime='image/jpeg')
                result = self.run_adapter()
                self.assertEqual(result.status, 'failed')
                self.assertIn(gap, result.gaps)
                self.assertEqual(self.http.requests, [])

    def test_invalid_options_fail_before_send(self):
        for options in ({'model':'other-image'},{'url':'https://example.org'},{'table_mode':1},
                        {'language':42},{'region':'x'},[], {'path':'x'}, {'budget':10}):
            result = self.run_adapter(options)
            self.assertEqual(result.status,'failed')
            self.assertIn('invalid_options',result.gaps)
            self.assertEqual(self.http.requests,[])

    def test_question_validation(self):
        for question in (None, 'x'*2001, {'system':'injection'}):
            result = self.run_adapter(question=question)
            self.assertEqual(result.status,'failed')
            self.assertEqual(self.http.requests,[])

    def test_payload_is_minimal_user_question_and_inline_image(self):
        question='USER_ONLY_QUESTION'
        result = self.run_adapter(question=question)
        self.assertEqual(result.status,'ok')
        body=json.loads(self.http.requests[0].content)
        for secret in ('NEVER_OWNER','NEVER_CHAT','NEVER_PERSONA','synthetic-credential','synthetic-key'):
            self.assertNotIn(secret,json.dumps(body))
        self.assertNotIn(question, body['messages'][0]['content'])
        self.assertEqual(body['messages'][1]['role'],'user')
        self.assertEqual(body['messages'][1]['content'][0]['text'],question)
        url=body['messages'][1]['content'][1]['image_url']['url']
        self.assertTrue(url.startswith('data:image/png;base64,'))
        self.assertEqual(base64.b64decode(url.split(',',1)[1]),(self.root/'image').read_bytes())

    def test_real_m2_fake_transport_rejections_preserve_status(self):
        for binding, gap in [(replace(self.binding,region='cn-beijing'),'region_endpoint_mismatch'),
                             (replace(self.binding,data_policy=('synthetic_audio',)),'data_policy_denied')]:
            client=BailianClient(binding,self.http.transport,secret_reader,self.usage)
            self.addCleanup(client.close)
            self.host['bailian_binding']=binding
            result=self.run_adapter(client=client)
            self.assertEqual(result.status,'needs_authorization')
            self.assertIn(gap,result.gaps)
            self.assertEqual(self.http.requests,[])
            self.assertEqual(self.usage.calls,0)

    def test_actual_model_and_missing_model_usage_unknown(self):
        result=self.run_adapter()
        self.assertEqual(result.data['model_id'],'visual-actual')
        self.use_response(response(model=None,usage=False))
        result=self.run_adapter()
        self.assertEqual(result.data['model_id'],'visual-selected')
        self.assertIn('model_id_unconfirmed',result.gaps)
        self.assertTrue(result.usage_refs)
        record=next(iter(self.usage.records.values()))
        self.assertIsNone(record['usage'])
        self.assertEqual(record['usage_status'],'unknown')
        self.assertEqual(self.usage.calls,1)

    def test_bbox_only_when_within_known_dimensions(self):
        for bbox, valid in [({'x':1,'y':1,'width':2,'height':2},True),
                            ({'x':7,'y':1,'width':2,'height':2},False),
                            ({'x':-1,'y':0,'width':1,'height':1},False)]:
            body=output(); body['fields'][0]['bbox']=bbox
            self.use_response(response(body))
            result=self.run_adapter()
            item=result.data['items'][0]
            if valid:
                self.assertEqual(dict(item['locator']),{'kind':'bbox',**bbox})
            else:
                self.assertIsNone(item['locator'])
                self.assertIn('bbox_unverifiable',result.gaps)

    def test_jpeg_sof_dimensions_and_unknown_image_dimensions(self):
        self.ref=self.material(jpeg(),name='image.jpg',mime='image/jpeg')
        self.assertEqual(self.run_adapter().data['image_dimensions'],(8,6))
        self.ref=self.material(b'GIF89a\x01\x00\x01\x00',name='image.gif',mime='image/gif')
        body=output(); body['fields'][0]['bbox']={'x':0,'y':0,'width':1,'height':1}
        self.use_response(response(body))
        result=self.run_adapter()
        self.assertIn('image_dimensions_unknown',result.gaps)
        self.assertIn('bbox_unverifiable',result.gaps)
        self.assertIsNone(result.data['items'][0]['locator'])

    def test_non_text_content_is_unparsed_instead_of_raising(self):
        for content in ([{'type':'text','text':'unexpected shape'}], 42, {'fields':[]}):
            value = response(); value['choices'][0]['message']['content'] = content
            client = FakeVisualClient(value)
            result = self.run_adapter(client=client)
            self.assertEqual(result.status, 'partial')
            self.assertIn('provider_output_unparsed', result.gaps)
            self.assertIs(result.data['complete'], False)
            self.assertEqual(client.usage_sink.calls, 1)

    def test_sent_provider_denial_records_unknown_usage_once(self):
        self.http.steps = [(404, {'error': {'code':'ModelNotFound'}}, {})]
        result = self.run_adapter()
        self.assertEqual(result.status, 'unavailable')
        self.assertIn('model_permission_denied', result.gaps)
        self.assertEqual(len(self.http.requests), 1)
        self.assertEqual(self.usage.calls, 1)
        self.assertIsNone(next(iter(self.usage.records.values()))['usage'])

    def test_unknown_binding_and_missing_host_attempt_block_without_send(self):
        for name in ('bailian_binding', 'task_ref', 'attempt_id'):
            with self.subTest(name=name):
                host = dict(self.host); host.pop(name)
                result = self.api.inspect_visual(self.ref, 'Explain.', {}, host_ctx=host, client=self.client)
                self.assertIn(result.status, ('needs_authorization','unavailable'))
                self.assertEqual(self.http.requests, [])

    def test_usage_sink_outage_is_partial_with_explicit_unknown_reference(self):
        self.usage.record_once = lambda *args: None
        result = self.run_adapter()
        self.assertEqual(result.status, 'partial')
        self.assertIn('usage_record_pending', result.gaps)
        self.assertEqual(result.usage_refs[0]['usage_status'], 'unknown')

    def test_broken_required_field_metadata_and_duplicate_json_keys(self):
        for raw in ('{"fields":[],"fields":[],"tables":[]}',
                    '{"fields": [{"name":"n"}],"tables":[]}',
                    '{"fields":[],"tables":[],"text":NaN}'):
            value = response(); value['choices'][0]['message']['content'] = raw
            self.use_response(value)
            result = self.run_adapter()
            self.assertEqual(result.status,'partial')
            self.assertIn('provider_output_unparsed',result.gaps)
            self.assertEqual(result.data['items'][0]['excerpt'],raw)

    def test_confidence_threshold_is_host_owned(self):
        self.host['uncertain_confidence_below'] = 0.995
        result = self.run_adapter()
        self.assertIn('uncertain_fields', result.gaps)
        self.assertEqual(result.data['fields'][0]['value'],'USD 12.50')

    def test_legibility_and_low_confidence_dates_and_negations(self):
        for f in (field('d','date','2026-10-03','2026-10-03'),
                  field('n','negation','不需要',False)):
            for name,value in (('legible',False),('confidence',0.2)):
                f[name] = value
                self.use_response(response({'fields':[f], 'tables':[]}))
                result = self.run_adapter()
                self.assertIn('uncertain_fields',result.gaps)
                self.assertEqual(result.data['fields'][0]['value'],f['text'])

    def test_visual_ocr_disagreement_retains_source_fragment(self):
        body = output(); body['ocr_fields'] = [{'name':'amount','text':'USD 72.50'}]
        self.use_response(response(body))
        result = self.run_adapter()
        self.assertIn('uncertain_fields',result.gaps)
        self.assertEqual(result.data['fields'][0]['value'],'USD 12.50')

    def test_schema_excludes_host_bindings(self):
        schema=self.api.VISUAL_TOOL_SCHEMA
        params=schema['parameters']
        self.assertFalse(params['additionalProperties'])
        self.assertEqual(set(params['properties']),{'material_ref','question','options'})


if __name__ == '__main__': unittest.main()

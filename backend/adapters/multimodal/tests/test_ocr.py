import unittest
from adapters.capability_contracts import EvidenceItem
from .visual_fakes import VisualCase, field, output, response


class OCRTests(VisualCase):
    module='ocr'
    function='ocr_image'

    def test_ocr_text_evidence_and_real_bbox(self):
        body=output(); body['fields'][0]['bbox']={'x':0,'y':0,'width':2,'height':2}
        self.use_response(response(body,model='ocr-actual'))
        result=self.run_adapter()
        self.assertEqual(result.status,'ok')
        items=[EvidenceItem.from_dict(i) for i in result.data['items']]
        self.assertTrue(any(i.excerpt=='USD 12.50' and i.evidence_kind=='ocr' for i in items))
        self.assertTrue(all(i.evidence_kind=='ocr' for i in items))
        self.assertTrue(all(self.ref.blob_ref in i.derivation_refs for i in items))
        self.assertEqual(dict(items[0].locator),{'kind':'bbox','x':0,'y':0,'width':2,'height':2})

    def test_ocr_vl_disagreement_on_digits_and_negation(self):
        for kind,text,other in [('amount','USD 12.50','USD 17.50'),
                                ('negation','Not required','Required')]:
            body={'text':text,'fields':[field('f',kind,text,text)],'tables':[],
                  'vl_fields':[{'name':'f','text':other}]}
            self.use_response(response(body))
            result=self.run_adapter()
            self.assertEqual(result.status,'partial')
            self.assertIn('uncertain_fields',result.gaps)
            self.assertTrue(result.data['fields'][0]['uncertain'])
            self.assertEqual(result.data['fields'][0]['value'],text)

    def test_missing_ocr_model_does_not_use_vl(self):
        del self.host['ocr_model_id']
        result=self.run_adapter()
        self.assertEqual(result.status,'unavailable')
        self.assertIn('ocr_model_not_configured',result.gaps)
        self.assertEqual(self.http.requests,[])

    def test_pdf_requires_rasterizer(self):
        self.ref=self.material(b'%PDF-1.4\nsynthetic\n%%EOF',name='image.pdf',mime='application/pdf')
        result=self.run_adapter()
        self.assertEqual(result.status,'unavailable')
        self.assertIn('pdf_rasterizer_unavailable',result.gaps)
        self.assertEqual(self.http.requests,[])

    def test_truncated_ocr_is_partial(self):
        self.use_response(response(finish='length'))
        result=self.run_adapter()
        self.assertEqual(result.status,'partial')
        self.assertIn('provider_output_truncated',result.gaps)
        self.assertIs(result.data['complete'],False)

    def test_ocr_no_image_modality_zero_sends(self):
        self.host['provider_capabilities']['ocr-selected']['input_modalities']=['text']
        result=self.run_adapter()
        self.assertEqual(result.status,'unavailable')
        self.assertIn('modality_unsupported:ocr-selected',result.gaps)
        self.assertEqual(self.http.requests,[])

    def test_ocr_schema_has_no_question_or_host_fields(self):
        self.assertEqual(set(self.api.OCR_TOOL_SCHEMA['parameters']['properties']),{'material_ref','options'})


if __name__ == '__main__': unittest.main()

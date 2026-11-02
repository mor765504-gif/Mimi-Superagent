import ast
from pathlib import Path
import unittest
from .visual_fakes import VisualCase, FakeVisualClient, output, response


class OmniTests(VisualCase):
    module='omni'
    function='analyze_omni'

    def test_unconfigured_or_unknown_capability_zero_sends(self):
        for missing in ('model','capability'):
            host=dict(self.host)
            if missing=='model': host.pop('omni_model_id')
            else: host['provider_capabilities']={}
            result=self.api.analyze_omni(self.ref,'Compare.',{},host_ctx=host,client=self.client)
            self.assertEqual(result.status,'unavailable')
            self.assertIn('omni_not_configured',result.gaps)
            self.assertEqual(self.http.requests,[])

    def test_chat_payload_and_specialist_evidence(self):
        client=FakeVisualClient(response())
        result=self.run_adapter(client=client)
        payload=client.tasks[0]['payload']
        self.assertIn('messages',payload)
        self.assertNotIn('input',payload)
        self.assertNotIn('max_output_tokens',payload)
        self.assertEqual(result.status,'ok')
        self.assertEqual(result.data['purpose'],'specialist_comparison')
        self.assertTrue(all(i['evidence_kind']=='derived' for i in result.data['items']))

    def test_unknown_protocol_blocks(self):
        self.host['provider_capabilities']['omni-selected']['protocol']='unknown'
        result=self.run_adapter()
        self.assertEqual(result.status,'unavailable')
        self.assertEqual(self.http.requests,[])

    def test_responses_fake_payload_is_not_chat_and_m2_blocks(self):
        self.host['provider_capabilities']['omni-selected']['protocol']='openai_responses'
        client=FakeVisualClient({'model':'omni-actual','output':[{'type':'message','content':[
            {'type':'output_text','text':__import__('json').dumps(output())}]}],
            'usage':{'input_tokens':3,'output_tokens':4}})
        result=self.run_adapter(client=client)
        self.assertEqual(result.status,'ok')
        payload=client.tasks[0]['payload']
        self.assertIn('input',payload)
        self.assertIn('max_output_tokens',payload)
        self.assertNotIn('messages',payload)
        self.assertNotIn('max_tokens',payload)
        result=self.run_adapter()
        self.assertEqual(result.status,'unavailable')
        self.assertIn('provider_protocol_unsupported:openai_responses',result.gaps)
        self.assertEqual(self.http.requests,[])

    def test_vision_ocr_do_not_import_omni(self):
        for filename in ('vision.py','ocr.py'):
            tree=ast.parse((Path(__file__).parents[1]/filename).read_text())
            for node in ast.walk(tree):
                if isinstance(node,ast.Import):
                    self.assertTrue(all('omni' not in n.name.split('.') for n in node.names))
                elif isinstance(node,ast.ImportFrom):
                    self.assertNotIn('omni',(node.module or '').split('.'))
                    self.assertTrue(all(n.name!='omni' for n in node.names))


if __name__ == '__main__': unittest.main()

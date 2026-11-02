"""Backend artifact/injection checks; no production data, service or model call."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND))
from deploy.hermes.ui26_gu_injection import CapabilityInjector, build_capability_prompt, load_catalog_export


class CatalogArtifactTests(unittest.TestCase):
    def setUp(self):
        # Pass catalog export explicitly when running outside the UI26 checkout.
        import os
        self.path = Path(os.environ.get('GENUI_CATALOG_EXPORT', BACKEND.parents[1] / 'prompts/genui/catalog.generated.json'))

    def test_reject_changed_catalog_and_examples(self):
        bundle = load_catalog_export(self.path)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            bundle['catalog']['UnauthorizedTag'] = {'p': {}}
            path.write_text(json.dumps(bundle))
            with self.assertRaisesRegex(ValueError, 'digest_mismatch'):
                load_catalog_export(path)
        bundle = load_catalog_export(self.path)
        with self.assertRaisesRegex(ValueError, 'unvalidated_example'):
            build_capability_prompt({'supports_ui': True}, bundle, [{'id': 'unsafe', 'components': []}])

    def test_trusted_provider_receives_identity_and_restriction_is_effective(self):
        calls = []
        def provider(auth, session_id):
            calls.append((auth['principal'], auth['profile'], session_id))
            auth['allowed_sessions'].append('other')
            return {'supports_ui': True, 'components': ['Text'], 'channel': 'panel', 'locale': 'en'}
        injector = CapabilityInjector(self.path, provider)
        auth = {'authenticated': True, 'principal': 'p', 'profile': 'bound-profile', 'allowed_sessions': ['s']}
        result = injector.prepare_session_chat(auth, 's', {'message': 'test'})
        self.assertEqual(calls, [('p', 'bound-profile', 's')])
        self.assertEqual(auth['allowed_sessions'], ['s'])
        self.assertIn('"components":["Text"]', result['instructions'])
        self.assertNotIn('<Card', result['instructions'])
        with self.assertRaises(PermissionError):
            injector.prepare_session_chat(auth, 'other', {})


if __name__ == '__main__':
    unittest.main()

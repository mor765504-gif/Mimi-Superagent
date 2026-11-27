import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
FRONTEND = ROOT / 'frontend'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(FRONTEND))

from deploy.hermes.ui26_gu_injection import (
    CapabilityInjector,
    GUIDANCE_VERSION,
    V17M_BOUNDED_EXAMPLES,
    build_capability_prompt,
    guidance_metadata,
)
from server.app import App, Request
from server.shared.transport import ApiError


def trusted_auth(ui=True, app=False, components=None):
    genui = {
        'supports_ui': ui,
        'supports_app': app,
        'channel': 'panel' if ui else 'text',
        'locale': 'zh-CN',
        'catalog_version': 'mimi-ui/1',
        'protocol_version': 'mimi-ui-blocks/1',
    }
    if components is not None:
        genui['components'] = components
    return {
        'authenticated': True,
        'principal': 'w07-owner',
        'allowed_sessions': ['s-w07'],
        'allowed_seats': [],
        'profile': {'genui': genui},
    }


class GuInjectionW07Tests(unittest.TestCase):
    def setUp(self):
        self.injector = CapabilityInjector(FRONTEND / 'prompts/genui/catalog.generated.json')

    def test_guidance_includes_v17m_negative_constraints_and_bounded_examples(self):
        prepared = self.injector.prepare_session_chat(
            trusted_auth(ui=True, app=False),
            's-w07',
            {'message': '帮我安排本周复习'},
            trusted_instructions='Base persona',
        )
        prompt = prepared['instructions']
        self.assertTrue(prompt.startswith('Base persona\n\n'))
        self.assertIn(GUIDANCE_VERSION, prompt)
        self.assertIn('Ordinary factual answers', prompt)
        self.assertIn('genuine bounded user choices', prompt)
        self.assertIn('must come from real verified', prompt)
        self.assertIn('draft != confirmed action', prompt)
        self.assertIn('Example v17m_bounded_params', prompt)
        self.assertIn('Chart:', prompt)
        self.assertIn('TextInput:', prompt)
        self.assertNotIn('<App ', prompt)

    def test_v17m_bounded_examples_validate_in_actual_node_compiler(self):
        script = FRONTEND / 'web/shared/genui/validate.mjs'
        for example in V17M_BOUNDED_EXAMPLES:
            proc = subprocess.run(
                ['node', str(script)],
                input=json.dumps({'operation': 'validate', 'block': {'raw_markup': example['markup']}}),
                capture_output=True,
                text=True,
                check=True,
            )
            result = json.loads(proc.stdout)
            self.assertTrue(result['valid'], f"{example['id']} failed: {result['diagnostics']}")
            self.assertEqual(result['diagnostics'], [])
            self.assertTrue(result['block']['actions_enabled'])

    def test_subset_and_plain_channel_respect_u26_invariants(self):
        subset_prompt = build_capability_prompt(
            trusted_auth(ui=True, app=False, components=['Text', 'Card', 'App'])['profile']['genui'],
            self.injector.bundle,
        )
        self.assertNotIn('<Slider ', subset_prompt)
        self.assertNotIn('<App ', subset_prompt)
        self.assertNotIn('Example v17m_bounded_params', subset_prompt)
        self.assertIn('Ordinary factual answers', subset_prompt)

        plain_prompt = self.injector.prepare_session_chat(
            trusted_auth(ui=False),
            's-w07',
            {'message': '法国首都是哪里'},
        )['instructions']
        self.assertNotIn('```mimi-ui', plain_prompt)
        self.assertNotIn('<App', plain_prompt)
        self.assertIn('ordinary text only', plain_prompt)
        self.assertIn('draft state is never a confirmed action', plain_prompt)

    def test_feature_routes_expose_read_only_guidance_and_capabilities(self):
        app = App(root=FRONTEND)
        app.register_features()
        with self.assertRaises(ApiError) as unauth:
            app.handle(Request('GET', '/api/features/gu_injection/guidance', {}, {}))
        self.assertEqual(unauth.exception.status, 401)

        auth = trusted_auth(ui=True)
        app.set_auth_provider(lambda _req: auth)
        status, caps = app.handle(Request('GET', '/api/features/gu_injection/sessions/s-w07/capabilities', {}, {}))
        self.assertEqual(status, 200)
        self.assertEqual(caps['guidance_version'], GUIDANCE_VERSION)
        self.assertIn('Chart', caps['bounded_extensions'])
        self.assertEqual(caps['capabilities']['catalog_version'], 'mimi-ui/1')

        status2, guide = app.handle(Request('GET', '/api/features/gu_injection/guidance', {}, {}))
        self.assertEqual(status2, 200)
        self.assertEqual(guide, guidance_metadata())

        with self.assertRaises(ApiError) as bad_method:
            app.handle(Request('POST', '/api/features/gu_injection/guidance', {}, {}, json={'x': 1}))
        self.assertEqual(bad_method.exception.status, 405)


if __name__ == '__main__':
    unittest.main()

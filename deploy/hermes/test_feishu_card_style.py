"""Contract tests for the approved palette (not Lark schema validation)."""
import importlib
import subprocess
import sys
import unittest


class StyleTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('feishu_card_style'), 'U1 style module missing')
        self.style = importlib.import_module('feishu_card_style')

    def test_panel_omits_invalid_transparent_enum_and_uses_official_default(self):
        # Live Lark 230099 / 11310 rejects background_color='transparent'.
        # Official JSON 2.0 panel docs: optional field, default transparent.
        child=self.style.plain('synthetic detail')
        panel=self.style.panel('合成详情',[child])
        self.assertNotIn('background_color',panel)
        self.assertNotIn('background_color',panel['header'])
        self.assertFalse(panel['expanded'])
        self.assertEqual(panel['padding'],'0px')
        self.assertEqual(panel['header']['icon_position'],'right')
        self.assertEqual(panel['elements'],[child])

    def test_dark_light_tokens_and_unknown_tile(self):
        tokens = self.style.style_tokens()
        self.assertEqual(tokens['color']['cus-group'], {'light_mode': 'rgba(120,120,128,0.08)', 'dark_mode': 'rgba(118,118,128,0.18)'})
        self.assertEqual(tokens['color']['cus-btn'], {'light_mode': '#1C1C1E', 'dark_mode': '#F2F2F7'})
        self.assertEqual(tokens['text_size']['cus-title'], {'default': 'heading-4', 'pc': 'heading-4', 'mobile': 'heading-3'})
        self.assertEqual(self.style.tile_color('其他'), 'graphite')
        self.assertEqual(self.style.tile_color('未知'), 'graphite')
        self.assertNotEqual(self.style.tile_color(' SOC '), 'graphite')
        self.assertEqual(self.style.tile_color(' SOC '), self.style.tile_color('SOC'))
        tokens['color']['cus-btn']['light_mode'] = 'broken'
        self.assertEqual(self.style.style_tokens()['color']['cus-btn']['light_mode'], '#1C1C1E')

    def test_tile_stable_across_python_hash_seeds(self):
        import os
        values=[]
        for seed in ('1', '123'):
            env=dict(os.environ, PYTHONHASHSEED=seed, PYTHONDONTWRITEBYTECODE='1')
            values.append(subprocess.check_output([sys.executable, '-B', '-c', "import feishu_card_style as s; print(s.tile_color('URSP'))"], env=env, cwd=os.path.dirname(__file__), text=True).strip())
        self.assertEqual(values[0], values[1])

    def test_safe_source_label_preserves_real_url_without_exposing_query(self):
        self.assertEqual(self.style.source_label('https://example.org/path/to/source?secret=x#private'), 'example.org/path/to/source')
        for bad in ('javascript:alert(1)', 'file:///etc/passwd', 'https://user:pass@example.org/x', 'https://example.org/\nsecret', 'https:///x'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.style.validate_url(bad)

if __name__ == '__main__': unittest.main()

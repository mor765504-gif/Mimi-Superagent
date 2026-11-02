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

    def test_containers_never_use_the_client_default_grey(self):
        # Live Lark paints nested interactive_container 'default' grey, so each text
        # block showed a content-width grey slab. Unset backgrounds are transparent.
        import feishu_result_cards as result
        import feishu_task_cards as task
        self.assertEqual(self.style.container([])['background_style'],'cus-clear')
        clear=self.style.style_tokens()['color']['cus-clear']
        self.assertEqual(clear,{'light_mode':'rgba(0,0,0,0)','dark_mode':'rgba(0,0,0,0)'})
        rows=[dict(id=str(i),title='t'+str(i),subtitle='s',tile='SOC',status_class='ok',status_text='已确认',source_url='https://example.org/'+str(i)) for i in range(3)]
        view=result.validate_result(dict(conclusion='c',groups=[dict(id='g',title='g',rows=rows)],question='接着吗？',buttons=[dict(id='a',label='好',kind='primary'),dict(id='b',label='不',kind='secondary')]))
        steps=[('web-card_outlined','读取网页','example.com',None,'complete',0.7),('image_outlined','看图','x',None,'error',None)]
        for card in (result.render_result(view,capabilities={'card_id':'c','revision':1}),task.build_ui_card(steps,True,3.0)):
            def walk(node):
                if isinstance(node,dict):
                    if node.get('tag')=='interactive_container':
                        self.assertNotEqual(node['background_style'],'default')
                    for value in node.values():walk(value)
                elif isinstance(node,list):
                    for value in node:walk(value)
            walk(card)

    def test_builtin_feishu_tools_have_chinese_labels(self):
        import feishu_task_cards as task
        self.assertEqual(task.step_view({'id':'1','title':'vision_analyze - 这张图里有什么？','status':'error'})[:2],('image_outlined','看图'))
        self.assertEqual(task.step_view({'id':'2','title':'todo_list','status':'complete'})[:2],('todo_outlined','查看待办'))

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

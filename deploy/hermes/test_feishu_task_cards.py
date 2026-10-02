import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cards = _load('feishu_task_cards', 'feishu_task_cards.py')
patcher = _load('patch_hermes_feishu_task_cards', 'patch_hermes_feishu_task_cards.py')


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class StepViewTests(unittest.TestCase):
    def test_mcp_tools_get_icon_and_chinese_name(self):
        self.assertEqual(cards.step_view({'title': 'mcp__sre_agent__ops_logs'}), ('📜', '读取服务日志', ''))
        self.assertEqual(cards.step_view({'title': 'web_search - monash library hours'}),
                         ('🌐', '网页搜索', 'monash library hours'))

    def test_tool_call_shows_the_tool_it_ran(self):
        self.assertEqual(cards.step_view({'title': 'tool_call - Sre Agent · ops logs'}), ('📜', '读取服务日志', ''))
        self.assertEqual(cards.step_view({'title': 'tool_call - Google Workspace Monash · gmail search'}),
                         ('🔍', '搜索邮件', ''))

    def test_discovery_steps_are_hidden_and_unknown_tools_stay_readable(self):
        self.assertIsNone(cards.step_view({'title': 'tool_describe - Reading tool details · 1 tool'}))
        self.assertIsNone(cards.step_view({'title': 'skill_view'}))
        self.assertEqual(cards.step_view({'title': 'mcp__new_server__fetch_weather'}), ('🔧', 'fetch weather', ''))


class TurnTests(unittest.TestCase):
    def test_running_card_names_the_current_step_and_finished_card_sums_up(self):
        clock = Clock()
        turn = cards.Turn(clock)
        turn.update([{'id': 'a', 'title': 'tool_describe', 'status': 'in_progress'}])
        self.assertIsNone(turn.card())  # nothing worth showing yet
        turn.update([{'id': 'b', 'title': 'mcp__sre_agent__ops_overview', 'status': 'in_progress'}])
        clock.t += 1.2
        turn.update([{'id': 'b', 'title': 'mcp__sre_agent__ops_overview', 'status': 'complete'},
                     {'id': 'c', 'title': 'tool_call - Sre Agent · ops logs', 'status': 'in_progress'}])
        running = turn.card()
        self.assertEqual(running['header']['title']['content'], '⏳ 正在：读取服务日志（第 2 步）')
        self.assertEqual(running['schema'], '2.0')
        panel = running['body']['elements'][0]
        self.assertEqual(panel['tag'], 'collapsible_panel')
        self.assertFalse(panel['expanded'])
        self.assertIn('🖥 **查看服务器总览**　✓ 1.2 秒', panel['elements'][0]['content'])
        clock.t += 10.8
        done = turn.card(finished=True)
        self.assertEqual(done['header']['title']['content'], '✅ 完成 · 2 步 · 12 秒')
        self.assertEqual(done['header']['template'], 'green')
        self.assertEqual(done['body']['elements'][0]['header']['title']['content'], '查看步骤（2）')

    def test_errors_turn_the_header_orange_and_count(self):
        turn = cards.Turn(Clock())
        turn.update([{'id': 'x', 'title': 'web_extract - https://example.org', 'status': 'error'}])
        card = turn.card(finished=True)
        self.assertEqual(card['header']['template'], 'orange')
        self.assertIn('1 步出错', card['header']['title']['content'])
        self.assertIn('✗', json.dumps(card, ensure_ascii=False))

    def test_steps_beyond_the_gateway_window_are_kept(self):
        turn = cards.Turn(Clock())
        for i in range(12):
            turn.update([{'id': str(i), 'title': 'web_search - q%d' % i, 'status': 'complete'}])
        self.assertIn('（12）', turn.card(finished=True)['body']['elements'][0]['header']['title']['content'])


ADAPTER_FIXTURE = '''class FeishuAdapter(BasePlatformAdapter):
    def x(self):
        pass

''' + patcher.ADAPTER_ANCHOR + '''        """Edit a previously sent Feishu text/post message."""
'''
RUN_TURN_FIXTURE = 'def f():\n' + patcher.RUN_TURN_OLD + '        ):\n            pass\n'


class PatchTests(unittest.TestCase):
    def _tree(self, root):
        (root / 'gateway').mkdir()
        (root / 'plugins/platforms/feishu').mkdir(parents=True)
        (root / patcher.RUN_TURN).write_text(RUN_TURN_FIXTURE)
        (root / patcher.ADAPTER).write_text(ADAPTER_FIXTURE)

    def test_patch_is_idempotent_and_installs_the_module(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._tree(root)
            self.assertEqual(patcher.main([str(root), '--check']), 0)
            self.assertEqual((root / patcher.ADAPTER).read_text(), ADAPTER_FIXTURE)  # --check writes nothing
            self.assertEqual(patcher.main([str(root)]), 0)
            once = ((root / patcher.RUN_TURN).read_text(), (root / patcher.ADAPTER).read_text())
            self.assertIn('Platform.FEISHU', once[0])
            self.assertIn('def send_native_task_card_progress', once[1])
            compile(once[1], 'adapter', 'exec')
            self.assertTrue((root / patcher.MODULE_DEST).is_file())
            self.assertEqual(patcher.main([str(root)]), 0)
            self.assertEqual(once, ((root / patcher.RUN_TURN).read_text(), (root / patcher.ADAPTER).read_text()))

    def test_source_drift_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._tree(root)
            (root / patcher.RUN_TURN).write_text('def f():\n    pass\n')
            self.assertNotEqual(patcher.main([str(root)]), 0)
            self.assertEqual((root / patcher.ADAPTER).read_text(), ADAPTER_FIXTURE)  # all or nothing


if __name__ == '__main__':
    unittest.main()

import importlib.util
import json
import re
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
    def test_state_does_not_shadow_installed_adapter_module_loader(self):
        class Adapter:
            @staticmethod
            def _assisthub_task_cards():return cards
        adapter=Adapter()
        cards._turns(adapter)
        self.assertTrue(callable(adapter._assisthub_task_cards),'turn state shadows the installed task-card loader')
    def test_mcp_tools_get_icon_and_chinese_name(self):
        self.assertEqual(cards.step_view({'title': 'mcp__sre_agent__ops_logs'}),
                         ('file-link-text_outlined', '读取服务日志', '', None))
        self.assertEqual(cards.step_view({'title': 'web_search - University library hours'}),
                         ('internet_outlined', '网页搜索', 'University library hours', None))

    def test_brand_tools_are_recognised(self):
        brand = lambda title: cards.step_view({'title': title})[3]
        self.assertEqual(brand('mcp__github__search_code'), 'github')
        self.assertEqual(brand('tool_call - Github · get file contents'), 'github')
        self.assertEqual(brand('mcp__public_research__inspect_github'), 'github')
        self.assertEqual(brand('mcp__google_workspace_University__gmail_search'), 'gmail')
        self.assertEqual(brand('tool_call - Google Workspace University · gmail search'), 'gmail')
        self.assertEqual(brand('mcp__google_workspace__calendar_create'), 'google-calendar')
        self.assertEqual(brand('mcp__google_workspace__drive_search'), 'google-drive')
        self.assertEqual(brand('mcp__assisthub_core__get_moodle_assignments'), 'moodle')
        self.assertEqual(brand('mcp__binance__dca_plan'), 'binance')
        self.assertIsNone(brand('mcp__assisthub_core__get_schedule'))
        for b in ('github', 'gmail', 'google-calendar', 'google-drive', 'moodle', 'binance'):
            self.assertTrue((HERE / 'feishu_icons' / (b + '.png')).is_file(), b)

    def test_tool_call_shows_the_tool_it_ran(self):
        self.assertEqual(cards.step_view({'title': 'tool_call - Sre Agent · ops logs'})[1], '读取服务日志')
        self.assertEqual(cards.step_view({'title': 'tool_call - Google Workspace University · gmail search'})[1], '搜索邮件')

    def test_discovery_steps_are_hidden_and_unknown_tools_stay_readable(self):
        self.assertIsNone(cards.step_view({'title': 'tool_describe - Reading tool details · 1 tool'}))
        self.assertIsNone(cards.step_view({'title': 'skill_view'}))
        self.assertEqual(cards.step_view({'title': 'mcp__new_server__fetch_weather'}),
                         ('app-default_outlined', 'fetch weather', '', None))


class TurnTests(unittest.TestCase):
    def test_ui_hides_present_result_in_native_title_and_tool_name_forms(self):
        forms=[{'title':'present_result - synthetic'},{'title':'present_result'},
               {'tool_name':'present_result','title':'synthetic'},
               {'tool_name':'present_result'}]
        for form in forms:
            with self.subTest(form=form):
                turn=cards.Turn(Clock(),ui=True)
                turn.update([dict(id='hidden',status='complete',**form),
                             {'id':'real','title':'web_search - present_result documentation','status':'complete'}])
                self.assertEqual(turn.order,['real'])
                self.assertNotIn('synthetic',json.dumps(turn.card()))
        legacy=cards.Turn(Clock())
        legacy.update([{'id':'legacy','title':'present_result - synthetic','status':'complete'}])
        self.assertEqual(legacy.order,['legacy'])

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
        self.assertEqual(running['header']['title']['content'], '正在：读取服务日志（第 2 步）')
        self.assertEqual(running['header']['icon']['token'], 'loading_outlined')
        self.assertEqual(running['schema'], '2.0')
        panel = running['body']['elements'][0]
        self.assertEqual(panel['tag'], 'collapsible_panel')
        self.assertFalse(panel['expanded'])
        first = panel['elements'][0]
        self.assertEqual(first['icon'], {'tag': 'standard_icon', 'token': 'computer_outlined', 'color': 'grey'})
        self.assertEqual(first['content'], "查看服务器总览　<font color='grey'>完成 · 1.2 秒</font>")
        self.assertIn('进行中', panel['elements'][1]['content'])
        clock.t += 10.8
        done = turn.card(finished=True)
        self.assertEqual(done['header']['title']['content'], '完成 · 2 步 · 12 秒')
        self.assertEqual(done['header']['icon']['token'], 'succeed_filled')
        self.assertEqual(done['header']['template'], 'green')
        self.assertEqual(done['body']['elements'][0]['header']['title']['content'], '查看步骤（2）')

    def test_brand_steps_use_the_uploaded_logo_and_fall_back_without_one(self):
        turn = cards.Turn(Clock())
        turn.update([{'id': 'g', 'title': 'mcp__github__search_code', 'status': 'complete'},
                     {'id': 's', 'title': 'mcp__assisthub_core__get_schedule', 'status': 'complete'}])
        self.assertEqual(turn.brands(), {'github'})
        steps = turn.card(finished=True, icon_keys={'github': 'img_v3_x'})['body']['elements'][0]['elements']
        self.assertEqual(steps[0]['icon'], {'tag': 'custom_icon', 'img_key': 'img_v3_x'})
        self.assertEqual(steps[1]['icon']['tag'], 'standard_icon')
        fallback = turn.card(finished=True)['body']['elements'][0]['elements'][0]['icon']
        self.assertEqual(fallback['token'], 'doc-search_outlined')

    def test_errors_turn_the_header_orange_and_count(self):
        turn = cards.Turn(Clock())
        turn.update([{'id': 'x', 'title': 'web_extract - https://example.org', 'status': 'error'}])
        card = turn.card(finished=True)
        self.assertEqual(card['header']['template'], 'orange')
        self.assertIn('1 步出错', card['header']['title']['content'])
        step = card['body']['elements'][0]['elements'][0]
        self.assertEqual(step['icon']['color'], 'red')
        self.assertIn('出错', step['content'])

    def test_steps_beyond_the_gateway_window_are_kept(self):
        turn = cards.Turn(Clock())
        for i in range(12):
            turn.update([{'id': str(i), 'title': 'web_search - q%d' % i, 'status': 'complete'}])
        self.assertIn('（12）', turn.card(finished=True)['body']['elements'][0]['header']['title']['content'])


# Checked against the official list (open.larksuite.com .../enumerations-for-icons, 1154 tokens)
# on 2026-10-02. Add a token here only after checking it there: Lark rejects a card with an
# unknown token outright.
VERIFIED_ICONS = set('''
add-doc_outlined alarm-clock_outlined app-default_outlined approval_outlined archive_outlined
calendar-add_outlined calendar-edit_outlined calendar_outlined chat-news_outlined code_outlined
command_outlined computer_outlined connect_outlined delete-trash_outlined delete_outlined details_outlined
doc-search_outlined doc_outlined done_outlined download_outlined edit_outlined education_outlined
file-link-text_outlined folder_outlined graduation_outlined history-search_outlined history_outlined image_outlined
inbox_outlined internet_outlined list-check_outlined loading_outlined magnify_outlined mail_outlined
new-item_outlined platform_outlined qr_outlined refresh_outlined reply_outlined robot_outlined
safe-pass_outlined safe_outlined search_outlined send_outlined sharelink_outlined sheet-currency_outlined
sheet-line_outlined signal_outlined status-trip_outlined succeed_filled switch_outlined todo_outlined
waiting_outlined wallet_outlined warning_filled web-card_outlined wiki-book_outlined
'''.split())
EMOJI = re.compile('[\\U0001F300-\\U0001FAFF\\u2300-\\u23FF\\u2600-\\u27BF\\u2B50\\u2705\\u274C]')


class IconTests(unittest.TestCase):
    def test_every_icon_is_a_verified_lark_token(self):
        used = ({t for t, _ in cards.TOOL_ZH.values()} | {cards.DEFAULT_ICON, cards.PANEL_ICON}
                | {t for t, _ in cards.HEADER_ICON.values()})
        self.assertEqual(used - VERIFIED_ICONS, set())

    def test_cards_carry_no_emoji(self):
        turn = cards.Turn(Clock())
        turn.update([{'id': str(i), 'title': name, 'status': st}
                     for i, (name, st) in enumerate([(n, 'complete') for n in cards.TOOL_ZH] + [('x', 'error')])])
        for card in (turn.card(), turn.card(finished=True)):
            self.assertEqual(EMOJI.findall(json.dumps(card, ensure_ascii=False)), [])


class FakeAdapter:
    def __init__(self, keys):
        self._app_id, self.uploads, self.keys = 'cli_test', [], keys
        self._client = type('C', (), {'im': type('I', (), {'v1': type('V', (), {
            'image': type('Img', (), {'create': staticmethod(lambda req: req)})})})})

    def _build_image_upload_body(self, image_type, image):
        return image

    def _build_image_upload_request(self, body):
        return body

    async def _run_blocking(self, fn, req):
        self.uploads.append(req.name)
        return self.keys.pop(0)

    def _extract_response_field(self, response, field):
        return response


class IconUploadTests(unittest.TestCase):
    def test_each_logo_is_uploaded_once_per_app_and_cached(self):
        import asyncio
        from unittest import mock
        with tempfile.TemporaryDirectory() as home, mock.patch.dict('os.environ', {'HOME': home}), \
                mock.patch.object(cards, 'ICON_DIR', str(HERE / 'feishu_icons')):
            a = FakeAdapter(['img_gh', None])
            self.assertEqual(asyncio.run(cards.icon_keys(a, {'github', 'gmail'})), {'github': 'img_gh'})
            self.assertEqual(sorted(a.uploads), ['github.png', 'gmail.png'])
            self.assertEqual(asyncio.run(cards.icon_keys(a, {'github', 'gmail'})), {'github': 'img_gh'})
            self.assertEqual(len(a.uploads), 2)  # cached key reused; failed one not retried in-process
            fresh = FakeAdapter([])  # a new process of the same app reads the file cache
            self.assertEqual(asyncio.run(cards.icon_keys(fresh, {'github'})), {'github': 'img_gh'})
            self.assertEqual(fresh.uploads, [])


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
            self.assertTrue((root / patcher.ICONS_DEST / 'github.png').is_file())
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


class NewProgressTests(unittest.TestCase):
    def test_warning_renderer_and_review_fixture_omit_invalid_panel_background(self):
        steps=[('internet_outlined','合成搜索','example.org','',status,2.5)
               for status in ('complete','complete','error','in_progress')]
        rendered=cards.build_ui_card(steps,True,12)
        fixture=json.loads((HERE/'fixtures/lark_ui/synthetic-progress-warning.json').read_text())
        for name,card in (('renderer',rendered),('reviewed_fixture',fixture)):
            with self.subTest(source=name):
                panel=card['body']['elements'][0]
                self.assertEqual(panel['tag'],'collapsible_panel')
                self.assertNotIn('background_color',panel)
                self.assertEqual(panel['header']['icon']['token'],'warning_outlined')
                self.assertIn('1 步出错',panel['header']['title']['content'])

    def test_horizontal_progress_text_does_not_claim_full_card_width(self):
        steps=[('internet_outlined','合成搜索','example.org','',status,2.5)
               for status in ('complete','error','in_progress')]
        card=cards.build_ui_card(steps,False,12)
        group=card['body']['elements'][0]['elements'][0]
        rows=[x for x in group['elements'] if x.get('direction')=='horizontal']
        self.assertEqual(len(rows),3)
        for row in rows:
            self.assertEqual(row['elements'][0]['width'],'auto')
            self.assertEqual(row['elements'][1]['width'],'auto')
            self.assertEqual(row['horizontal_spacing'],'10px')

    def test_new_progress_has_no_header_and_reports_errors_without_success_conversion(self):
        self.assertTrue(hasattr(cards,'build_ui_card'),'U2 renderer missing')
        steps=[('internet_outlined','网页搜索','example.org','',st,2.5) for st in ('complete','complete','error','in_progress')]
        card=cards.build_ui_card(steps,True,12)
        self.assertNotIn('header',card)
        self.assertEqual(card['config']['summary']['content'],'完成 · 4 步 · 1 步出错')
        panel=card['body']['elements'][0]
        self.assertFalse(panel['expanded'])
        self.assertEqual(panel['header']['title']['content'],'完成 · 4 步 · 1 步出错')
        self.assertEqual(panel['header']['icon']['token'],'warning_outlined')
        self.assertEqual(panel['header']['icon']['color'],'cus-maybe-fg')
        self.assertIn('进行中',json.dumps(card,ensure_ascii=False))
        self.assertNotIn('example.org?private',json.dumps(card))

    def test_new_turn_terminal_fences_late_progress_and_preserves_unfinished_steps(self):
        self.assertTrue(hasattr(cards.Turn,'finish'),'U2 terminal boundary missing')
        turn=cards.Turn(Clock(),ui=True)
        turn.update([{'id':'a','title':'web_search','status':'in_progress'}])
        turn.finish('cancelled')
        first=turn.card()
        turn.update([{'id':'a','title':'web_search','status':'complete'},{'id':'late','title':'web_extract','status':'in_progress'}])
        self.assertEqual(turn.card(),first)
        self.assertNotIn('网页提取',json.dumps(first,ensure_ascii=False))
        self.assertIn('进行中',json.dumps(first,ensure_ascii=False))

    def test_empty_and_long_progress_are_protocol_bounded(self):
        self.assertTrue(hasattr(cards,'build_ui_card'),'U2 renderer missing')
        from feishu_result_cards import card_metrics
        self.assertEqual(cards.build_ui_card([],False,0)['config']['summary']['content'],'正在处理')
        steps=[('internet_outlined','网页搜索','https://example.org/a?token=secret#private',None,'complete',1) for _ in range(40)]
        with self.assertRaises(ValueError):cards.build_ui_card(steps,True,40)
        small=cards.build_ui_card(steps[:4],False,4)
        self.assertNotIn('token=',json.dumps(small))
        self.assertLessEqual(card_metrics(small)['components'],200)

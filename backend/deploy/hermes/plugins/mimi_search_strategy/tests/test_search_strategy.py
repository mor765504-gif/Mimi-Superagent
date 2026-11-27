"""Unit tests for mimi_search_strategy v1.1 policy, source guides, and observer hook."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_PLUGIN_DIR = Path(__file__).resolve().parents[1]
_PLUGINS_ROOT = str(_PLUGIN_DIR.parent)
if _PLUGINS_ROOT not in sys.path:
    sys.path.insert(0, _PLUGINS_ROOT)

import mimi_search_strategy as strategy  # noqa: E402


class SearchStrategyV11Tests(unittest.TestCase):
    def tearDown(self):
        strategy._policy.cache_clear()
        strategy._guides.cache_clear()

    def test_imports_local_plugin_without_network_or_state_dependencies(self):
        self.assertEqual(Path(strategy.__file__).resolve(), _PLUGIN_DIR / '__init__.py')
        self.assertEqual(strategy.STRATEGY_VERSION, '1.1')
        source = (_PLUGIN_DIR / '__init__.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        forbidden = {'http', 'httpx', 'urllib', 'requests', 'aiohttp', 'socket', 'sqlite3', 'subprocess'}
        self.assertEqual(imported & forbidden, set())

    def test_v11_preserves_all_v1_citation_query_language_and_readback_strengths(self):
        ctx = strategy.build_context('请帮我核查一下最新的政策条例和公开引用')
        self.assertIn('[秘秘搜索策略 v1.1]', ctx)
        self.assertIn('秘秘搜索策略 v1', ctx)
        # Gap-driven & complementary queries
        self.assertIn('1～2 条查询', ctx)
        self.assertIn('2～4 条互补查询', ctx)
        # Local-language originals & primary source priority
        self.assertIn('查询语言取决于资料产生地，不由回答语言机械决定', ctx)
        self.assertIn('优先同一原始来源，不把多个转载算独立证据', ctx)
        # Read-scope honesty & truncation handling
        self.assertIn('web_search 返回的标题、摘要与来源链接是候选；不能说已经读了原文', ctx)
        self.assertIn('不伪造 open/find/click 工具', ctx)
        self.assertIn('未读取、读取局部、仅见摘要/图注、完整读取分别表述', ctx)
        # Stopping rules & citation honesty
        self.assertIn('核心问题已得到直接证据支持且没有会改变结论的未处理冲突时回答', ctx)
        self.assertIn('引用实际得到的 URL、文档位置或宿主来源标识', ctx)
        # Topic guide injection for Mainland policy
        self.assertIn('内地政策与法规', ctx)
        self.assertIn('gov.cn', ctx)

    def test_pure_text_policy_academic_and_explicit_no_image_or_offline_tasks(self):
        # Pure-fact / academic / policy tasks do NOT invoke image_search
        academic_ctx = strategy.build_context('检索近三年关于多模态检索排序的系统综述论文与作者原始文献')
        self.assertIn('当图片不提供新增事实证据或消歧价值时，不要调用 image_search', academic_ctx)
        self.assertIn('纯文字任务零新增图片调用', academic_ctx)
        self.assertIn('中文学术与技术研究', academic_ctx)
        self.assertNotIn('当前轮约束：', academic_ctx)

        # Explicit text-only / no-images user request adds deterministic no-image constraint
        no_img_ctx = strategy.build_context('纯文字回答，不要配图：比较两套开源软件接口与发布版本')
        signals = strategy.inspect_turn_signals('纯文字回答，不要配图：比较两套开源软件接口与发布版本')
        self.assertTrue(signals['no_images'])
        self.assertFalse(signals['no_web'])
        self.assertIn('产品与软件资料', no_img_ctx)
        self.assertIn('当前轮约束：用户已要求纯文字或不配图；不要调用 image_search', no_img_ctx)

        en_no_img = strategy.inspect_turn_signals('Text-only response, no images: check latest API release notes')
        self.assertTrue(en_no_img['no_images'])

        # Explicit offline / no-web task suppresses web & image tools and skips source_guides
        offline_msg = '不要联网，仅根据下文改写这段关于上市公司财报、GDP统计与政策条例的摘要'
        offline_signals = strategy.inspect_turn_signals(offline_msg)
        self.assertTrue(offline_signals['no_web'])
        self.assertEqual(strategy.select_guides(offline_msg), ())
        offline_ctx = strategy.build_context(offline_msg)
        self.assertIn('当前轮约束：用户已要求不联网或仅基于给定材料作答', offline_ctx)
        self.assertNotIn('可选中文来源导航', offline_ctx)
        self.assertNotIn('cninfo.com.cn', offline_ctx)

    def test_visual_entity_comparison_and_model_disambiguation_rules(self):
        # Dormitory / physical space comparison & exact hardware model/generation disambiguation
        dorm_ctx = strategy.build_context('香港中文大学新亚书院知行楼与学思楼宿舍比较，含外观、房间与公共空间')
        self.assertIn('先复用已获取网页的原站图集、figure/figcaption 图注或仓库 README 截图', dorm_ctx)
        self.assertIn('仅当仍存在未覆盖的视觉缺口', dorm_ctx)
        self.assertIn('外观、室内/房间、公共区域、特定角度', dorm_ctx)
        self.assertIn('绝不拿近似产品、相邻代际或错误建筑图充数', dorm_ctx)
        self.assertIn('未经获准视觉能力核验（visual_verified）前，不声称已看清画面细节', dorm_ctx)
        self.assertIn('远端图片失效或不可取回时保留正文、原出处与可用预览并明确标注失败，不暗中换图', dorm_ctx)

        model_guides = strategy.select_guides('辨析消费电子供应链同名传感器具体型号与代际差异，核对官方参数')
        self.assertEqual([g['id'] for g in model_guides], ['product'])
        model_ctx = strategy.build_context('辨析消费电子供应链同名传感器具体型号与代际差异，核对官方参数')
        self.assertIn('核对准确型号代码，不拿近似型号图', model_ctx)

    def test_mixed_tasks_parallel_tool_calls_and_host_scoped_refs(self):
        mixed_msg = [
            {'type': 'text', 'text': '核查 GitHub 开源仓库 PR 状态与界面截图，同时对比上市公司财报和社区体验反馈'},
            {'type': 'image_url', 'image_url': 'https://example.invalid/private-handle.png'},
        ]
        guides = strategy.select_guides(mixed_msg)
        self.assertEqual(len(guides), 2)
        mixed_ctx = strategy.build_context(mixed_msg)
        # Parallel tool calls rule: only when runtime supports concurrent calls and tasks are independent
        self.assertIn('并发调用仅在当前运行时支持并发工具调用（parallel tool calls）且各调用彼此独立', mixed_ctx)
        self.assertIn('只支持单次调用的运行时，必须逐条按序调用', mixed_ctx)
        self.assertIn('不要向工具塞入 schema 没有的 queries、domains、recency 等参数', mixed_ctx)
        # Concrete host-issued refs (src:, img:, evd:) and separation of prose citations vs image provenance
        self.assertIn('来源 src:...、图片 img:...、已读证据 evd:...', mixed_ctx)
        self.assertIn('将正文事实引用（src:... / evd:...）与图片承载出处（img:... 及其 source_ref）分开', mixed_ctx)
        self.assertIn('严禁猜测或拼凑图片/网页 URL，不要自造 src:/img:/evd: 引用 ID', mixed_ctx)
        # Never stringify or echo attachment URLs or user message text
        self.assertNotIn('private-handle.png', mixed_ctx)
        self.assertNotIn('example.invalid', mixed_ctx)

    def test_followup_continuity_and_scoped_ref_detection_without_user_echo(self):
        inline_followup = '基于上一轮 [cite:src:8b3d1e920a7c] 和 [ref:img:4f8a2c109e11]. 请继续核实室内双人间书桌尺寸'
        signals = strategy.inspect_turn_signals(inline_followup)
        self.assertTrue(signals['has_scoped_refs'])
        followup_ctx = strategy.build_context(inline_followup)
        self.assertIn('当前轮追问提示：输入已关联会话内可信引用（src:/img:/evd:）', followup_ctx)
        self.assertIn('优先复用已读结果、位置与已选图片', followup_ctx)
        # Privacy/injection boundary: never echo user message or ref IDs into context
        self.assertNotIn('8b3d1e920a7c', followup_ctx)
        self.assertNotIn('4f8a2c109e11', followup_ctx)
        self.assertNotIn('书桌尺寸', followup_ctx)

        # Structured mimi:evidence-followup payload with selected_refs + evd: ref
        structured_followup = {
            'prompt_hint': '补充核查该条款修订说明',
            'selected_refs': ['evd:998877665544', 'src:112233445566'],
            'entity': '知行楼',
        }
        self.assertTrue(strategy.inspect_turn_signals(structured_followup)['has_scoped_refs'])
        structured_ctx = strategy.build_context(structured_followup)
        self.assertIn('当前轮追问提示：输入已关联会话内可信引用（src:/img:/evd:）', structured_ctx)
        self.assertNotIn('998877665544', structured_ctx)
        self.assertNotIn('知行楼', structured_ctx)

        # Plain URLs, domain-like tokens, and assistant-only history must NOT falsely trigger has_scoped_refs
        for non_ref in (
            '请先读取 https://www.stats.gov.cn/sj/zxfb/202505/t20250516_1959826.html',
            '查询 src:example.com 与 src:https://gov.cn 的格式',
            [
                {'role': 'assistant', 'content': '上一轮展示了 [ref:img:4f8a2c109e11]'},
                {'role': 'user', 'content': '换个话题，查 2024 年全国人口普查统计'},
            ],
        ):
            with self.subTest(non_ref=non_ref):
                self.assertFalse(strategy.inspect_turn_signals(non_ref)['has_scoped_refs'])

    def test_strict_user_source_and_language_restrictions(self):
        restricted_prompts = (
            '禁止中文来源，请核查最新的货币政策条例与失业率统计数据',
            '只用英文来源核查这家上市公司的年报业绩与招股资料',
            'Compare GDP statistics and policy regulations using English sources only, no Chinese sources.',
            'Check annual report earnings and research papers; exclude Chinese websites.',
        )
        for prompt in restricted_prompts:
            with self.subTest(prompt=prompt):
                signals = strategy.inspect_turn_signals(prompt)
                self.assertTrue(signals['no_chinese_sources'])
                self.assertEqual(strategy.select_guides(prompt), ())
                ctx = strategy.build_context(prompt)
                self.assertIn('当前轮约束：用户已排除中文来源或限定英文信源', ctx)
                self.assertNotIn('可选中文来源导航', ctx)
                self.assertNotIn('gov.cn', ctx)
                self.assertNotIn('stats.gov.cn', ctx)
                self.assertNotIn('cninfo.com.cn', ctx)

        # Reply-language instruction != source-language restriction: keep Chinese primary-source guides!
        reply_en_prompt = '请用英文回答国家统计局 2024 年 GDP 与失业率统计口径'
        reply_signals = strategy.inspect_turn_signals(reply_en_prompt)
        self.assertFalse(reply_signals['no_chinese_sources'])
        guides = strategy.select_guides(reply_en_prompt)
        self.assertEqual([g['id'] for g in guides], ['statistics'])
        self.assertIn('stats.gov.cn', strategy.build_context(reply_en_prompt))

    def test_policy_9000_char_limit_and_boundary_enforcement(self):
        self.assertEqual(strategy._MAX_POLICY_CHARS, 9000)
        actual_policy = strategy._policy()
        self.assertGreater(len(actual_policy), 500)
        self.assertLessEqual(len(actual_policy), 9000)

        # Worst-case full build_context (policy + 2 longest guides + turn reminders) stays compact
        worst_msg = '纯文字回答，不要配图：结合 [cite:src:8b3d1e920a7c] 核查政策法规与上市公司财报统计'
        full_ctx = strategy.build_context(worst_msg)
        self.assertLessEqual(len(full_ctx), 9000)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            guides_src = (_PLUGIN_DIR / 'source_guides.json').read_text(encoding='utf-8')
            (tmp_root / 'source_guides.json').write_text(guides_src, encoding='utf-8')

            with patch.object(strategy, '_ROOT', tmp_root):
                # Exact 9000 chars succeeds
                (tmp_root / 'policy.md').write_text('策' * 9000 + '\n', encoding='utf-8')
                strategy._policy.cache_clear()
                self.assertEqual(len(strategy._policy()), 9000)

                # 9001 chars raises ValueError and pre_llm_call fails open
                (tmp_root / 'policy.md').write_text('策' * 9001, encoding='utf-8')
                strategy._policy.cache_clear()
                with self.assertRaisesRegex(ValueError, 'invalid_search_policy'):
                    strategy._policy()
                strategy._policy.cache_clear()
                self.assertIsNone(strategy.pre_llm_call(user_message='policy'))

                # Empty/whitespace policy raises ValueError and pre_llm_call fails open
                (tmp_root / 'policy.md').write_text('   \n\t  ', encoding='utf-8')
                strategy._policy.cache_clear()
                with self.assertRaisesRegex(ValueError, 'invalid_search_policy'):
                    strategy._policy()
                strategy._policy.cache_clear()
                self.assertIsNone(strategy.pre_llm_call(user_message='policy'))

    def test_source_guides_validation_hook_disable_and_readme_contract(self):
        guides = strategy._guides()
        self.assertEqual(len(guides), 6)
        registered = {}

        class Ctx:
            def register_hook(self, name, fn):
                registered[name] = fn

        strategy.register(Ctx())
        self.assertIn('pre_llm_call', registered)
        hook_res = registered['pre_llm_call'](user_message='query API documentation')
        self.assertIsInstance(hook_res, dict)
        self.assertIn('[秘秘搜索策略 v1.1]', hook_res['context'])

        for flag in ('1', 'true', 'YES', ' 1 '):
            with patch.dict(os.environ, {'MIMI_SEARCH_STRATEGY_DISABLED': flag}):
                self.assertIsNone(strategy.pre_llm_call(user_message='policy'))

        with patch.object(strategy, '_policy', side_effect=OSError('missing')):
            self.assertIsNone(strategy.pre_llm_call(user_message='policy'))

        # Invalid source_guides domain is rejected and fails open at hook boundary
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / 'policy.md').write_text('[秘秘搜索策略 v1.1]\n规则', encoding='utf-8')
            bad_guides = {
                'version': 1,
                'guides': [{
                    'id': 'bad',
                    'label': 'bad',
                    'keywords': ['policy'],
                    'domains': ['https://gov.cn/path'],
                    'advice': 'invalid domain format',
                }],
            }
            (tmp_root / 'source_guides.json').write_text(json.dumps(bad_guides), encoding='utf-8')
            with patch.object(strategy, '_ROOT', tmp_root):
                strategy._policy.cache_clear()
                strategy._guides.cache_clear()
                with self.assertRaisesRegex(ValueError, 'invalid_source_domain'):
                    strategy._guides()
                strategy._guides.cache_clear()
                self.assertIsNone(strategy.pre_llm_call(user_message='policy'))

        # Pinned external inspection markers in README.md remain intact
        readme = (_PLUGIN_DIR / 'README.md').read_text(encoding='utf-8')
        self.assertIn('/c07501ec411b5364e5b12b7258c25a6a4c758545/tools/web_tools.py', readme)
        self.assertIn('web_search(query, limit)', readme)


if __name__ == '__main__':
    unittest.main()

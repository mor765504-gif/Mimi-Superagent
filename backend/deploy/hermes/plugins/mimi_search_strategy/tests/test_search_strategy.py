"""Unit tests for mimi_search_strategy policy, source guides, and observer hook."""
import os
import unittest
from unittest.mock import patch

import mimi_search_strategy as strategy


class SearchStrategyTests(unittest.TestCase):
    def test_policy_preserves_citation_and_readback_rules(self):
        ctx = strategy.build_context('请帮我核查一下最新的政策条例和公开引用')
        self.assertIn('秘秘搜索策略 v1', ctx)
        self.assertIn('web_search 返回的标题、摘要与来源链接是候选；不能说已经读了原文', ctx)
        self.assertIn('引用实际得到的 URL、文档位置或宿主来源标识', ctx)
        self.assertIn('内地政策与法规', ctx)
        self.assertIn('gov.cn', ctx)

    def test_select_guides_bounds_to_two_and_accepts_content_blocks(self):
        guides = strategy.select_guides([
            {'type': 'text', 'text': '核查上市公司财报、国家统计局 GDP 失业率、以及学术论文'},
            {'type': 'image_url', 'image_url': 'https://example.invalid/private.png'},
        ])
        self.assertEqual(len(guides), 2)

    def test_pre_llm_call_respects_disable_flag_and_register(self):
        registered = {}

        class Ctx:
            def register_hook(self, name, fn):
                registered[name] = fn

        strategy.register(Ctx())
        self.assertIn('pre_llm_call', registered)
        hook_res = registered['pre_llm_call'](user_message='query API documentation')
        self.assertIsInstance(hook_res, dict)
        self.assertIn('秘秘搜索策略 v1', hook_res['context'])

        with patch.dict(os.environ, {'MIMI_SEARCH_STRATEGY_DISABLED': '1'}):
            self.assertIsNone(strategy.pre_llm_call(user_message='policy'))

    def test_pre_llm_call_fails_open_on_missing_policy(self):
        with patch.object(strategy, '_policy', side_effect=OSError('missing')):
            self.assertIsNone(strategy.pre_llm_call(user_message='policy'))


if __name__ == '__main__':
    unittest.main()

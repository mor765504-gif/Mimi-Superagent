import importlib.util
import json
from pathlib import Path
import unittest


def load_policy():
    spec = importlib.util.spec_from_file_location('r1_policy', Path(__file__).parents[1] / 'policy.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ALL = dict(delegate_task=True, delegate_model='claude-opus-5-5',
           delegate_fallback_silent=False, research_export=True, web_search=True, scholar_raw=True)
SESSION = dict(provider='openrouter', model='deepseek/deepseek-v4-flash')


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy()

    def test_semantic_rules_and_current_model(self):
        text = self.policy.capability_statement(ALL, SESSION)
        for part in ('openrouter', SESSION['model'], '多来源', '文献综述', '研究设计',
                     '用户指定当前模型时不委派', 'Opus 不可用时如实说明',
                     'research_export', '不重新研究', '已有结果', '预算', '权限'):
            self.assertIn(part, text)
        self.assertLessEqual(len(text), 4000)
        for pattern in ('综述|', 'opus|claude', '触发关键词'):
            self.assertNotIn(pattern, text)

    def test_delegate_unavailable_or_model_unknown(self):
        for changes in (dict(delegate_task=False), dict(delegate_model=None)):
            with self.subTest(changes=changes):
                text = self.policy.capability_statement(dict(ALL, **changes), SESSION)
                self.assertIn('当前不可用', text)
                self.assertNotIn('研究助手（Claude Opus', text)
                self.assertNotIn('可以调用 delegate_task', text)

    def test_other_tools_unavailable_are_not_named(self):
        text = self.policy.capability_statement(dict(ALL, research_export=False, web_search=False,
                                                      scholar_raw=False), SESSION)
        for name in ('research_export', 'web_search', 'mcp__scholar_raw__'):
            self.assertNotIn(name, text)
        self.assertGreaterEqual(text.count('当前不可用'), 3)

    def test_absent_capabilities_and_unknown_session(self):
        text = self.policy.capability_statement({}, {})
        self.assertIn('未知', text)
        self.assertNotIn('delegate_task', text)

    def test_bound_even_with_long_host_model(self):
        self.assertLessEqual(len(self.policy.capability_statement(ALL, dict(model='x' * 5000))), 4000)

    def test_fallback_configuration(self):
        sample = dict(provider='anthropic', model='claude-opus-5-5',
                      fallback_providers=[dict(provider='openrouter', model='deepseek/deepseek-v4-flash')])
        self.assertTrue(self.policy.delegation_fallback_is_silent(sample))
        self.assertFalse(self.policy.delegation_fallback_is_silent(dict(sample, fallback_providers=[])))
        self.assertFalse(self.policy.delegation_fallback_is_silent(dict(sample, fallback_providers=[
            dict(provider='anthropic', model='claude-opus-5-5')])))
        self.assertFalse(self.policy.delegation_fallback_is_silent({}))

    def test_actual_model_annotation_preserves_original(self):
        raw = json.dumps(dict(results=[dict(model='deepseek/deepseek-v4-flash', summary='synthetic')]))
        result = self.policy.annotate_delegate_result(raw, ALL['delegate_model'])
        self.assertTrue(result.startswith(raw))
        self.assertIn('本次实际由 deepseek/deepseek-v4-flash 完成，不是 claude-opus-5-5', result)

    def test_same_unknown_and_invalid_results_unchanged(self):
        for raw, expected in ((json.dumps(dict(results=[dict(model=ALL['delegate_model'])])), ALL['delegate_model']),
                              ('not json', ALL['delegate_model']), ('{}', ALL['delegate_model']),
                              ('null', ALL['delegate_model']), ('{"results": [null, {}]}', ALL['delegate_model']),
                              ('{"model": "deepseek"}', None)):
            self.assertIsNone(self.policy.annotate_delegate_result(raw, expected))

    def test_batch_and_single_entry(self):
        for payload in ([dict(model='deepseek'), dict(model=ALL['delegate_model'])], dict(model='deepseek')):
            self.assertIn('本次实际由 deepseek 完成', self.policy.annotate_delegate_result(
                json.dumps(payload), ALL['delegate_model']))


if __name__ == '__main__':
    unittest.main()

import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[5]
spec = importlib.util.spec_from_file_location('r1_school_ingress', ROOT / 'deploy/hermes/plugins/school_ingress/__init__.py')
school = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = school
spec.loader.exec_module(school)


class SchoolSemanticTests(unittest.TestCase):
    def test_keyword_router_deleted_and_all_turns_equal(self):
        for name in ('_RESEARCH_INTENT', '_RESEARCH_ROUTE', '_research_route', '_CAPABILITY'):
            self.assertFalse(hasattr(school, name), name)
        with patch.object(school, '_learning_context', return_value=None):
            for text in ('帮我做一个平台劳动的文献综述', 'Draft a literature review', '你能调用opus了吗',
                         '把这个问题从几个角度系统查一下证据', '今天学到哪了'):
                self.assertIsNone(school.pre_llm_call(user_message=text))

    def test_semantic_delegation_has_no_keyword_precondition(self):
        self.assertIsNone(school.pre_tool_call(tool_name='delegate_task',
                                              args={'goal': '把这个问题从几个角度系统查一下证据'}))

    def test_learning_context_preserved(self):
        with patch.object(school, '_learning_context', return_value={'context': 'synthetic learning'}) as learning:
            self.assertEqual(school.pre_llm_call(user_message='hello', turn_id='synthetic'),
                             {'context': 'synthetic learning'})
            learning.assert_called_once_with(user_message='hello', turn_id='synthetic')

    def test_opus_export_does_not_inject_delegation(self):
        with patch.object(school, '_learning_context', return_value=None):
            self.assertIsNone(school.pre_llm_call(user_message='用opus把刚才的结果导出发我'))

    def test_tool_allowlist_is_unchanged(self):
        for tool in ('terminal', 'browser_navigate', 'mcp__scholar_raw_evil', 'web_search_x', 'tool_call'):
            self.assertEqual(school.pre_tool_call(tool_name=tool, args={})['action'], 'block')
        for tool in ('web_search', 'delegate_task', 'mcp__research_export__research_export'):
            self.assertIsNone(school.pre_tool_call(tool_name=tool, args={}))

    def test_learning_requires_current_authenticated_event(self):
        signer = Mock()
        with (patch.object(school, 'signer', return_value=signer),
              patch.object(school, '_current_event', side_effect=ValueError('synthetic no event')) as current):
            self.assertEqual(school.pre_tool_call(tool_name='get_learning_progress',
                                                 args={'enrollment_id': 'synthetic'})['action'], 'block')
            current.assert_called_once_with()
            signer.issue.assert_not_called()

    def test_school_hook_registration_preserved(self):
        calls = []
        class Ctx:
            def register_hook(self, name, callback):
                calls.append((name, callback))
        school.register(Ctx())
        self.assertEqual([name for name, _ in calls],
                         ['pre_gateway_dispatch', 'pre_command', 'pre_llm_call', 'pre_tool_call'])


if __name__ == '__main__':
    unittest.main()

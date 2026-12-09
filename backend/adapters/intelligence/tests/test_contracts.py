import unittest
from adapters.intelligence import Budget, ExecutionContext, ExecutionRequest, ExecutionResult, Status, ClientConfig
from adapters.intelligence.policy import ReadTool, ReadToolRegistry, check_schema

SCHEMA = {'type': 'object', 'properties': {'answer': {'type': 'string'}},
          'required': ['answer'], 'additionalProperties': False}
ARGS = {'type': 'object', 'properties': {'query': {'type': 'string'}},
        'required': ['query'], 'additionalProperties': False}


def req(**changes):
    values = dict(execution_id='exec-test', workflow_id='wf-test', task_kind='source_extract',
                  policy_role='cheap_semantic', input_payload={'text': 'test'}, source_refs=(),
                  output_schema=SCHEMA, budget=Budget())
    values.update(changes)
    return ExecutionRequest(**values)


class ContractsTests(unittest.TestCase):
    def test_tool_choice_contract(self):
        for choice in (None, 'auto', 'required', {'type': 'function', 'function': {'name': 'lookup'}}):
            self.assertEqual(req(tool_choice=choice).tool_choice, choice)
        for choice in ('none', 'lookup', [], 1, {}, {'type': 'function', 'function': {'name': ''}},
                       {'type': 'function', 'function': {'name': 'lookup', 'extra': True}}):
            with self.subTest(choice=choice), self.assertRaises(ValueError):
                req(tool_choice=choice)

    def test_closed_task_and_status(self):
        with self.assertRaises(ValueError):
            req(task_kind='invented')
        with self.assertRaises(ValueError):
            ExecutionResult('e', 'success')
        self.assertEqual(ExecutionResult('e', 'completed').status, Status.COMPLETED)

    def test_bad_budgets(self):
        for changes in ({'model_calls': 0}, {'model_calls': True}, {'local_calls': -1},
                        {'output_tokens': 8193}, {'builtin_calls': 1}, {'timeout_seconds': float('nan')},
                        {'timeout_seconds': 0}, {'model_calls': 9}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Budget(**changes)

    def test_config_explicit_no_routing(self):
        for model in ('', 'openrouter/auto', 'OPENROUTER/AUTO', 'x,y', ' x', ['x']):
            with self.subTest(model=model), self.assertRaises(ValueError):
                ClientConfig(model, 'fake-key')
        config = ClientConfig.from_env({'LUNA_MODEL': 'test/model', 'OPENROUTER_API_KEY': 'fake-key'})
        self.assertNotIn('fake-key', repr(config))
        self.assertEqual(config.model, 'test/model')
        with self.assertRaises(ValueError):
            ClientConfig.from_env({})
        with self.assertRaises(ValueError):
            ClientConfig('test/model', 'fake-key', 'https://user:pass@example.test')

    def test_authority_cannot_be_injected(self):
        context = ExecutionContext('host-owner', 'host-profile', 'host-scope', frozenset({'lookup'}))
        tools = ReadToolRegistry([ReadTool('lookup', 'lookup', ARGS, lambda a, c: None)])
        for field in ('owner', 'profile', 'chat', 'path', 'file_path', 'permissions'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                tools.prepare('lookup', '{"query":"ok","%s":"evil"}' % field, context)
        with self.assertRaises(TypeError):
            ExecutionContext(**{'owner': 'evil', 'profile': 'evil', 'task_scope': 'evil', 'file_path': '/tmp/x'})
        with self.assertRaises(ValueError):
            tools.prepare('lookup', '{"query":1}', context)
        with self.assertRaises(ValueError):
            tools.prepare('lookup', '{"query":"a","query":"b"}', context)

    def test_strict_schema_subset(self):
        for schema in ({'type': 'object', 'properties': {'x': {'type': 'string'}}, 'additionalProperties': False},
                       {'type': 'string', 'properties': {}}, {'type': 'string', 'pattern': '^x'}, {'type': 'array'}, {'type': ['null', 'string']}):
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                check_schema(schema)
        with self.assertRaises(ValueError):
            ReadToolRegistry([ReadTool('send', 'send', ARGS, lambda a, c: None, read_only=False)])

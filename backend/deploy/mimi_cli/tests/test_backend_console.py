"""Presentation-only tests for the operator console (no Core, provider or UI)."""
import io
import json
import unittest
from unittest.mock import patch

from deploy.mimi_cli import console


class Terminal(io.StringIO):
    def isatty(self):
        return True


class ConsoleTests(unittest.TestCase):
    def test_interactive_window_routes_through_existing_backend_cli(self):
        entered = Terminal('help\nlist\ncall get_tasks {}\nexit\n')
        output = Terminal()
        seen = []

        def backend(argv, *, client_factory=None, out=None):
            seen.append(list(argv))
            if argv[0] == 'list':
                payload = {'contract': 'mimi-backend-cli/1', 'operations': ['get_tasks']}
            else:
                payload = {'contract': 'mimi-backend-cli/1', 'operation': 'get_tasks',
                           'response': {'status': 'ok', 'data': {'undated': []}}}
            out.write(json.dumps(payload))
            return 0

        with patch.object(console.backend_ops, 'main', side_effect=backend):
            result = console.run('/private/mimi', input_stream=entered, output=output)
        self.assertEqual(result, 0)
        self.assertEqual(seen, [
            ['list', '--state-root', '/private/mimi'],
            ['call', 'get_tasks', '--args-json', '{}', '--state-root', '/private/mimi'],
        ])
        self.assertIn('已返回', output.getvalue())
        self.assertIn('当前授权工具：1 项', output.getvalue())
        self.assertNotIn('/private/mimi', output.getvalue())

    def test_authorization_is_not_cached_between_list_and_call(self):
        entered = Terminal('list\ncall get_tasks\nexit\n')
        output = Terminal()

        def backend(argv, *, client_factory=None, out=None):
            if argv[0] == 'list':
                out.write(json.dumps({'operations': ['get_tasks']}))
                return 0
            out.write(json.dumps({'state': 'refused',
                                  'reason': 'operation_not_reviewed_or_currently_authorized'}))
            return 2

        with patch.object(console.backend_ops, 'main', side_effect=backend) as invoked:
            self.assertEqual(console.run('/private/mimi', input_stream=entered, output=output), 0)
        self.assertEqual(invoked.call_count, 2)
        self.assertIn('operation_not_reviewed_or_currently_authorized', output.getvalue())
        self.assertNotIn('[已返回]', output.getvalue())

    def test_invalid_commands_never_invoke_backend(self):
        entered = Terminal('call\ncall get_tasks not_json\nunknown\nexit\n')
        output = Terminal()
        with patch.object(console.backend_ops, 'main') as backend:
            self.assertEqual(console.run('/private/mimi', input_stream=entered, output=output), 0)
        backend.assert_not_called()
        self.assertIn('[未知命令]', output.getvalue())

    def test_non_tty_refuses_without_reading_binding_or_core(self):
        entered = io.StringIO('call get_tasks\n')
        output = io.StringIO()
        with patch.object(console.backend_ops, 'main') as backend:
            self.assertEqual(console.run('/private/mimi', input_stream=entered, output=output), 2)
        backend.assert_not_called()
        self.assertIn('TTY', output.getvalue())

    def test_file_arguments_preserved_and_stdin_not_reused_for_json(self):
        entered = Terminal('call get_tasks @/private/args.json\nexit\n')
        output = Terminal()
        with patch.object(console.backend_ops, 'main', return_value=0) as backend:
            # The mocked result is empty, so the view reports invalid output.
            self.assertEqual(console.run('/private/mimi', input_stream=entered, output=output), 0)
        self.assertEqual(backend.call_args.args[0], [
            'call', 'get_tasks', '--args-file', '/private/args.json',
            '--state-root', '/private/mimi',
        ])
        self.assertIn('invalid_cli_output', output.getvalue())

    def test_business_failure_never_rendered_as_success(self):
        entered = Terminal('call get_tasks\nexit\n')
        output = Terminal()

        def backend(argv, *, client_factory=None, out=None):
            out.write(json.dumps({'operation': 'get_tasks',
                                  'response': {'status': 'error', 'capability_outcome': 'unknown'}}))
            return 1

        with patch.object(console.backend_ops, 'main', side_effect=backend):
            self.assertEqual(console.run('/private/mimi', input_stream=entered, output=output), 0)
        self.assertIn('[未完成]', output.getvalue())
        self.assertNotIn('[已返回]', output.getvalue())


if __name__ == '__main__':
    unittest.main()

"""Isolated CLI contract checks. All service clients below are fakes."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.mimi_cli import backend_ops as cli


class Client:
    instances = []
    visible = ['get_tasks', 'record_task', 'record_subscription']
    response = {'status': 'ok', 'data': {'tasks': []}, 'capability_outcome': 'ok'}

    def __init__(self, socket_path, *, binding_ref):
        self.socket_path, self.ref = socket_path, binding_ref
        self.called = []
        self.instances.append(self)

    def tool_discovery(self):
        return list(self.visible)

    def tool(self, name, args):
        self.called.append((name, args))
        return dict(self.response)


class CLIContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mimi-backend-cli-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'owner'
        self.root.mkdir(mode=0o700)
        self.authority = self.root / 'authority'
        self.authority.mkdir(mode=0o700)
        self.binding = self.authority / 'native-binding.json'
        self.binding.write_text(json.dumps({'contexts': {'owner': {
            'socket': str(self.root / 'core.sock'), 'reference': 'X' * 43}}}))
        self.binding.chmod(0o600)
        self.surfaces = (
            ('get_tasks', 'record_task', 'record_subscription', 'get_memory'),
            frozenset(('get_tasks', 'record_task')),
            {'get_tasks': ('assistant', 'get_tasks'), 'record_task': ('assistant', 'record_task')},
            {'get_tasks': 'P0', 'record_task': 'P0', 'record_subscription': 'P0'},
            ('ui26_groups', 'ui26_approval'), ('enterprise_finance',),
        )
        self.patch_surface = patch.object(cli, '_surface', return_value=self.surfaces)
        self.patch_surface.start()
        self.addCleanup(self.patch_surface.stop)
        Client.instances.clear()
        Client.visible = ['get_tasks', 'record_task', 'record_subscription']
        Client.response = {'status': 'ok', 'data': {'tasks': []}, 'capability_outcome': 'ok'}

    def run_cli(self, *args):
        output = io.StringIO()
        code = cli.main(args, client_factory=Client, out=output)
        return code, json.loads(output.getvalue())

    def test_catalog_is_never_an_availability_claim(self):
        code, result = self.run_cli('catalog')
        self.assertEqual(code, 0)
        self.assertEqual(result['evidence_scope'], 'checkout_code_inventory_not_runtime_health')
        self.assertEqual(result['core_tools'][2]['cli_policy'], 'not_exposed')
        self.assertEqual(result['host_only'][0]['cli_policy'], 'not_exposed')
        self.assertFalse(Client.instances)

    def test_list_intersects_reviewed_and_current_authority(self):
        code, result = self.run_cli('list', '--state-root', str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(result['operations'], ['get_tasks', 'record_task'])
        self.assertEqual(Client.instances[0].ref, 'X' * 43)

    def test_valid_authorized_core_call_uses_existing_client(self):
        code, result = self.run_cli('call', 'record_task', '--state-root', str(self.root),
                                    '--args-json', '{"title":"test"}')
        self.assertEqual(code, 0)
        self.assertEqual(Client.instances[0].called, [('record_task', {'title': 'test'})])
        self.assertEqual(result['response']['status'], 'ok')

    def test_not_reviewed_write_refuses_before_call(self):
        code, result = self.run_cli('call', 'record_subscription', '--state-root', str(self.root))
        self.assertEqual(code, 2)
        self.assertEqual(result['reason'], 'operation_not_reviewed_or_currently_authorized')
        self.assertFalse(Client.instances[0].called)

    def test_stale_authority_refuses(self):
        Client.visible = []
        code, result = self.run_cli('call', 'get_tasks', '--state-root', str(self.root))
        self.assertEqual(code, 2)
        self.assertFalse(Client.instances[0].called)

    def test_duplicate_json_keys_never_reach_core(self):
        code, result = self.run_cli('call', 'get_tasks', '--state-root', str(self.root),
                                    '--args-json', '{"a":1,"a":2}')
        self.assertEqual(code, 2)
        self.assertEqual(result['reason'], 'duplicate_json_key')
        self.assertFalse(Client.instances[0].called)

    def test_world_readable_binding_refuses_before_client(self):
        self.binding.chmod(0o644)
        code, result = self.run_cli('list', '--state-root', str(self.root))
        self.assertEqual(code, 2)
        self.assertEqual(result['reason'], 'private_owned_runtime_path_required')
        self.assertFalse(Client.instances)

    def test_symlink_binding_refuses_before_client(self):
        target = self.authority / 'original.json'
        self.binding.rename(target)
        self.binding.symlink_to(target)
        code, result = self.run_cli('list', '--state-root', str(self.root))
        self.assertEqual(code, 2)
        self.assertFalse(Client.instances)

    def test_ref_socket_must_match_private_runtime(self):
        self.binding.write_text(json.dumps({'contexts': {'owner': {
            'socket': '/tmp/wrong.sock', 'reference': 'X' * 43}}}))
        code, result = self.run_cli('list', '--state-root', str(self.root))
        self.assertEqual(code, 2)
        self.assertEqual(result['reason'], 'native_binding_invalid')
        self.assertFalse(Client.instances)

    def test_unknown_business_result_is_not_success(self):
        Client.response = {'status': 'unknown', 'data': None}
        code, result = self.run_cli('call', 'get_tasks', '--state-root', str(self.root))
        self.assertEqual(code, 1)
        self.assertEqual(result['response']['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()

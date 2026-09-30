import importlib.util
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'check_socket_access.py'


class AccessTests(unittest.TestCase):
    def load(self):
        spec = importlib.util.spec_from_file_location('p34_socket_check', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_missing_socket_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.load().check_access(Path(root).resolve() / 'missing.sock')
            self.assertFalse(result['ok'])
            self.assertIn('socket_missing', result['failures'])

    def test_regular_file_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve() / 'core.sock'
            path.write_text('synthetic')
            module = self.load()
            self.assertIn('not_socket', module.check_access(path)['failures'])
            link = Path(root).resolve() / 'link.sock'
            link.symlink_to(path)
            self.assertIn('symlink', module.check_access(link)['failures'])

    def test_optional_probe_connects_without_sending_or_changing_permissions(self):
        module = self.load()
        with patch.object(module, 'metadata_checks', return_value=([], [])), \
                patch.object(module.socket, 'socket') as factory:
            result = module.check_access(Path('/synthetic/core.sock'), connect=True)
            self.assertTrue(result['ok'])
            factory.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
            peer = factory.return_value.__enter__.return_value
            peer.connect.assert_called_once_with('/synthetic/core.sock')
            peer.send.assert_not_called()
            peer.sendall.assert_not_called()

    def test_permission_denied_is_reported_without_claiming_acl_acceptance(self):
        module = self.load()
        with patch.object(module, 'metadata_checks', return_value=([], [])), \
                patch.object(module.socket, 'socket') as factory:
            factory.return_value.__enter__.return_value.connect.side_effect = PermissionError('fixture')
            result = module.check_access(Path('/synthetic/core.sock'), connect=True)
            self.assertFalse(result['ok'])
            self.assertIn('connect_permission_denied', result['failures'])
            self.assertFalse(result['acl_audited'])

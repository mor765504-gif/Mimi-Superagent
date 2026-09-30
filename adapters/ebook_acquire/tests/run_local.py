"""Run P4 and its existing Store seam tests with outbound TCP/DNS tripwires."""
import socket
import unittest
from unittest.mock import patch


def main():
    modules = ['core.tests.test_ebook_resources', 'core.tests.test_ebook_flow',
               'adapters.ebook_acquire.tests.test_identity_sources',
               'adapters.resources.tests.test_resources', 'core.tests.test_store']
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')), \
         patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden')), \
         patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS forbidden')):
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())

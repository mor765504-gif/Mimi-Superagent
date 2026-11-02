import unittest
from unittest.mock import patch
from types import SimpleNamespace

from adapters.ebook_acquire.mcp_server import EbookMCPServer
from adapters.resources.pdf_verify import require_pdf_dependency


class StartupDependencyTests(unittest.TestCase):
    def test_mcp_startup_fails_clearly_when_pypdf_is_missing(self):
        with patch('adapters.resources.pdf_verify.importlib.import_module', side_effect=ImportError('private detail')):
            with self.assertRaisesRegex(RuntimeError, r'missing pypdf==6\.14\.2'):
                EbookMCPServer.from_core('unused', sources=[])

    def test_rejects_an_untested_pdf_parser_version(self):
        with patch('adapters.resources.pdf_verify.importlib.import_module',
                   return_value=SimpleNamespace(__version__='0.0.0')):
            with self.assertRaisesRegex(RuntimeError, r'pypdf==6\.14\.2'):
                require_pdf_dependency()

    def test_pinned_parser_allows_startup_without_network(self):
        server = EbookMCPServer.from_core('unused', sources=[])
        self.assertIsInstance(server, EbookMCPServer)


if __name__ == '__main__':
    unittest.main()

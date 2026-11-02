"""Portable argument binding checks; full authority is covered by the UDS fixture."""
import hashlib
import json
import unittest
from types import SimpleNamespace

from deploy.mimi_cli.native_import_approval import NativeImportApprovalPort


class ProcessingScopeTest(unittest.TestCase):
    def test_ticket_must_bind_the_exact_pages_and_document(self):
        native = dict(selector='native')
        ref = dict(sha256='a' * 64)
        row = dict(pages=(44,), document_id='doc', processing=None)
        arguments = dict(material_ref=ref, pages=[44], document_id='doc')
        digest = hashlib.sha256(json.dumps(arguments, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        binding = dict(material_ref=ref, operation='parse_document', arguments_sha256=digest)
        row['processing'] = dict(ticket='ticket', binding=binding, action='release')
        processing = SimpleNamespace(_ticket=lambda ticket, actual: dict(source_binding=native, actions=('release',)))
        port = NativeImportApprovalPort(bindings=SimpleNamespace(material_authority=SimpleNamespace(processing=processing)), materials=None)
        self.assertTrue(port._processing_valid(row, native, ref))
        row['pages'] = (43,)
        self.assertFalse(port._processing_valid(row, native, ref))
        row['pages'] = (44,)
        row['document_id'] = 'other'
        self.assertFalse(port._processing_valid(row, native, ref))


if __name__ == '__main__':
    unittest.main()

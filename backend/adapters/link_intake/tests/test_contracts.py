import unittest
from dataclasses import replace
from adapters.capability_contracts import ContractError
from adapters.link_intake.contracts import Candidate, LinkResolution

NOW = '2026-10-07T00:00:00+00:00'
END = '2026-10-07T01:00:00+00:00'

def resolution(access='public'):
    candidate = Candidate('original', 'document', 'application/pdf', 'sample.pdf', 'locator:sample', END)
    return LinkResolution('fixture', 'item', 'https://example.org/item', 'document', None, None,
                          None, access, NOW, END, (candidate,))

class ContractsTests(unittest.TestCase):
    def test_roundtrip_and_resolution_has_no_material_identity(self):
        r = resolution('private')
        self.assertEqual(LinkResolution.from_dict(r.to_dict()), r)
        self.assertFalse({'sha256','blob_ref','material_ref'} & set(r.to_dict()))
        self.assertEqual(r.access, 'private')

    def test_unknown_missing_fields_and_pre_fetch_identity_rejected(self):
        for key in ('sha256','blob_ref','owner','credential_ref','headers','authorization'):
            for target in ('resolution', 'candidate'):
                data = resolution().to_dict()
                row = data if target == 'resolution' else data['candidates'][0]
                row[key] = 'secret'
                with self.subTest(key=key, target=target), self.assertRaises(ContractError):
                    LinkResolution.from_dict(data)
        data = resolution().to_dict(); del data['access']
        with self.assertRaises(ContractError): LinkResolution.from_dict(data)

    def test_credentials_and_raw_ephemeral_urls_rejected(self):
        for url in ('https://u:p@example.org/a','https://example.org/?token=secret',
                    'https://example.org/?X-Amz-Signature=secret', 'file:///tmp/a',
                    'https://example.org/\nheader', 'https://example.org/#secret'):
            with self.subTest(url=url), self.assertRaises(ContractError):
                replace(resolution(), canonical_url=url)
        with self.assertRaises(ContractError):
            replace(resolution().candidates[0], locator='https://example.org/signed')

    def test_strict_types_duplicates_and_expiry_order(self):
        for edits in ({'access':'unknown'}, {'source':'../../x'}, {'source_id':''},
                      {'candidates':()}, {'resolved_at':END}, {'published_at':'yesterday'},
                      {'title':{'token':'private'}}, {'kind':{}}, {'access':True}, {'expires_at':'2026-10-07T01:00:00'},
                      {'candidates':(resolution().candidates[0],)*2}):
            with self.subTest(edits=edits), self.assertRaises(ContractError):
                replace(resolution(), **edits)

    def test_receipt_is_immutable_and_ports_import(self):
        from adapters.link_intake.contracts import Receipt
        from adapters.link_intake.ports import CurrentAuthority, LocatorPort, DerivePort, PublishPort
        receipt=Receipt('publish','unknown',{'originals':[]},reason='delivery_unknown_no_resend')
        with self.assertRaises(TypeError): receipt.result['originals']=[]
        self.assertEqual(receipt.to_dict()['result'],{'originals':[]})
        with self.assertRaises(ContractError): Receipt('publish','success')

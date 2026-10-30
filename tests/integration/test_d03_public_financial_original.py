"""Explicit external-asset proof, excluded from ordinary test discovery."""
import importlib.util
import os
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('public_fixture', Path(__file__).parent/'fixtures/d03_public_financial_fixture.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

class PublicFinancialContract(unittest.TestCase):
    def test_nonempty_output_rejected_without_mutation(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as td:
            path=Path(td)/'existing'; path.mkdir(); sentinel=path/'sentinel'; sentinel.write_bytes(b'preserve')
            with self.assertRaises(FileExistsError): fixture.make_output(path,Path(td))
            self.assertEqual(sentinel.read_bytes(),b'preserve')
            file=Path(td)/'file'; file.write_bytes(b'keep')
            with self.assertRaises(FileExistsError): fixture.make_output(file,Path(td))
            self.assertEqual(file.read_bytes(),b'keep')
            link=Path(td)/'link'; link.symlink_to(Path(td)/'missing')
            with self.assertRaises(FileExistsError): fixture.make_output(link,Path(td))
            self.assertTrue(link.is_symlink())
    @unittest.skipUnless(os.environ.get('D03_PUBLIC_FINANCIAL_PDF'), 'explicit external public PDF not configured')
    def test_pdf_source_extraction(self):
        path=os.environ.get('D03_PUBLIC_FINANCIAL_PDF')
        if not path: raise RuntimeError('D03_PUBLIC_FINANCIAL_PDF required for explicit external asset proof')
        import sys
        backend=Path(os.environ['D03_BACKEND_ROOT']).resolve()
        sys.path[:0]=[str(backend),str(backend/'core')]
        value=fixture.extract_pdf(Path(path))
        self.assertEqual(value['page'],44)
        self.assertEqual(value['year'],'2025')
        self.assertEqual(value['cf_cell']['text'],value['raw_value'])
        self.assertEqual(value['cf_cell']['verification_status'],'unverified')
        self.assertEqual(value['value'],'67535')
        self.assertEqual(value['size'],3644305)
        self.assertEqual(value['sha256'],'2d31534fce2e7cc0a462ebaac864677a465bf0491c9871cd862586e1b0543114')

if __name__=='__main__': unittest.main()

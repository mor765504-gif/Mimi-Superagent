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
    def test_state_fingerprint_detects_same_count_changes(self):
        cols=['key','state','payload','attempt']
        baseline=[('a','complete',b'actual',1),('b','running',None,2)]
        original=fixture.fingerprint_rows(cols,baseline)
        self.assertEqual(original,fixture.fingerprint_rows(cols,list(reversed(baseline))))
        for replacement in ([('a','changed',b'actual',1),baseline[1]],
                            [('a','complete',b'altered',1),baseline[1]],
                            [baseline[0],('b','running',None,3)]):
            self.assertEqual(len(replacement),len(baseline))
            self.assertNotEqual(original,fixture.fingerprint_rows(cols,replacement))

    def test_revision_selection_is_semantic_only(self):
        point=dict(page=44,table=1,row=11,column=4)
        cell=dict(point,document_id='customer:doc',revision='new',text='67535',verification_status='unverified')
        result=fixture.revision_selection([cell],point,'USD','million','2025')
        self.assertEqual(result,[dict(id='revenue',cell=point,currency='USD',unit='million',period='2025')])
        self.assertNotIn('value',result[0])
        with self.assertRaises(ValueError):fixture.revision_selection([cell,cell],point,'USD','million','2025')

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

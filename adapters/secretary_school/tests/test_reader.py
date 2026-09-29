import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from adapters.secretary_school.reader import read_book, ReaderError


def epub_bytes(text='会议准备', second=True):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip')
        z.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
        z.writestr('OPS/book.opf', '<package><manifest><item id="a" href="ch1.xhtml" media-type="application/xhtml+xml"/><item id="b" href="ch2.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/>'+('<itemref idref="b"/>' if second else '')+'</spine></package>')
        z.writestr('OPS/ch1.xhtml', '<html><body><h1>Chapter One</h1><h2>Planning</h2><p>'+text+'</p></body></html>')
        z.writestr('OPS/ch2.xhtml', '<html><body><h1>Chapter Two</h1><p>Record decisions.</p></body></html>')
    return out.getvalue()


def pdf_bytes():
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer=PdfWriter()
    for text in ('Meeting agenda.', 'Record decisions.'):
        page=writer.add_blank_page(width=200,height=200)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        stream=DecodedStreamObject(); stream.set_data(('BT /F1 12 Tf 10 100 Td ('+text+') Tj ET').encode())
        page[NameObject('/Contents')]=writer._add_object(stream)
    out=io.BytesIO(); writer.write(out); return out.getvalue()


class ReaderTests(unittest.TestCase):
    def read(self, data, ext, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/('book.'+ext);path.write_bytes(data)
            return read_book(path, **kwargs)

    def test_pdf_actual_text_physical_indexes(self):
        doc=self.read(pdf_bytes(),'pdf')
        self.assertEqual([u['locator']['page_index'] for u in doc.units],[0,1])
        self.assertIn('Meeting agenda.',doc.units[0]['text'])
        self.assertNotIn('printed_page',doc.units[0]['locator'])
        self.assertEqual(doc.units,self.read(pdf_bytes(),'pdf').units)

    def test_epub_spine_heading_anchor_and_bounded_chunks(self):
        data=epub_bytes('会议准备。'*80)
        doc=self.read(data,'epub',max_chars=120)
        self.assertTrue(len(doc.units)>2)
        self.assertTrue(all(len(u['text'])<=120 for u in doc.units))
        first=doc.units[0]['locator']
        self.assertEqual(first['href'],'OPS/ch1.xhtml')
        self.assertEqual(first['heading_path'],['Chapter One'])
        self.assertIn('text_hash',first)
        self.assertNotIn('page_index',first)
        self.assertEqual(doc.units,self.read(data,'epub',max_chars=120).units)
        self.assertEqual(doc.units[-1]['locator']['spine_index'],1)

    def test_reject_remote_path_malformed_and_oversize(self):
        with self.assertRaises(ReaderError): read_book('https://example.test/a.pdf')
        with self.assertRaises(ReaderError): self.read(b'garbage','epub')
        with self.assertRaises(ReaderError): self.read(b'%PDF-1.4\nbroken', 'pdf')
        with self.assertRaises(ReaderError): self.read(epub_bytes(),'epub',max_bytes=20)

    def test_blank_pdf_not_claimed_readable(self):
        from pypdf import PdfWriter
        out=io.BytesIO();w=PdfWriter();w.add_blank_page(width=100,height=100);w.write(out)
        with self.assertRaises(ReaderError): self.read(out.getvalue(),'pdf')

if __name__=='__main__': unittest.main()

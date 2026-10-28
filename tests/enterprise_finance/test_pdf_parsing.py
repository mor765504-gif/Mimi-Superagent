"""Portable generated fixtures and an opt-in, explicit public-sample check.

Public check: PYTHONPATH=core:. python tests/enterprise_finance/test_pdf_parsing.py
  --sample PDF --gold facts.gold.json --image OUTPUT.png
The two facts are C0's manually checked test references; no general accuracy claim.
"""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from reportlab.pdfgen import canvas
from adapters.enterprise_finance.pdf_parser import (
    MAX_BYTES, PDFExtractionError, PDFFinancialParser, PDFSource,
)


def fixture():
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=(612, 792), pageCompression=0)
    for p in range(2):
        for i in range(8):
            y = 700 - 24 * i
            pdf.drawString(60, y, f"Line{i}")
            pdf.drawString(300, y, str(1000 + p * 100 + i))
            pdf.drawString(420, y, str(2000 + i))
        pdf.showPage()
    pdf.save()
    return output.getvalue()


class PDFParsingTests(unittest.TestCase):
    def setUp(self):
        self.parser = PDFFinancialParser()
        self.data = fixture()

    def test_selected_page_geometry_and_cf_compatibility(self):
        result = self.parser.parse(' doc ', ' revision ', PDFSource(self.data, (2,)))
        label = next(c for c in result.cells if c.text == 'Line3')
        value = next(c for c in result.cells if c.text == '1103')
        self.assertEqual(label.provenance.page, 2)
        self.assertEqual((label.provenance.table, label.provenance.row), (value.provenance.table, value.provenance.row))
        self.assertEqual((label.provenance.column, value.provenance.column), (1, 2))
        self.assertLess(label.bbox[0], value.bbox[0])
        self.assertTrue(all(c.verification_status == 'unverified' for c in result.cells))
        self.assertEqual(value.to_cf_cell(), dict(document_id='doc', revision='revision', page=2,
                         table=value.provenance.table, row=value.provenance.row, column=2,
                         text='1103', verification_status='unverified'))

    def test_reject_bad_input_and_limits(self):
        bad = [PDFSource(b'', (1,)), PDFSource(b'not pdf', (1,)),
               PDFSource(b'%PDF-' + b'x' * MAX_BYTES, (1,)),
               PDFSource(b'%PDF- malformed', (1,)), PDFSource(self.data, ()),
               PDFSource(self.data, (True,)), PDFSource(self.data, (1, 1)),
               PDFSource(self.data, (3,)), PDFSource(self.data, tuple(range(1, 12)))]
        for source in bad:
            with self.subTest(source=repr(source)[:80]), self.assertRaises(PDFExtractionError):
                self.parser.parse('d', 'r', source)
        with self.assertRaises(TypeError):
            self.parser.parse('d', 'r', object())

    def test_limits_fail_closed_and_multiple_physical_pages(self):
        with patch("adapters.enterprise_finance.pdf_parser.MAX_PAGE_OBJECTS", 1):
            with self.assertRaisesRegex(PDFExtractionError, "object limit"):
                self.parser.parse("d", "r", PDFSource(self.data, (1,)))
        with patch("adapters.enterprise_finance.pdf_parser.MAX_CELLS", 1):
            with self.assertRaisesRegex(PDFExtractionError, "cell limit"):
                self.parser.parse("d", "r", PDFSource(self.data, (1,)))
        parsed = self.parser.parse("d", "r", PDFSource(self.data, (2, 1)))
        self.assertEqual({c.provenance.page for c in parsed.cells}, {1, 2})
        self.assertEqual(parsed.cells[0].provenance.page, 2)

    def test_no_table_is_explicitly_unsupported(self):
        out = io.BytesIO()
        pdf = canvas.Canvas(out)
        pdf.drawString(20, 700, 'Unstructured text 1234')
        pdf.save()
        with self.assertRaisesRegex(PDFExtractionError, 'no extractable tables'):
            self.parser.parse('d', 'r', PDFSource(out.getvalue(), (1,)))


def public_sample(pdf_path, gold_path, image_path):
    import pdfplumber
    from PIL import Image, ImageDraw

    gold = json.loads(Path(gold_path).read_text())
    data = Path(pdf_path).read_bytes()
    result = PDFFinancialParser().parse(gold['document_id'], gold['revision'],
                                        PDFSource(data, (gold['pdf_page'],)))
    chosen = []
    for field in gold['fields']:
        labels = [c for c in result.cells if c.text.rstrip(' $') == field['label']]
        if len(labels) != 1:
            raise AssertionError(f"expected one label: {field['label']}")
        label = labels[0]
        values = [c for c in result.cells if c.provenance.page == label.provenance.page
                  and c.provenance.table == label.provenance.table
                  and c.provenance.row == label.provenance.row
                  and c.provenance.column == label.provenance.column + 1
                  and c.text.strip(' $') == field['raw_value']]
        if len(values) != 1:
            raise AssertionError(f"expected value adjacent to {field['label']}")
        chosen.append((label, values[0]))
    # Source is rendered only for narrow strips around the two inspected rows.
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        page = pdf.pages[gold['pdf_page'] - 1]
        strips = []
        for label, value in chosen:
            bounds = (max(0, label.bbox[0] - 5), max(0, label.bbox[1] - 5),
                      min(page.width, value.bbox[2] + 5), min(page.height, label.bbox[3] + 5))
            img = page.crop(bounds).to_image(resolution=144).original.convert('RGB')
            draw = ImageDraw.Draw(img)
            for cell, color in ((label, 'red'), (value, 'blue')):
                x0, top, x1, bottom = cell.bbox
                draw.rectangle(((x0-bounds[0])*2, (top-bounds[1])*2,
                                (x1-bounds[0])*2, (bottom-bounds[1])*2), outline=color, width=2)
            strips.append(img)
        image = Image.new('RGB', (max(i.width for i in strips), sum(i.height for i in strips) + 16), 'white')
        y = 0
        for strip in strips:
            image.paste(strip, (0, y))
            y += strip.height + 16
        image.save(image_path)
    for label, value in chosen:
        for c in (label, value):
            print(json.dumps({'text': c.text, **c.to_cf_cell(), 'bbox': c.bbox}))
    print('PASS: two C0 gold values adjacent to their labels; period requires source inspection')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--sample':
        import argparse
        ap = argparse.ArgumentParser()
        ap.add_argument('--sample', required=True)
        ap.add_argument('--gold', required=True)
        ap.add_argument('--image', required=True)
        args = ap.parse_args()
        public_sample(args.sample, args.gold, args.image)
    else:
        unittest.main()

import io
import sys
from types import SimpleNamespace
from unittest.mock import patch

from adapters.capability_contracts import CapabilityResult, EvidenceItem
from adapters.multimodal.documents import parse_document
from adapters.multimodal.tests.test_intake import MaterialCase


def pdf_fixture(text=None):
    # A minimal valid one-page PDF, with actual xref byte offsets.
    stream = b"" if text is None else b"BT /F1 12 Tf 40 100 Td (" + text.encode("ascii") + b") Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    result = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(result))
        result.extend(str(index).encode() + b" 0 obj\n" + obj + b"\nendobj\n")
    xref = len(result)
    result.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        result.extend(f"{offset:010d} 00000 n \n".encode())
    result.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(result)


class DocumentTests(MaterialCase):
    def test_utf16_docx_xml_entity_definitions_rejected(self):
        xml = '<!DOCTYPE x [<!ENTITY data "unsafe">]><x>&data;</x>'.encode("utf-16")
        ref = self.material(self.archive([("[Content_Types].xml", "synthetic"),
                                         ("word/document.xml", xml)]), "a.docx",
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        result = self.parse(ref)
        self.assertEqual(result.status, "failed")
        self.assertIn("unsafe_document_xml", result.gaps)

    def test_original_mutation_during_native_parsing_is_detected(self):
        ref = self.material(pdf_fixture("Native"), "a.pdf", "application/pdf")

        def extract():
            (self.root / "blob-1").write_bytes(pdf_fixture("Changed"))
            return "Native"

        reader = SimpleNamespace(is_encrypted=False, pages=[SimpleNamespace(extract_text=extract)])
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda stream: reader)}):
            result = self.parse(ref)
        self.assertEqual(result.status, "failed")
        self.assertIn("original_changed", result.gaps)

    def test_fake_native_pdf_all_pages_read_and_encrypted_is_unavailable(self):
        ref = self.material(pdf_fixture("Native"), "a.pdf", "application/pdf")
        reader = SimpleNamespace(is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda: "One"),
                                                           SimpleNamespace(extract_text=lambda: "Two")])
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda stream: reader)}):
            result = self.parse(ref)
        self.assertEqual(result.status, "ok")
        self.assertEqual([item.locator["page"] for item in self.items(result)], [1, 2])
        reader.is_encrypted = True
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda stream: reader)}):
            self.assertEqual(self.parse(ref).status, "unavailable")

    def parse(self, ref, options=None):
        return parse_document(ref, {} if options is None else options, host_ctx=self.host)

    def items(self, result):
        return [EvidenceItem.from_dict(item) for item in result.data["items"]]

    def test_plain_text_markdown_native_first_and_original_unchanged(self):
        for name, content in (("a.txt", "First paragraph.\n\nSecond paragraph."),
                              ("a.md", "# Title\n\n**Do not change** the original.")):
            with self.subTest(name=name):
                raw = content.encode()
                ref = self.material(raw, name)
                result = self.parse(ref)
                self.assertIsInstance(result, CapabilityResult)
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.data["text"], content)
                items = self.items(result)
                self.assertEqual([item.locator["paragraph"] for item in items], [1, 2])
                self.assertTrue(all(item.evidence_kind == "derived" for item in items))
                self.assertTrue(all(item.derivation_refs == (ref.blob_ref,) for item in items))
                self.assertEqual(tuple(result.evidence_refs), tuple(item.evidence_id for item in items))
                self.assertEqual((self.root / ref.blob_ref).read_bytes(), raw)
                self.assertEqual(result.data["sha256_after"], ref.sha256)

    def test_html_preserves_table_coordinates_and_ignores_scripts(self):
        ref = self.material(b"<!doctype html><html><body><p>Rules &amp; limits</p>"
                            b"<script>do_evil()</script><style>.hidden{}</style>"
                            b"<table><tr><th>Grade</th><th>Score</th></tr>"
                            b"<tr><td>Excellent</td><td>90</td></tr></table></body></html>",
                            "rubric.html", "text/html")
        result = self.parse(ref)
        self.assertEqual(result.status, "ok")
        cells = [item for item in self.items(result) if item.locator["kind"] == "table_cell"]
        self.assertEqual([item.excerpt for item in cells], ["Grade", "Score", "Excellent", "90"])
        self.assertEqual([dict(item.locator) for item in cells], [
            {"kind": "table_cell", "table": 1, "row": row, "column": column}
            for row in (1, 2) for column in (1, 2)])
        self.assertIn("Grade\tScore\nExcellent\t90", result.data["text"])
        self.assertNotIn("do_evil", result.data["text"])

    def test_html_empty_paragraphs_and_spanned_table_are_not_renumbered(self):
        ref = self.material(b"<html><p></p><p>actual second</p><table>"
                            b"<tr><td rowspan='2'>A</td><td>B</td></tr>"
                            b"<tr><td colspan='2'>C</td></tr></table></html>", "a.html", "text/html")
        result = self.parse(ref)
        self.assertEqual(result.status, "partial")
        self.assertIn("table_spans_not_expanded", result.gaps)
        self.assertEqual(self.items(result)[0].locator["paragraph"], 2)

    def docx(self, body):
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
               '<w:body>' + body + '</w:body></w:document>')
        return self.archive([
            ("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'),
            ("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'),
            ("word/document.xml", xml)])

    def test_docx_native_paragraphs_cells_breaks_tabs_and_no_fake_pages(self):
        body = ('<w:p/><w:p><w:r><w:t>Rules</w:t><w:tab/><w:t>2026</w:t><w:br/><w:t>Next</w:t></w:r></w:p>'
                '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Criterion</w:t></w:r></w:p></w:tc>'
                '<w:tc><w:p><w:r><w:t>10</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
        raw = self.docx(body)
        ref = self.material(raw, "a.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        result = self.parse(ref)
        self.assertEqual(result.status, "ok")
        items = self.items(result)
        self.assertEqual(items[0].excerpt, "Rules\t2026\nNext")
        self.assertEqual(items[0].locator["paragraph"], 2)
        self.assertEqual(dict(items[-1].locator), {"kind": "table_cell", "table": 1, "row": 1, "column": 2})
        self.assertTrue(all(item.locator["kind"] != "page" for item in items))
        self.assertEqual((self.root / ref.blob_ref).read_bytes(), raw)

    def test_docx_bad_xml_and_entities_rejected(self):
        for xml in ('<broken>', '<!DOCTYPE x [<!ENTITY data "unsafe">]><x>&data;</x>'):
            ref = self.material(self.archive([("[Content_Types].xml", "synthetic"),
                                             ("word/document.xml", xml)]), "a.docx",
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            self.assertEqual(self.parse(ref).status, "failed")

    def test_docx_unsupported_content_is_partial(self):
        body = '<w:p><w:r><w:t>Visible</w:t><w:drawing/></w:r></w:p>'
        ref = self.material(self.docx(body), "a.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        result = self.parse(ref)
        self.assertEqual(result.status, "partial")
        self.assertIn("document_nontext_content", result.gaps)

    def test_empty_garbled_and_utf16_text(self):
        for raw in (b"", b"   \n\n", b"\xef\xbf\xbd" * 40, b"\xffbroken\xfegarbage" * 8):
            with self.subTest(raw=raw[:10]):
                result = self.parse(self.material(raw))
                self.assertEqual(result.status, "partial")
                self.assertTrue(set(result.gaps) & {"empty_text", "low_text_quality"})
        result = self.parse(self.material("Hello 世界".encode("utf-16")))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["text"], "Hello 世界")

    def test_pdf_unavailable_is_honest_and_does_not_fabricate_evidence(self):
        ref = self.material(pdf_fixture("Native text"), "native.pdf", "application/pdf")
        with patch.dict(sys.modules, {"pypdf": None}):
            result = self.parse(ref)
        self.assertEqual(result.status, "unavailable")
        self.assertIn("pdf_text_layer_parser_unavailable", result.gaps)
        self.assertEqual(result.data["items"], ())
        self.assertEqual(result.data["sha256_after"], ref.sha256)

    def test_pdf_native_reader_boundary_first_and_actual_page_numbers(self):
        calls = []

        class Reader:
            is_encrypted = False

            def __init__(self, stream):
                calls.append(stream.read(8))
                self.pages = [SimpleNamespace(extract_text=lambda: "Native first"),
                              SimpleNamespace(extract_text=lambda: "")]

        ref = self.material(pdf_fixture("Native first"), "native.pdf", "application/pdf")
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=Reader)}):
            result = self.parse(ref)
        self.assertEqual(calls, [b"%PDF-1.4"])
        self.assertEqual(result.status, "partial")
        self.assertIn("needs_ocr", result.gaps)
        items = self.items(result)
        self.assertEqual(len(items), 1)
        self.assertEqual(dict(items[0].locator), {"kind": "page", "page": 1})
        self.assertEqual(items[0].evidence_kind, "derived")

    def test_pdf_scanned_no_ocr_and_parser_error_fail(self):
        reader = SimpleNamespace(is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda: "")])
        ref = self.material(pdf_fixture(), "scan.pdf", "application/pdf")
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda stream: reader)}):
            result = self.parse(ref)
        self.assertEqual(result.status, "partial")
        self.assertIn("needs_ocr", result.gaps)
        self.assertEqual(result.data["items"], ())
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda stream: 1 / 0)}):
            result = self.parse(ref)
        self.assertEqual(result.status, "failed")

    def test_image_is_partial_needs_ocr_not_parsed(self):
        ref = self.material(b"\x89PNG\r\n\x1a\nsynthetic", "scan.png", "image/png")
        result = self.parse(ref)
        self.assertEqual(result.status, "partial")
        self.assertIn("needs_ocr", result.gaps)
        self.assertEqual(result.data["items"], ())

    def test_parse_shares_intake_safety_gate(self):
        for ref in (str(self.root / "arbitrary"),
                    self.material(b"<html>login</html>", "a.pdf", "application/pdf"),
                    self.material(self.archive([("../escape", "x")]), "a.docx",
                                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document")):
            self.assertEqual(self.parse(ref).status, "failed")

    def test_model_options_cannot_supply_path_or_increase_budget(self):
        ref = self.material(b"native text")
        for options in ({"path": "/arbitrary"}, {"max_file_bytes": 999999999}, None, "bad"):
            result = parse_document(ref, options, host_ctx=self.host)
            self.assertEqual(result.status, "failed")
        self.assertEqual(self.parse(ref, {"language": "en"}).status, "ok")

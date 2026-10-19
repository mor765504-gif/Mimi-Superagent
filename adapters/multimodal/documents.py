"""Native document extraction; host-authorized sparse PDF OCR uses M2 ports."""
from collections.abc import Mapping
import hashlib
from html.parser import HTMLParser
import importlib
import io
import re
import unicodedata
from xml.etree import ElementTree as ET
import zipfile

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from .intake import _decode_text, _failure, _IntakeError, _load_material, _result

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _paragraph(index):
    return {"kind": "paragraph", "paragraph": index}


def _cell(table, row, column):
    return {"kind": "table_cell", "table": table, "row": row, "column": column}


def _quality(text):
    if not text.strip():
        return ("empty_text",)
    bad = sum(char == "\ufffd" or unicodedata.category(char) in ("Cc", "Cs")
              and char not in "\n\r\t" for char in text)
    # Conservative heuristic, not a language-specific encoding confidence claim.
    return ("low_text_quality",) if bad / max(1, len(text)) > 0.05 else ()


def _plain(data):
    text = _decode_text(data)
    records = [(part, _paragraph(index)) for index, part in
               enumerate(re.split(r"(?:\r?\n[\t ]*){2,}", text), 1) if part.strip()]
    return text, records, [], "native_text", None


class _HTMLText(HTMLParser):
    """Preserve observed p and table-cell indices; other text stays unlocated."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.records, self.blocks, self.gaps = [], [], []
        self.ignored = []
        self.paragraph = 0
        self.paragraph_parts = None
        self.loose = []
        self.table_count = 0
        self.tables = []

    def _loose_flush(self):
        value = " ".join("".join(self.loose).split())
        if value:
            self.records.append((value, None))
            self.blocks.append(value)
        self.loose = []

    def _paragraph_flush(self):
        if self.paragraph_parts is not None:
            value = " ".join("".join(self.paragraph_parts).split())
            if value:
                self.records.append((value, _paragraph(self.paragraph)))
                self.blocks.append(value)
            self.paragraph_parts = None

    def _cell_flush(self):
        if not self.tables:
            return
        table = self.tables[-1]
        if table["cell"] is not None:
            value = " ".join("".join(table["cell"]).split())
            table["cells"].append(value)
            if value:
                self.records.append((value, _cell(table["index"], table["row"], table["column"])))
            table["cell"] = None

    def _row_flush(self):
        if self.tables:
            self._cell_flush()
            table = self.tables[-1]
            if table["row_open"]:
                table["rows"].append("\t".join(table["cells"]))
                table["cells"] = []
                table["row_open"] = False

    def handle_starttag(self, tag, attrs):
        if self.ignored:
            if tag in ("script", "style", "template"):
                self.ignored.append(tag)
            return
        if tag in ("script", "style", "template"):
            self.ignored.append(tag)
            return
        if tag == "table":
            self._paragraph_flush()
            self._loose_flush()
            if self.tables:
                self.gaps.append("nested_table_structure_partial")
            self.table_count += 1
            self.tables.append({"index": self.table_count, "row": 0, "column": 0,
                                "cell": None, "cells": [], "rows": [], "row_open": False})
        elif tag == "tr" and self.tables:
            self._row_flush()
            self.tables[-1].update(row=self.tables[-1]["row"] + 1, column=0, row_open=True)
        elif tag in ("td", "th") and self.tables:
            self._cell_flush()
            table = self.tables[-1]
            if not table["row_open"]:
                self.gaps.append("html_table_structure_partial")
                # No actual tr: do not invent a row locator.
                return
            table["column"] += 1
            table["cell"] = []
            attributes = dict(attrs)
            if any(attributes.get(key, "1") != "1" for key in ("colspan", "rowspan")):
                self.gaps.append("table_spans_not_expanded")
        elif tag == "p" and not self.tables:
            self._paragraph_flush()
            self._loose_flush()
            self.paragraph += 1
            self.paragraph_parts = []
        elif tag == "br":
            self.handle_data("\n")
        elif tag in ("div", "h1", "h2", "h3", "li", "section") and not self.tables:
            self._loose_flush()
        elif tag in ("img", "svg", "canvas", "iframe", "object"):
            self.gaps.append("document_nontext_content")

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
            return
        if tag in ("td", "th"):
            self._cell_flush()
        elif tag == "tr":
            self._row_flush()
        elif tag == "table" and self.tables:
            self._row_flush()
            table = self.tables.pop()
            value = "\n".join(table["rows"])
            if value:
                self.blocks.append(value)
        elif tag == "p" and not self.tables:
            self._paragraph_flush()
        elif tag in ("div", "h1", "h2", "h3", "li", "section") and not self.tables:
            self._loose_flush()

    def handle_data(self, data):
        if self.ignored:
            return
        if self.tables and self.tables[-1]["cell"] is not None:
            self.tables[-1]["cell"].append(data)
        elif self.paragraph_parts is not None:
            self.paragraph_parts.append(data)
        elif data.strip():
            self.loose.append(data)

    def finish(self):
        if self.tables:
            self.gaps.append("html_table_structure_partial")
        while self.tables:
            self.handle_endtag("table")
        self._paragraph_flush()
        self._loose_flush()
        return "\n\n".join(self.blocks), self.records, self.gaps, "html_stdlib", None


def _html(data):
    parser = _HTMLText()
    parser.feed(_decode_text(data))
    parser.close()
    return parser.finish()


def _xml(data):
    # No external/internal entity definitions; stdlib XML only.
    # Removing NULs for this guard covers UTF-16/32 declarations as well as UTF-8.
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data.replace(b"\x00", b""), re.I):
        raise _IntakeError("unsafe_document_xml")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise _IntakeError("invalid_document_xml") from None


def _docx_paragraph(element):
    pieces = []
    for child in element.iter():
        if child.tag == _W + "t":
            pieces.append(child.text or "")
        elif child.tag == _W + "tab":
            pieces.append("\t")
        elif child.tag in (_W + "br", _W + "cr"):
            pieces.append("\n")
    return "".join(pieces)


def _docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        document = _xml(archive.read("word/document.xml"))
        body = document.find(_W + "body")
        if document.tag != _W + "document" or body is None:
            raise _IntakeError("invalid_document_xml")
        records, blocks, gaps = [], [], []
        paragraph, table = 0, 0
        for child in body:
            if child.tag == _W + "p":
                paragraph += 1
                value = _docx_paragraph(child)
                if value.strip():
                    records.append((value, _paragraph(paragraph)))
                    blocks.append(value)
            elif child.tag == _W + "tbl":
                table += 1
                rows = []
                for row_index, row in enumerate(child.findall(_W + "tr"), 1):
                    cells = []
                    for column, cell in enumerate(row.findall(_W + "tc"), 1):
                        value = "\n".join(_docx_paragraph(p) for p in cell.findall(_W + "p"))
                        cells.append(value)
                        if value.strip():
                            records.append((value, _cell(table, row_index, column)))
                        if cell.find(".//" + _W + "gridSpan") is not None or cell.find(".//" + _W + "vMerge") is not None:
                            gaps.append("table_spans_not_expanded")
                        if cell.find(_W + "tbl") is not None:
                            gaps.append("nested_table_structure_partial")
                    rows.append("\t".join(cells))
                blocks.append("\n".join(rows))
            elif child.tag != _W + "sectPr":
                gaps.append("docx_body_structure_partial")
        if any(element.tag in {_W + name for name in ("drawing", "pict", "object", "altChunk")} for element in body.iter()):
            gaps.append("document_nontext_content")
        # Headers, footnotes, comments etc are not silently claimed as covered.
        if any(name.startswith("word/") and name.endswith(".xml") and
               (name.startswith(("word/header", "word/footer")) or
                name in ("word/footnotes.xml", "word/endnotes.xml", "word/comments.xml")) for name in archive.namelist()):
            gaps.append("docx_auxiliary_text_not_extracted")
        return "\n\n".join(blocks), records, gaps, "docx_stdlib", None


def _pdf(data):
    try:
        module = importlib.import_module("pypdf")
    except ImportError:
        return "", [], ["pdf_text_layer_parser_unavailable"], "pdf_unavailable", "unavailable"
    try:
        reader = module.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return "", [], ["pdf_encrypted"], "pypdf_text_layer", "unavailable"
        records, texts, gaps = [], [], []
        for index, page in enumerate(reader.pages, 1):
            value = page.extract_text() or ""
            texts.append(value)
            if value.strip():
                records.append((value, {"kind": "page", "page": index}))
            else:
                gaps.append("needs_ocr")
        return "\n\n".join(texts), records, gaps, "pypdf_text_layer", None
    except Exception:
        raise _IntakeError("pdf_text_layer_parse_failed") from None


def _extract(data, kind):
    if kind == "text":
        return _plain(data)
    if kind == "html":
        return _html(data)
    if kind == "docx":
        return _docx(data)
    if kind == "pdf":
        return _pdf(data)
    if kind in ("png", "jpeg", "gif", "tiff", "webp"):
        return "", [], ["needs_ocr"], "no_ocr", "partial"
    return "", [], ["document_type_unsupported"], "unsupported", "unavailable"


def parse_document(material_ref: MaterialRef, options, *, host_ctx) -> CapabilityResult:
    """Read native text first, returning derived EvidenceItem JSON in data.items.

    Options contain language (nonblank string or null) and an optional PDF
    job_ref resume selector. Paths, parser
    callbacks, permissions and budgets belong exclusively to the trusted host.
    """
    if (not isinstance(options, Mapping) or set(options) - {"language", "job_ref"}
            or ("job_ref" in options and (not isinstance(options["job_ref"], str) or not options["job_ref"].strip()))
            or (options.get("language") is not None and
                (not isinstance(options["language"], str) or not options["language"].strip()))):
        return _result("failed", gaps=("invalid_document_options",))
    try:
        usage_refs = ()
        if host_ctx.get('pdf_ocr_enabled') and material_ref.mime.split(';')[0] == 'application/pdf':
            # Complete intake/hash validation before any external OCR request.
            raw, metadata, intake_gaps = _load_material(material_ref, host_ctx=host_ctx)
            if intake_gaps:
                return _result('failed', metadata, intake_gaps)
            from .pdf_ocr import extract_pdf
            *extracted, usage_refs = extract_pdf(raw, options, host_ctx)
        else:
            _, metadata, intake_gaps, extracted = _load_material(
                material_ref, host_ctx=host_ctx, _consume=_extract)
        text, records, parse_gaps, parser, override_status = extracted
        gaps = (*intake_gaps, *parse_gaps)
        if override_status != "unavailable":
            gaps = (*gaps, *_quality(text))
        items = []
        for index, record in enumerate(records, 1):
            excerpt, locator = record[:2]
            if not excerpt.strip():
                continue
            # Scope and source revision contribute to identity; original IDs stay intact.
            identity = repr((material_ref.to_dict(), parser, index, locator, excerpt)).encode("utf-8")
            item = EvidenceItem(
                evidence_id="m1:" + hashlib.sha256(identity).hexdigest(),
                material_ref=material_ref, locator=locator, excerpt=excerpt,
                evidence_kind=record[2] if len(record)>2 else "derived", language=options.get("language"), scope=None,
                published_at=None, effective_at=None, retrieved_at=material_ref.fetched_at,
                derivation_refs=(material_ref.blob_ref,))
            items.append(item)
        data = {**metadata, "parser": parser, "text": text, "items": [item.to_dict() for item in items]}
        if parser == 'pdf_native_and_ocr':
            data['complete'] = not bool(gaps)
            data['ocr_pages_per_request'] = 3
        status = override_status or ("partial" if gaps else "ok")
        return CapabilityResult(status, data, tuple(item.evidence_id for item in items),
            tuple(dict.fromkeys(gaps)), tuple(usage_refs), None)
    except _IntakeError as exc:
        return _failure(exc)

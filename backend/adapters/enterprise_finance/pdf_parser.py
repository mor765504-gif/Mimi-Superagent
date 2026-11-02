"""Bounded, selectable-page PDF table extraction using pdfplumber.

Locators are one-based: physical PDF page, library table order on that page,
row in table and column in row. Empty geometry slots retain their index but are
not emitted. Bboxes use PDF points, (x0, top, x1, bottom), from the top-left
of the physical page, as returned by pdfplumber. They are table-cell bounds,
not individual glyph bounds. Extraction is unverified and is not OCR.
A subprocess enforces CPU and wall-clock limits; it does not cap memory.
"""
from dataclasses import dataclass
from io import BytesIO
import base64
import json
import subprocess
import sys

from assisthub_core.enterprise_finance.parsing import CellProvenance, ExtractedCell, ParsedDocument

MAX_BYTES = 10 * 1024 * 1024
MAX_SELECTED_PAGES = 10
MAX_DOCUMENT_PAGES = 2000
MAX_PAGE_DIMENSION = 2000
MAX_PAGE_OBJECTS = 5000
MAX_TABLES = 50
MAX_CELLS = 10000
MAX_TEXT = 200000
# CPU seconds are enforced by the OS on macOS and Linux. This is not a memory cap.
MAX_CPU_SECONDS = 20
MAX_WALL_SECONDS = 30
_WORKER_CODE = ("import json, sys; sys.path[:0] = json.loads(sys.argv[1]); "
                "from adapters.enterprise_finance.pdf_parser import _worker_main; _worker_main()")
_LIMIT_NAMES = ("MAX_DOCUMENT_PAGES", "MAX_PAGE_DIMENSION", "MAX_PAGE_OBJECTS",
                "MAX_TABLES", "MAX_CELLS", "MAX_TEXT")


class PDFExtractionError(ValueError):
    """Invalid, unsupported, or resource-limited PDF extraction."""


@dataclass(frozen=True)
class PDFSource:
    data: bytes
    pages: tuple[int, ...]  # physical pages, one-based, explicitly selected


class PDFFinancialParser:
    def parse(self, document_id: str, revision: str, source: object) -> ParsedDocument:
        CellProvenance(document_id, revision, 1, 1, 1, 1)
        if not isinstance(source, PDFSource):
            raise TypeError("expected PDFSource")
        if not isinstance(source.data, bytes):
            raise TypeError("PDF data must be bytes")
        if not source.data or len(source.data) > MAX_BYTES:
            raise PDFExtractionError("PDF byte size outside permitted range")
        if not source.data.startswith(b'%PDF-'):
            raise PDFExtractionError("invalid PDF header")
        pages = source.pages
        if not isinstance(pages, tuple) or not pages or len(pages) > MAX_SELECTED_PAGES:
            raise PDFExtractionError("select 1 to 10 physical pages as a tuple")
        if any(type(p) is not int or p < 1 for p in pages) or len(set(pages)) != len(pages):
            raise PDFExtractionError("page numbers must be distinct positive integers")
        request = {
            "document_id": document_id, "revision": revision,
            "data": base64.b64encode(source.data).decode("ascii"), "pages": pages,
            "limits": {name: globals()[name] for name in _LIMIT_NAMES},
            "cpu_seconds": MAX_CPU_SECONDS,
        }
        try:
            child = subprocess.Popen(
                [sys.executable, "-c", _WORKER_CODE, json.dumps(sys.path)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            try:
                output, _ = child.communicate(json.dumps(request).encode("utf-8"), timeout=MAX_WALL_SECONDS)
            except subprocess.TimeoutExpired as exc:
                child.kill()
                child.communicate()  # reap the child we started
                raise PDFExtractionError("PDF extraction execution timeout") from exc
            except BaseException:
                child.kill()
                child.communicate()
                raise
        except OSError as exc:
            raise PDFExtractionError("PDF extraction subprocess could not start") from exc
        if child.returncode != 0:
            raise PDFExtractionError("PDF extraction subprocess failed or exceeded resource limit")
        try:
            response = json.loads(output)
            if "error" in response:
                raise PDFExtractionError(response["error"])
            cells = tuple(
                ExtractedCell(item["text"], CellProvenance(document_id, revision, *item["locator"]),
                              tuple(item["bbox"]))
                for item in response["cells"]
            )
        except (ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, PDFExtractionError):
                raise
            raise PDFExtractionError("invalid PDF extraction subprocess response") from exc
        return ParsedDocument(document_id, revision, cells)


def _set_cpu_limit(seconds):
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
    limit = int(seconds)
    if limit < 1:
        raise ValueError("invalid CPU limit")
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    if soft != resource.RLIM_INFINITY:
        limit = min(limit, soft)
    resource.setrlimit(resource.RLIMIT_CPU, (limit, limit))


def _worker_main():
    try:
        request = json.load(sys.stdin)
        _set_cpu_limit(request["cpu_seconds"])
        globals().update({name: request["limits"][name] for name in _LIMIT_NAMES})
        result = _extract(request["document_id"], request["revision"],
                          base64.b64decode(request["data"], validate=True), request["pages"])
        response = {"cells": [{"text": c.text,
                               "locator": [c.provenance.page, c.provenance.table,
                                           c.provenance.row, c.provenance.column],
                               "bbox": c.bbox} for c in result.cells]}
    except PDFExtractionError as exc:
        response = {"error": str(exc)}
    except Exception:
        response = {"error": "PDF extraction subprocess setup failed"}
    json.dump(response, sys.stdout)


def _extract(document_id, revision, data, pages):
    try:
        import pdfplumber
    except ImportError as exc:
        raise PDFExtractionError("pdfplumber is required for PDF extraction") from exc
    cells = []
    text_size = 0
    try:
        with pdfplumber.open(BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_DOCUMENT_PAGES:
                raise PDFExtractionError("document page limit exceeded")
            if any(p > len(pdf.pages) for p in pages):
                raise PDFExtractionError("selected page outside document")
            for page_number in pages:
                page = pdf.pages[page_number - 1]
                try:
                    if not (0 < page.width <= MAX_PAGE_DIMENSION and 0 < page.height <= MAX_PAGE_DIMENSION):
                        raise PDFExtractionError("page dimensions exceed limit")
                    if sum(len(objects) for objects in page.objects.values()) > MAX_PAGE_OBJECTS:
                        raise PDFExtractionError("page object limit exceeded")
                    # PDF objects can extend beyond the rendered physical page.
                    # Crop before detection, retaining pdfplumber's original page coordinates.
                    media, crop = page.mediabox, page.cropbox
                    visible = (max(media[0], crop[0]), max(media[1], crop[1]),
                               min(media[2], crop[2]), min(media[3], crop[3]))
                    if visible[0] >= visible[2] or visible[1] >= visible[3]:
                        raise PDFExtractionError("page has no visible area")
                    visible_page = page.crop(visible)
                    # Text-based detection may merge or clip cells; inspect source geometry.
                    tables = visible_page.find_tables({"vertical_strategy": "text", "horizontal_strategy": "text", "min_words_vertical": 5})
                    if len(tables) > MAX_TABLES:
                        raise PDFExtractionError("table limit exceeded")
                    if not tables:
                        raise PDFExtractionError("no extractable tables on selected page; OCR is unsupported")
                    for table_number, table in enumerate(tables, 1):
                        slots = sum(len(row.cells) for row in table.rows)
                        if slots > MAX_CELLS - len(cells):
                            raise PDFExtractionError("cell limit exceeded")
                        extracted_rows = table.extract()
                        for row_number, row in enumerate(table.rows, 1):
                            for column_number, bbox in enumerate(row.cells, 1):
                                if len(cells) >= MAX_CELLS:
                                    raise PDFExtractionError("cell limit exceeded")
                                if bbox is None:
                                    continue
                                text = extracted_rows[row_number - 1][column_number - 1] or ""
                                if not text.strip():
                                    continue
                                text_size += len(text)
                                if text_size > MAX_TEXT:
                                    raise PDFExtractionError("text limit exceeded")
                                provenance = CellProvenance(document_id, revision, page_number, table_number, row_number, column_number)
                                cells.append(ExtractedCell(text, provenance, tuple(bbox)))
                finally:
                    page.close()
    except PDFExtractionError:
        raise
    except Exception as exc:
        raise PDFExtractionError("malformed, encrypted, or unsupported PDF") from exc
    if not cells:
        raise PDFExtractionError("no extractable tables on selected pages; OCR is unsupported")
    return ParsedDocument(document_id, revision, tuple(cells))

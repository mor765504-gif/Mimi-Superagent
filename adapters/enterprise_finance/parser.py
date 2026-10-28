"""Synthetic structured-table adapter, not a PDF/OCR or production parser."""
from dataclasses import dataclass

from core.assisthub_core.enterprise_finance.parsing import CellProvenance, ExtractedCell, ParsedDocument


@dataclass(frozen=True)
class SyntheticDocument:
    # pages -> tables -> rows -> cell text
    pages: tuple[tuple[tuple[tuple[str, ...], ...], ...], ...]


class SyntheticFinancialParser:
    def parse(self, document_id: str, revision: str, source: object) -> ParsedDocument:
        # Validate identifiers even for empty documents.
        CellProvenance(document_id, revision, 1, 1, 1, 1)
        if not isinstance(source, SyntheticDocument):
            raise TypeError("expected SyntheticDocument")
        if not isinstance(source.pages, tuple):
            raise TypeError("pages must be a tuple")
        cells = []
        for p, page in enumerate(source.pages, 1):
            if not isinstance(page, tuple):
                raise TypeError("page must be a tuple")
            for t, table in enumerate(page, 1):
                if not isinstance(table, tuple):
                    raise TypeError("table must be a tuple")
                for r, row in enumerate(table, 1):
                    if not isinstance(row, tuple):
                        raise TypeError("row must be a tuple")
                    for c, value in enumerate(row, 1):
                        if not isinstance(value, str):
                            raise TypeError("cell text must be a string")
                        cells.append(ExtractedCell(value, CellProvenance(document_id, revision, p, t, r, c)))
        return ParsedDocument(document_id, revision, tuple(cells))

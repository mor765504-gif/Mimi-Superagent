"""Provisional document parsing port; extracted text is not verified financial fact."""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CellProvenance:
    document_id: str
    revision: str
    page: int  # one-based
    table: int  # one-based within page
    row: int  # one-based within table
    column: int  # one-based within table

    def __post_init__(self):
        if not isinstance(self.document_id, str) or not self.document_id.strip():
            raise ValueError("document_id is required")
        if not isinstance(self.revision, str) or not self.revision.strip():
            raise ValueError("revision is required")
        if any(type(n) is not int or n < 1 for n in (self.page, self.table, self.row, self.column)):
            raise ValueError("coordinates must be positive integers")


@dataclass(frozen=True)
class ExtractedCell:
    text: str
    provenance: CellProvenance
    # PDF table-cell bounds in points (x0, top, x1, bottom), top-left origin.
    # Synthetic inputs have no geometry; CF wire compatibility is unchanged.
    bbox: tuple[float, float, float, float] | None = None

    @property
    def verification_status(self) -> str:
        return "unverified"

    def to_cf_cell(self) -> dict:
        """Flatten for the provisional C-F fixture; trim identity at the boundary.

        Text and coordinates are preserved, and extraction never verifies a fact.
        """
        p = self.provenance
        return {
            "document_id": p.document_id.strip(), "revision": p.revision.strip(),
            "page": p.page, "table": p.table, "row": p.row, "column": p.column,
            "text": self.text, "verification_status": self.verification_status,
        }


@dataclass(frozen=True)
class ParsedDocument:
    document_id: str
    revision: str
    cells: tuple[ExtractedCell, ...]


class FinancialDocumentParser(Protocol):
    def parse(self, document_id: str, revision: str, source: object) -> ParsedDocument:
        """Extract candidates, never assert that a figure is confirmed."""
        ...

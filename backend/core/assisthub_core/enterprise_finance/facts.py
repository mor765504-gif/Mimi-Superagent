"""Provisional, side-effect-free financial fact representation."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from copy import deepcopy


@dataclass(frozen=True)
class FinancialFact:
    value: Decimal | None
    currency: str
    unit: str
    period: str

    def __post_init__(self):
        for name in ("currency", "unit", "period"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError(f"{name} must be a nonempty, trimmed string")
        value = self.value
        if value is None:
            return
        if isinstance(value, (float, bool)) or not isinstance(value, (Decimal, int, str)):
            raise ValueError("value must be Decimal, integer, decimal string, or None")
        try:
            value = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("invalid decimal value") from exc
        if not value.is_finite():
            raise ValueError("value must be finite")
        object.__setattr__(self, "value", value)

    def to_wire(self) -> dict:
        """Return the provisional C-F shape without float conversion or provenance."""
        return {"value": None if self.value is None else str(self.value),
                "currency": self.currency, "unit": self.unit, "period": self.period}

    @classmethod
    def from_wire(cls, payload: dict) -> "FinancialFact":
        """Read only the C-F decimal-string/null shape; source and lineage are unresolved."""
        if not isinstance(payload, dict) or set(payload) != {"value", "currency", "unit", "period"}:
            raise ValueError("invalid fact wire fields")
        value = payload["value"]
        if value is not None and (not isinstance(value, str) or not value.strip() or value != value.strip()):
            raise ValueError("wire value must be a trimmed decimal string or null")
        return cls(value, payload["currency"], payload["unit"], payload["period"])


@dataclass(frozen=True)
class SourcedFact:
    """Local association supplied by the caller, not proof of verification.

    Cell is the existing C-F cell payload. Association and fact identity remain
    proposals for I-D; neither is part of the current C-F fact contract.
    """
    fact_ref: str
    fact: FinancialFact
    cell: dict

    def __post_init__(self):
        if not isinstance(self.fact_ref, str) or not self.fact_ref.strip() or self.fact_ref != self.fact_ref.strip():
            raise ValueError("fact_ref must be a nonempty, trimmed string")
        if not isinstance(self.fact, FinancialFact):
            raise TypeError("fact must be a FinancialFact")
        cell = self.cell
        fields = {"document_id", "revision", "page", "table", "row", "column", "text", "verification_status"}
        if not isinstance(cell, dict) or set(cell) != fields:
            raise ValueError("invalid C-F cell fields")
        if any(not isinstance(cell[k], str) or not cell[k].strip() or cell[k] != cell[k].strip() for k in ("document_id", "revision")):
            raise ValueError("invalid cell identity")
        if any(type(cell[k]) is not int or cell[k] < 1 for k in ("page", "table", "row", "column")):
            raise ValueError("invalid cell coordinates")
        if not isinstance(cell["text"], str) or cell["verification_status"] != "unverified":
            raise ValueError("invalid cell text or status")
        # Snapshot the caller's mutable payload; no source verification is implied.
        object.__setattr__(self, "cell", deepcopy(cell))

    def to_wire(self) -> dict:
        return {"fact_ref": self.fact_ref, "fact": self.fact.to_wire(), "cell": deepcopy(self.cell)}

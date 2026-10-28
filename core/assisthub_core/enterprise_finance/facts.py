"""Provisional, side-effect-free financial fact representation."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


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

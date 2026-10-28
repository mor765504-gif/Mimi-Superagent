import unittest
from decimal import Decimal, Underflow, localcontext

from assisthub_core.enterprise_finance.facts import FinancialFact, SourcedFact
from assisthub_core.enterprise_finance.rules import calculate, calculate_with_lineage


def fact(value, currency="USD", unit="dollars", period="2026-Q1"):
    return FinancialFact(value, currency, unit, period)


class FinancialFactsTest(unittest.TestCase):
    def test_arithmetic_and_negatives(self):
        self.assertEqual(calculate("add", fact("0.1"), fact("0.2")).value, Decimal("0.3"))
        self.assertEqual(calculate("subtract", fact("-2"), fact("3")).value, Decimal("-5"))
        ratio = calculate("divide", fact("-3"), fact("2"))
        self.assertEqual((ratio.value, ratio.currency, ratio.unit, ratio.period),
                         (Decimal("-1.5"), "NONE", "ratio", "2026-Q1"))

    def test_fixed_context(self):
        with localcontext() as ctx:
            ctx.prec = 2
            self.assertEqual(calculate("divide", fact("1"), fact("3")).value,
                             Decimal("0.3333333333333333333333333333"))

    def test_underflow_and_nearby_boundaries(self):
        for value in ("1E-999999", "-1E-999999"):
            with self.subTest(value=value), self.assertRaises(Underflow):
                calculate("divide", fact(value), fact("1E+100"))
        for value in ("1E-999999", "-1E-999999"):
            with self.subTest(value=value):
                self.assertEqual(calculate("divide", fact(value), fact("1E+27")).value,
                                 Decimal("-1E-1000026" if value.startswith("-") else "1E-1000026"))
        with self.assertRaises(Underflow):
            calculate("divide", fact("1E-999999"), fact("1E+28"))

    def test_missing_and_zero(self):
        self.assertIsNone(calculate("add", fact(None), fact("2")).value)
        self.assertIsNone(calculate("divide", fact("2"), fact(None)).value)
        with self.assertRaises(ZeroDivisionError):
            calculate("divide", fact(None), fact("0"))

    def test_incompatible_dimensions(self):
        for other in (fact("1", currency="EUR"), fact("1", unit="thousands"), fact("1", period="2025")):
            with self.subTest(other=other), self.assertRaises(ValueError):
                calculate("add", fact("1"), other)

    def test_invalid_facts_and_operation(self):
        for value in (1.1, True, "NaN", "Infinity", "bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                fact(value)
        with self.assertRaises(ValueError):
            fact("1", currency=" ")
        with self.assertRaises(ValueError):
            calculate("multiply", fact("1"), fact("2"))

    def test_wire_round_trip_and_rejection(self):
        import json
        for value in ("-12345678901234567890.00100", "1E-100", None):
            original = fact(value)
            wire = json.loads(json.dumps(original.to_wire()))
            self.assertEqual(wire["value"], value)
            restored = FinancialFact.from_wire(wire)
            self.assertEqual(restored.to_wire(), wire)
        for value in (1, 1.2, True, " NaN", "Infinity", " 1 "):
            with self.subTest(value=value), self.assertRaises(ValueError):
                FinancialFact.from_wire(dict(value=value, currency="USD", unit="dollars", period="2026-Q1"))
        with self.assertRaises(ValueError):
            FinancialFact.from_wire({"value": None})

    def test_half_even_and_missing_ratio(self):
        with localcontext() as ctx:
            ctx.prec = 2
            self.assertEqual(calculate("add", fact("1.0000000000000000000000000005"), fact(0)).value,
                             Decimal("1.000000000000000000000000000"))
            self.assertEqual(calculate("add", fact("1.0000000000000000000000000015"), fact(0)).value,
                             Decimal("1.000000000000000000000000002"))
        missing = calculate("divide", fact(None), fact(2))
        self.assertEqual(missing.to_wire(), dict(value=None, currency="NONE", unit="ratio", period="2026-Q1"))

    def test_lineage_preserves_order_values_source_and_rounding(self):
        import json
        cell = dict(document_id="doc", revision="rev1", page=2, table=1, row=3,
                    column=4, text="1", verification_status="unverified")
        left = SourcedFact("fact-1", fact("1"), cell)
        cell["row"] = 99
        right = SourcedFact("fact-2", fact("3"), dict(cell, row=4, text="3"))
        with localcontext() as ctx:
            ctx.prec = 2
            output = json.loads(json.dumps(calculate_with_lineage("divide", left, right)))
        self.assertEqual(output["result"], dict(value="0.3333333333333333333333333333", currency="NONE", unit="ratio", period="2026-Q1"))
        self.assertEqual([x["fact_ref"] for x in output["inputs"]], ["fact-1", "fact-2"])
        self.assertEqual([x["fact"]["value"] for x in output["inputs"]], ["1", "3"])
        self.assertEqual([x["cell"]["row"] for x in output["inputs"]], [3, 4])
        self.assertEqual(output["inputs"][0]["cell"]["verification_status"], "unverified")
        self.assertEqual(output["formula"], {"operation": "divide", "operands": [0, 1]})
        self.assertEqual(output["rounding"], {"precision": 28, "mode": "ROUND_HALF_EVEN", "emin": -999999, "emax": 999999})
        output["inputs"][0]["cell"]["row"] = 77
        self.assertEqual(left.cell["row"], 3)

    def test_lineage_missing_and_invalid_sources(self):
        cell = dict(document_id="doc", revision="rev", page=1, table=1, row=1,
                    column=1, text="", verification_status="unverified")
        missing = SourcedFact("a", fact(None), cell)
        known = SourcedFact("b", fact("2"), cell)
        output = calculate_with_lineage("subtract", missing, known)
        self.assertIsNone(output["result"]["value"])
        self.assertEqual(output["formula"]["operation"], "subtract")
        with self.assertRaises(ZeroDivisionError):
            calculate_with_lineage("divide", missing, SourcedFact("zero", fact(0), cell))
        for invalid in (dict(cell, page=True), dict(cell, row=0), dict(cell, revision=" rev"), dict(cell, verification_status="verified")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                SourcedFact("a", fact(1), invalid)
        with self.assertRaises(ValueError):
            SourcedFact(" ", fact(1), cell)

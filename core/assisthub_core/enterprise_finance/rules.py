"""Deterministic arithmetic for compatible financial facts.

Arithmetic uses 28 significant digits and round-half-even, independently of caller context.
Inexact results below the representable exponent range raise Underflow.
A zero denominator raises even if the numerator is missing; otherwise missing
inputs propagate as missing. Division produces currency NONE and unit ratio;
no currency conversion, unit scaling, or period alignment is inferred.
"""
from decimal import Context, Decimal, DivisionByZero, InvalidOperation, Overflow, ROUND_HALF_EVEN, Underflow, localcontext

from .facts import FinancialFact

# Fixed context prevents callers' thread-local Decimal settings changing results.
_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999)
_CONTEXT.traps[InvalidOperation] = True
_CONTEXT.traps[DivisionByZero] = True
_CONTEXT.traps[Overflow] = True
_CONTEXT.traps[Underflow] = True


def calculate(operation: str, left: FinancialFact, right: FinancialFact) -> FinancialFact:
    if operation not in ("add", "subtract", "divide"):
        raise ValueError("unsupported operation")
    if not isinstance(left, FinancialFact) or not isinstance(right, FinancialFact):
        raise TypeError("operands must be FinancialFact instances")
    if (left.currency, left.unit, left.period) != (right.currency, right.unit, right.period):
        raise ValueError("currency, unit and period must match")
    if operation == "divide" and right.value == Decimal(0):
        raise ZeroDivisionError("division by zero")
    currency, unit = ("NONE", "ratio") if operation == "divide" else (left.currency, left.unit)
    if left.value is None or right.value is None:
        return FinancialFact(None, currency, unit, left.period)
    with localcontext(_CONTEXT):
        if operation == "add":
            result = left.value + right.value
        elif operation == "subtract":
            result = left.value - right.value
        else:
            result = left.value / right.value
    return FinancialFact(result, currency, unit, left.period)

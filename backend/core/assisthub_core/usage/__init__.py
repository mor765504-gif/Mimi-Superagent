"""Usage / cost ledger (Lane C).

Pipeline: normalize.py (raw provider usage -> contracts usage record, unpriced)
-> pricing.py (fill cost_usd/cost_status/pricing_version) -> ledger.py (durable,
idempotent write, with a JSONL fallback sink) -> query.py (get_ai_cost). hooks.py
and deepseek_adapter.py wire this into model-calling code without ever letting a
recording failure break the underlying model call.

stdlib only, Python >= 3.9. Imports assisthub_core.contracts (frozen, controller-
owned) and never defines a second usage-record shape.
"""

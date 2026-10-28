# Enterprise finance synthetic evaluation

Self-contained offline fixture evaluator. C0 supplied baseline: `25c8828c0`; this identifier was not independently verified because this task prohibits Git. Results apply to these files on the local working tree, not to a verified commit or a backend.

Run from repository root:

```sh
python3 evals/enterprise_finance/evaluator.py
python3 -m unittest discover -s evals/enterprise_finance -p 'test_*.py' -v
```

Both commands exited 0 locally on 2026-10-29. The first reports category results and exits nonzero if fixture expectations fail; negative fixtures are expected to fail their corresponding category. The second checks the category of each negative case. No network, customer data, or external sources are used. The rights manifest distinguishes synthetic, unknown and unlicensed sources; only synthetic is admitted.

The input is structured and fixture-defined, not a document parser or a natural-language entailment model. Parsing checks exact expected fields and finite numeric fact values against the fixture using Decimal equality; units and periods compare explicit labels; calculations use exact Decimal values and sum, two-input difference or ratio; citations check source identifiers and rights, not passage-level support; conclusions are exact matches against an explicitly supplied allowlist. These checks do not establish real-world financial accuracy, source licensing, semantic grounding, or integration with a future backend. Fixture authors must independently define supported conclusions. Arithmetic requires identical nonempty unit and period labels for all inputs, including ratios; no conversion or cross-period arithmetic is supported. Division uses Python's Decimal context; no rounding policy or currency conversion is implemented.

Rollback: remove `evals/enterprise_finance/` from the worktree. C0 owns integration and any cross-machine validation.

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

`candidate.score_candidate` is a separate bounded synthetic-answer scorer for C-F cells and facts and the F02-R local lineage candidate. The answer key explicitly assigns each fact to its expected cell, dimensions, synthetic source and calculation result. It compares those fixed answers, including the parser's `unverified` status and the producer's lineage and rounding declaration; it does not infer facts or associations from live financial questions. A passing score is not evidence that a document or financial claim is verified. The legacy `evaluate` fixture interface remains separate.

The cross-boundary tests copy the current F02-P and F02-R modules, fixed C-F contract and its exception dependency into a temporary directory, run the real synthetic parser and arithmetic producer there, validate their C-F payloads, and score them against an independently written synthetic key. Test output records copied source SHA-256 identities. Override `F02_P_ROOT`, `F02_R_ROOT`, `CF_CONTRACT` and `ID_CONTRACTS` to select the intended local candidate files. Missing dependencies are test errors, not skips. Integration into a real consumer, association authority, real document extraction, customer scoring and independent acceptance remain separate.

`candidate.score_pdf_candidate(gold, parsed, associations, pdf_bytes)` is the legacy caller-supplied parse interface. It reports field and association comparisons but always reports `source=False` and `pass=False`: a hash and self-reported identity do not bind the parsed cells to the bytes.

`candidate.score_pdf_source(gold, pdf_bytes, associations, provider_facts=None, fact_reference=None)` checks the exact bytes against the fixed gold revision and calls the actual `PDFFinancialParser` itself on the selected physical page. Its `source` means those bytes were passed to the parser and their digest and parser identities match the reference; it does not authenticate the document's origin. Associations map each gold label to label and value locators `(page, table, row, column)`. It compares same-row label and numeric value, accepts at most one currency symbol declared by the gold (prefix or suffix), and requires unverified cells. It does not infer associations, currency, unit or period from the PDF or verify financial claims.

Optionally supply both `provider_facts` and `fact_reference`, each keyed by exactly the gold labels. The former contains real provider `SourcedFact.to_wire()` payloads, with `fact_ref` equal to the label; the latter supplies independent `value`, `currency`, `unit`, and `period` strings. The adapter compares the provider cell to the actual parsed value cell, the number to both the gold and the reference, and dimensions to the explicit reference. Those dimensions and the association remain caller-declared, not established by extraction. This is a narrow fixed-reference score, not an authority for facts or a live-question gate.

For the external Apple 2024 sample and C0 gold, the observed value cells were physical page 32 / table 1 / row 7 / column 2 (`391,035`) and page 32 / table 1 / row 35 / column 2 (`93,736 $`); the label cells were column 1. These coordinates are extraction observations, not gold-provided coordinates. Gold records 2024, `$` and millions from C0's source inspection; extraction does not establish period or unit association. All extracted cells remain `unverified`. The PDF and gold are external inputs and are not added to this repository.

Portable scorer tests use in-memory cells and bytes; cross-boundary tests additionally require the selected local producer and contract inputs. For real PDF checks, freeze the F02-P parser and `parsing.py` plus the F02-R fact module in a temporary package tree, use the bundled Python 3.12 with `pdfplumber`, and call `score_pdf_source` on the external bytes. Real consumer wiring and independent acceptance remain separate.

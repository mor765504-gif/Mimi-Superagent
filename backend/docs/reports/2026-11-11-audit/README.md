# Fixed-source release evidence

This private release maps assisthub `22d8ac928d87a8ca1b0ff4ea79f9e940d37daefe` into the paired layout. These reports retain their individual audit candidates, observation dates, original failures and incomplete coverage. Current source-state facts are maintained by root in canonical NEXT. [Fixed NEXT](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/program/NEXT.md)

## Product evidence retained

| Evidence | Recorded scope and boundary |
|---|---|
| [Core report](core-audit.md) and [coverage](core-audit.json) | 182 scoped production files reviewed at the report candidate. This supplies no whole-product or installed acceptance. |
| [Runtime report](runtime-audit.md) and [coverage](runtime-audit.json) | 162 scoped blobs eventually content-reviewed. Earlier incomplete checkpoints and corrected native identity remain in the original report. |
| [Adapters report](adapters-audit.md) and [coverage](adapters-audit.json) | 1,070 blobs, 64 reviewed, 955 scanned and 51 excluded. Semantic review remains incomplete. |
| [Delivery report](delivery-audit.md) and [coverage](delivery-audit.json) | 664 files, 121 newly read and 101 exact inherited reads. Remaining content and test boundaries stay explicit. |
| [Frontend report](frontend-audit.md) and [coverage](frontend-audit.json) | Incomplete semantic review and original reproduced failures retained at the recorded snapshot. |
| [Installed official canary](installed-official-canary.json) | Historical actual official A→C through the isolated installed module. Its observation does not cover this release's normal frontend/API path. |
| [c3 observations](candidate-c3-observations.json) | Export, isolated database migration, hosted CI and unsuccessful normal canary remain separately scoped. |

Original report mentions of `coverage.json`, temporary logs and worker directories resolve in their original audit context. The per-component JSON linked above contains the promoted scoped coverage. Original fixed-source reports retain their wording and original PASS/FAIL/UNVERIFIED results.

## Canonical-only bulk evidence

The cross-repository branch/worktree inventory and whole-repository file coverage remain at canonical fixed source paths. Their inventory counts do not establish semantic review or acceptance. [Repository inventory](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/reports/2026-11-11-audit/repository-index.json) · [Whole-repository coverage](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/reports/2026-11-11-audit/coverage.json)

The full proposal audit spans canonical planning, research and MGRS. Its 103-plan review and 112 original requirements remain recoverable with their original dispositions. AH-037 retains the explicit retirement recorded there. GenUI `02963441` retains its historical closure scope. The current fixed mapping also includes the adopted GenUI7bf and subsequent scroll, selection and release-entry repairs. Product requirements and maintenance plans remain in the release tree. [Proposal report](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/reports/2026-11-11-audit/proposals-audit.md) · [Proposal coverage](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/reports/2026-11-11-audit/proposals-audit.json)

The complete original dated overview preserves the combination's initial failures, later bounded repairs, integration chronology and deployment observations. [Original overview](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/reports/2026-11-11-audit/README.md)

## Promotion and recovery

Release selection and exclusions are declared in [sources.lock.json](../../../../sources.lock.json). Reusable promotion and rollback steps are in [source promotion](../../../../docs/SOURCE-PROMOTION.md). Root retains integration ownership. This scoped summary records the source boundary and adds no product acceptance result.

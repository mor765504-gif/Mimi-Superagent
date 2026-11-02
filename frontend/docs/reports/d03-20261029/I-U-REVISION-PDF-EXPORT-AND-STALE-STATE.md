# Revised PDF consumer and scoped stale-state verification

Tested frontend source: `2d062318a344588cfca1f3b30c06c95e66cf4166`, based on merged PR31 `09bde35ca1a891f3795b5bdf311e3451f31da708`. Tested backend source: `4b0b60befa7ee48404b0149ff18c256a9208f9c9`. Only four integration harness/test files change. Product UI, App registration, schema and HTTP classification remain at the merged baseline. Old closed PR30/31 do not contain this new delivery.

The user authorized public material acquisition. The controlled fixture uses the [official IBM 2025 Annual Report](https://www.ibm.com/downloads/documents/us-en/15db52348fc203a4): 124 physical pages, 3,644,305 bytes, SHA256 2d31534fce2e7cc0a462ebaac864677a465bf0491c9871cd862586e1b0543114. Its actual product parser reads Total revenue 2025 at physical44/printed42, table1,row11,column4, text 67,535. The actual browser edits that cell to 67535, reads the resulting current revision, asks a question, opens its approved original and downloads its export. Numeric evidence comes from the actual edited cell, not future revision facts seeded into SQL. Semantic selection, answer wording, host identity/grants and meeting minutes remain synthetic.

C0 independently ran revision mode with real Core child PID25860 and normal UI PID25858, exit0. App discovers29 server features and28 browser features, failed=[], generic route toast0. The same page confirms the controlled meeting action and refreshes with task counts0->1->1. New revision answer and citation contain Decimal67535, USD/million/2025; original PDF reconstruction matches the full source digest. Actual Chrome files match real Core export receipts: r1 283 bytes, revised350 bytes. Both export intents replay stably. C0 inspected the resulting normal UI screenshot; this is agent inspection, not human visual approval.

Each of four stale r1 requests (write, answer, export, download) is surrounded by fresh readonly Store snapshots and returns400. Each before/after snapshot is equal and all seven table groups are nonempty: document1, revisions2, edits1, jobs2, attempts2, answers1, exports1. Fingerprints include all columns, types and sorted complete rows; BLOBs contribute length plus digest. Scope is customer+document for document/revision/jobs and their attempts; canonical customer edit-key namespace across that customer's documents; full customer/principal/session/generation for answer/export rows. The latter two deliberately cover every document in the current session. Other customers and noncanonical edit keys are not observed. This proves equality for these seven scoped sets during these requests, not every possible runtime effect. A same-count field/BLOB/attempt mutation test proves those changes alter the digest.

Review139 found the prior137 absence-of-mutation assertions too narrow, without finding a real unwanted write. Review143 passes this142 coverage fix; no tests ran in that review. C0 independently repeated the browser assertions and checked four equal pairs/seven nonempty groups. Earlier137 positive and separate legacy124 negative-mode evidence remain separate; legacy mode was not rerun on backend138 in this revision run. Teardown watch polling logs503 and is not reported as a successful request.

C0 direct tests: four PASS, zero skips, exit0, including the actual product parser, fingerprint mutation sensitivity and existing output file/directory/dangling-symlink refusal before child launch. Earlier preparation135 was not a live consumer pass; it remains historical. Output roots must be fresh.

Reproduction from this UI checkout using the existing selected Python3.11.16 runtime:

```sh
PYTHONDONTWRITEBYTECODE=1 TMPDIR=<owned-short-temp-root> \
D03_BACKEND_ROOT=<backend-checkout> D03_UI_ROOT=<ui-checkout> \
D03_PUBLIC_FINANCIAL_PDF=<approved-IBM-PDF> \
D03_PUBLIC_FINANCIAL_OUT=<new-private-output-directory> D03_FINANCE_REVISION=1 \
<selected-python> -B tests/integration/fixtures/d03_public_financial_fixture.py
```

Direct tests: use the same declared backend/PDF/temp environment with `python -B tests/integration/test_d03_public_financial_original.py -v`. Without explicit asset/backend, one real-asset test skips; that is not real-asset acceptance. Private exact commands, source origins, Core/UI identities, downloads, snapshots and logs are retained in the original run's e8-144 independent verification checkpoint; PDF, DB, profiles and raw runtime evidence stay out of Git.

Current missing/running evidence is not part of this positive browser mode. The separate C0 actual Core->normal App HTTP144 probe passes503 current unavailable vs400 stale,403 denial and401 unauthenticated; its identity/PDF are synthetic and it does not establish browser UNKNOWN recovery. Owner-visible UNKNOWN/status/explicit-resume is still pending. No default OS/customer/provider, A10/A11, human visual, deployment or full D03 completion claim. Frontend has no configured check contexts; local PASS is not a CI-green claim.

# Private release source promotion

The release is a selected paired view of canonical assisthub at `99e226fe055008569b5017fdbb81d1504696527b`. The reviewed scope-cleanup baseline is `4412af98b22d4be049403c4f86fc507fe359609d`, mapped from `c291b6be25c9e2dadf644ea587efd2a514695669`. Root owns Git identity checks, reconciliation and integration. Historical import pins in `sources.lock.json` remain separate from the release mapping.

## Selection

| Canonical input | Release destination and purpose |
|---|---|
| Product backend source at repository root | Sole `backend/` implementation, including adapters, Core, database, deployment, migration and maintenance dependencies |
| `frontend/`, `mac/` | Same relative paths, paired with the fixed backend source |
| Release tools in `tools/` | Root `tools/`, preserving packaging and source-verification consumers |
| Root tests | Existing release tests at root `tests/`, other selected domain tests at `backend/tests/` |
| Canonical CI helpers and their workflows | `backend/.github/`, paired source inputs used by helper regression tests |
| Release CI | Existing root `.github/` workflows retained with their own provenance |
| Product architecture, plans, scoped reports and guidance archives | Relevant release documentation with explicit source identities and historical authority boundaries |

The exact excluded canonical source paths are in `release_mapping.excluded_source_paths` in [sources.lock.json](../sources.lock.json). They cover four cross-repository inventory/proposal artifacts and eight nested ASLI, Jeon and Research OS guidance originals. Their fixed canonical paths preserve exact recovery. The [scoped evidence summary](../backend/docs/reports/2026-11-11-audit/README.md) supplies release navigation and source links. The [nested archive manifest](../backend/docs/history/guidance-20261111/nested/manifest.json) covers the nine retained product area originals.

Consolidated research/projects, incoming snapshots and multi-project repository-consolidation tooling stay within their existing canonical responsibility boundaries. Broad directory copying must apply the explicit exclusions before adding source leaves. A proposed exclusion still requires examination of actual consumers, original import provenance and recoverability. Preserve original licenses, unique release assets, historical outcomes and requirements.

## Consumer checks

`backend/engineering/parallel_control` remains part of the installed payload and is imported by workshop control, CLI and native observation consumers. Its tests remain required for that compatibility boundary. Changes to this dependency return to canonical source for coordinated producer/consumer repair.

Runtime snapshots under `backend/vps/` and old test/fixture trees retain their existing content. Bridge tests read saved caller source through `RELEASE_DIR`, and packaging/export tooling explicitly selects portable VPS inputs. Snapshot age and an unset test environment variable supply no retirement proof. Inspect a concrete consumer and its replacement before proposing removal.

The whole-repository audit `coverage.json` is distinct from organization-observation coverage files. Frontend organization harnesses and `backend/core/tests/test_ui26_org_actual.py` create/read their own temporary `coverage.json`. Those fixtures remain in place.

## Repeatable promotion

1. Root fixes canonical and release identities, source checkout, import base, paired consumers and ownership. Compare selected source changes with both the original import base and independent release changes.
2. Read the source lock's mappings, exact exclusions and documentation overlays before copying. Preserve local independent changes and return reusable implementation fixes to assisthub.
3. Apply selected deltas to the paired destinations. Keep runtime, tests, rebuild/deploy/migrate inputs, licenses, unique history and necessary evidence in their dependency closure.
4. For a newly copied bulk artifact proposed for exclusion, verify identical bytes at its fixed canonical recovery path and confirm absence from the original release baseline. Inspect code, tests, packaging, CI and document consumers. Resolve live references with a scoped summary or a fixed source link.
5. Preserve historical originals byte-for-byte. Filter release archive manifests to retained entries while linking the complete canonical manifest. Declare any navigation/summary overlays and maintain the fixed source commit in the source lock.
6. Validate exact removed paths, recovery hashes, remaining archive hashes, changed links/anchors and write scope. Verify unchanged maintenance/tests/runtime and prior receipts. For documentation-only cleanup use those checks. Product changes require affected practical verification and paired candidate acceptance under the existing protocol.
7. Supply root with exact changed/deleted paths, commands, results, evidence boundaries and rollback. Root independently reviews and performs the normal Git workflow.

## Recovery

The fixed canonical source preserves each excluded artifact at its original path. The original cleanup recovery pin remains c291 in the source lock. In the assigned local environment, `../frozen-c291b6be` supplies those bytes, while `../frozen-230b2758` supplies the current paired source. A root-approved restore copies only the requested path back to its mapped destination, verifies its recorded hash and reconciles the exclusion declaration and references. Restore replaced release summaries/manifests from the same fixed source where appropriate. Keep the release NEXT wrapper and existing release-specific differences.

The cleanup preserves earlier attempt receipts under their original identities. Their mapping counts describe those candidates. Root applies the source-lock exclusions and declared overlays when verifying the cleaned candidate. Product installation, provider and production acceptance retain their existing evidence boundaries.

## Fixed 64a promotion

The paired source includes adopted GenUI7bf, scroll/selection and fresh-install flag changes, adapter/socket/recovery/CI repairs, group profile binding `201249c0`, durable Feed/delivery `41785a55` and exact egress `10bd17d5`. All twelve canonical exclusions and six documentation overlays remain explicit in the source lock. Historical cleanup recovery links retain c291. The NEXT overlay uses current canonical text with a release-snapshot header and a fixed canonical link for the excluded proposal report. Other archive and summary links retain their original evidence pins.

The local promotion receipt and hash mapping are under `.local/release-promotion-64a/`. Results there apply to the fixed mapped candidate and their declared fixture scope. Original c291 receipts retain their original results. Root owns separate fixed-source CI, integration and any deployment.

## Fixed 230b promotion

The paired view now maps `230b2758c0e6d42e73619f7cf5141ee555b5594e`, supplied by Root as tree-identical to the fully CI-tested `774bb96f4f88b5219413d757854b4b78aeec5ffb`. Git/CI identity confirmation remains Root-owned. The exact delta from 64a contains six paired-layout test helpers, the source NEXT, the adopted M6 specification amendment and two fixed observation reports. Production implementation bytes retain their previous mapping.

The six declared overlays, twelve exclusions, private scope, original cleanup recovery pins and prior acceptance outcomes are preserved. The NEXT retains its release-snapshot wrapper and fixed canonical link for the excluded proposal report. The helper repair uses the actual canonical or paired backend marker and records logical-to-physical fixture mappings and module origins.

Exact before/after paths, hashes, commands and fresh affected results are in `.local/release-promotion-230b/REPORT.md` and adjacent JSON receipts. Earlier 64a full-suite results retain their original source and fixture scope. Root owns final candidate acceptance, commits, upload, integration and deployment.

## Memory-source candidate

The signed native chat, memory provider, prompt projection and regression cases are paired from [the fixed canonical source](https://github.com/mor765504-gif/assisthub/commit/e381f8d449ed949c9a35ccaf2329e3cdfc6cd617). The native message store supplies the excerpt. Core retains the current fact and its scoped reference. The source and paired in-process checks use SQLite and the pinned Hermes host. Live model and deployment acceptance remain open.

The follow-up source commit also initializes the private installation marker in the existing pre-listener test fixture. The Core factory and ownership assertions still run in full.

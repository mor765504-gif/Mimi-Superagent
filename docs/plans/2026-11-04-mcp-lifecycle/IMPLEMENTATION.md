# MCP isolation and lean-home implementation slice

2026-11-04. User requested implementation, an isolated branch/independent PR, and explicitly prohibited merge, deployment and public publication. Any production behavior change needs a concrete plan and approval. This source branch starts at Mimi main `dd9ae5c0720f8db78ac953ac99a770295de844d6`; no production action is included.

## Evidence and preservation

PR4 is merged at52b13501; main also includes motion PR6 and isolated recovery PR7. Preserve overview, bilingual controls, material assets, original layout and accepted behavior. PR5 remains open Draft at e8281d3; its fixed design baseline7ed2a2ec is older than main and contains documentation only. Its19 MCP filenames and41 indexed IDs are inventory scopes, not19 services or41 browser modules. Current index has30 lines and11 reuse IDs;28 browser modules exist. assisthub PR350 remains open/unmerged at7b9fddd; its generator is a reference candidate, not the runtime authority.

Current code eagerly traverses all featureEntries, statically imports enterprise.js and starts its producer. Runtime has no complete owner removal for actions/mounted entries, and legacy prototype wrappers cannot be released safely out of order. Core MCP visibility is a static catalog plus optional Moodle capability; actual named-tool registry has no per-invocation authority binding. Finance already has current host identity, customer/document policy, generation fences and typed approval ports.

Existing separate work is retained: DraftPR8/profile-native integration, C4 GU authority PR457 and local localization work are not merged or copied wholesale into this independent slice. Shared source owners are isolated by worktree.

## Goal and non-goals

Deliver ordinary home → enterprise finance → ordinary home with actual deferred module loading, independent view resources, preserved chat/background/approval/notification behavior, and tool invocation authorization independent of page state. Keep all41 indexed IDs reachable through the existing index/registry and aliases. Finance remains a native Core/host surface; do not invent a finance MCP wrapper. Do not split19 services, create a second Core writer/auth database, change persona, weaken tenant/document/approval policy, or treat fewer prompt tools as authorization.

## Build and acceptance DAG

1. Current index/dependency audit → lifecycle manifest and baseline browser capture.
2. Runtime owner lifecycle → generator descriptors → lazy main and finance-specific producer.
3. Current host invocation authority → Core MCP discovery/call + registry guard → original native MCP RPC and finance/import effect boundaries.
4. Join same candidate → real temporary Core/App/JSON-RPC and browser journeys → focused regressions and independent review → independent PR only.

Frontend and backend packages have disjoint write sets. Root owns joint interfaces, Git, report and PR. Implementation uses task-local headless workers; no worker merges or deploys.

## Frontend contract

Use a small lifecycle manifest alongside the owning index; generate registry metadata rather than editing generated JS. Include ID/owner/reuse aliases/dependencies/entry actions/views/lifetime. Validate completeness, cycles and duplicate ownership. Provide single-flight ensure/activate/deactivate/unmount with action/subscription cleanup, captured first-action payload, retry after failure and safe concurrent activation.

Bootstrap retains actual chat/GenUI and necessary approval/notification lifetimes; inspect attachment dependencies instead of inventing an empty controller. Nonessential feature loaders do not run at home. Enterprise heavy code and producer start only for requested finance demand; do not incidentally configure meetings/browser. Keep lightweight entry/navigation available. Finance departure releases reads/watch/viewer/URLs/timers/DOM, retaining committed/pending operation records and request keys. UI departure never issues business stop/cancel.

Provide owner-scoped wrapper support and non-LIFO tests. Unconverted raw-wrapper owners must be explicitly session-retained; do not claim successful independent unload for them. Identity/generation changes retire old consumers/results synchronously. bfcache restoration must revalidate identity and rebuild/reload explicitly. Preserve overview behavior and original prototype/style provenance.

## Invocation contract

One exact canonical capability map and current trusted host binding port are shared by discovery and actual invocation. Identity/tenant/profile/account/task scope comes from registered host authority; no browser page, model role/owner, `_meta` claim or tool argument grants it. Carry an opaque host binding outside business args, resolve current authority in Core, and reject missing/stale/revoked bindings. Do not turn global Core owner/scope into purported per-user authentication.

Guard registry dispatch before reader/provider/writer, and recheck asynchronous release/effects at the appropriate existing fence. Core MCP cached names/direct calls and direct Core/registry paths cannot bypass the bound policy. Native MCP handlers use their captured raw server/tool pair; generated mcp__ names are lossy and must not be parsed as authority. Do not rely only on fail-open pre_tool_call hooks. Context projection may omit otherwise-authorized tools; enabled/authorized state is a separate decision.

Finance adds operation-level permission intersected with existing customer/document/processing/export/approval rules, including early import branches, direct import ports and actual effect_context. Existing operation metadata is configuration, not a permission grant. Preserve internal receipts/pending jobs on revoke; deny new effects/release instead of deleting/replaying work. Aggregated summaries must not expose disabled/unallowed source data.

## Verification and rollback

Capture baseline and candidate on the same controlled host: initial JS/CSS requests/bytes, actual mount set, business calls, watch/timer/subscription counts and browser request/activation/receipt latency (technical metrics, not a claimed stopwatch app-opening measurement). Home has no finance/meeting/browser producer calls or specialized bundle loads. Exercise first/repeated finance entry, failure/retry, non-LIFO release, late import after identity switch, navigation/bfcache, draft preservation and chat/approval/notification/background continuity.

Use actual temporary Core socket + MCP JSON-RPC and real host finance/import adapters, with external providers explicitly synthetic. Check discovery then revoke, cached aliases/direct dispatch, forged binding metadata, tenant A/B same IDs, approval-wait revoke, pending recovery and zero protected reads/effects on denied admission. Keep all41 indexed routes resolvable and desktop/narrow/keyboard/zh-en/reduced-motion coverage. Preserve old failures and fixed baselines. Do not claim production/provider/OS sandbox isolation from these tests.

Rollback is source/config reversal before activation; no data deletion or permission re-enablement. Production rollout is not part of this PR and requires the user's later approval.

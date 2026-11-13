# Mimi Upgrade Implementation Plan

> For agentic workers: execute one package at a time with the repository's normal TDD / verification discipline. One primary writer only; do not spawn a reviewer for every micro-step.

**Goal:** Deliver the approved 2026-09-29 Mimi upgrades without rebuilding AssistHub or repeating the 2026-09-27 coordination failure.

**Architecture:** Preserve Hermes as interaction runtime and Lean Core as canonical state. Add bounded function-oriented adapters for Luna/public research, ebooks, secretary-school learning, subscriptions, and targeted Frugal enhancements. Deterministic code owns state, calculation, security and file verification; model calls are scoped execution steps.

**Tech Stack:** Existing Python/SQLite/AF_UNIX Core, Hermes/MCP/Lark integrations, OpenAI Responses API for runtime Luna, existing provider/browser infrastructure, current systemd/release pattern.

**Spec:** CONTROL.md plus EXECUTION.md, FRUGAL.md, EBOOKS.md, SCHOOL.md and SUBSCRIPTIONS.md in this directory.

## Global Constraints

- Preserve all unique main and area/frugal work; never merge by branch name alone.
- Re-observe production before changing it.
- Do not run an old Core against a newer production schema.
- Core remains the sole canonical SQLite writer.
- Network/model/file I/O stays outside SQLite transactions.
- Secrets never enter Git, model prompts, Core state or delivery logs.
- No VPN/firewall/network changes in this programme.
- No automatic payment, booking, DRM bypass, captcha bypass or account-purchase flow.
- A real external effect requires a durable receipt/readback; unknown effect stays unknown.
- Existing profiles/persona remain byte/behavior compatible unless the package explicitly adds one new profile.
- Only affected tests run during package work; P9 does the cross-package review.
- Every package ends with one revertable change group and a short delivery note.
- Product deployment and GitHub merge are separate facts.

## Review Focus

1. Schema divergence: main schema7 vs Frugal schema8 must be reconciled before any new migration number.
2. Trusted ingress: model/user text cannot manufacture owner/chat/request_key/material authorization.
3. Cancellation and stale attempts: a late result cannot overwrite a newer/cancelled request or deliver externally.
4. Source claims: model output cannot promote unverified claims, prices, versions or book completeness.
5. Cross-profile isolation: secretary-school learning and released skills cannot mutate other profiles' memory/persona/tools without explicit release.

---

# P0 — Reconcile the actual baseline

**Goal:** Establish the one safe construction base before writing product code.

**Read first:**
- AGENTS.md
- [仓库控制历史来源（收敛前固定版本）](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/docs/architecture/REPOSITORY.md)
- docs/architecture/LEAN_CORE.md
- docs/SERVER_STATE.md
- area/frugal evidence and current code
- open PRs touching deploy/hermes, Core, Google/MCP trust gating

**No product files are modified until the baseline note is complete.**

### Task P0.1: Repository divergence

Check:
- origin/main SHA;
- area/frugal SHA;
- merge base;
- unique commits/files both directions;
- current open PRs touching overlapping paths;
- working tree cleanliness.

Expected output in the worktree delivery note:
- exact SHAs;
- list of Frugal assets to preserve;
- list of main assets added after Frugal fork;
- conflicts requiring deliberate integration.

Stop if a unique production-critical asset would be deleted by the intended merge.

### Task P0.2: Core schema and production release

Observe current deployed:
- Core release;
- contracts.SCHEMA_VERSION;
- database schema_meta;
- migration file set;
- blobs path;
- current writer process;
- consistent backup method.

Acceptance:
- production schema and code compatibility known;
- backup path tested/readable;
- next migration number reserved only after Frugal v8 integration.

Never copy main schema7 Core over schema8+.

### Task P0.3: Hermes profile/plugin truth

Observe:
- installed Hermes version/commit;
- actual frugal profile config;
- PluginManager entry for frugal_ingress;
- hooks registered;
- flight MCP tools/list;
- bound Lark app/profile identity;
- current gateway/service release.

Compare to 5849b1b. If already deployed, do not reapply. If absent, mark P1 as minimal integration/deploy.

### Task P0.4: Engineering worker interface

Verify installed Codex CLI with:
- codex --version
- codex exec --help
- current authenticated status without printing secrets

Choose the actual GPT-6 worker model from available engineering configuration. Record the exact name in the private worktree note; do not hardcode a speculative API model into product docs.

Acceptance P0:
- baseline frozen;
- no production mutation;
- one integration worktree/branch selected;
- P1/P2/P8 can be assigned with exact base.

---

# P1 — Integrate Frugal and prove the real ingress

**Spec:** FRUGAL.md sections 1–5.

**Files likely touched:**
- existing area/frugal files only as needed
- core/assisthub_core/contracts.py
- core/assisthub_core/store.py
- core/assisthub_core/server.py
- core/assisthub_core/schema_v8.sql
- core/assisthub_core/travel/
- adapters/flight_compare/
- deploy/hermes/frugal/
- deploy/hermes/plugins/frugal_ingress/
- deploy/hermes/skills/flight-compare/

### Task P1.1: Integrate Frugal v8 into current main

Create an integration branch/worktree from current main. Bring only the required unique Frugal commits/files, reconciling current main changes manually.

Tests:
- Core from zero applies migrations through v8;
- schema7 upgrades to v8;
- newer-than-supported schema is refused;
- existing main Core tests affected by imports/migrations;
- existing travel tests.

Acceptance:
- no unique main changes lost;
- no Frugal feature silently dropped;
- CONTRACT/SCHEMA values match migration files.

### Task P1.2: Ingress regression

Use actual Hermes installed version or an isolated copy matching production.

Tests:
- config explicitly enables frugal_ingress;
- PluginManager marks it enabled;
- pre_llm_call registers trusted turn/material;
- pre_tool_call replaces untrusted request_key;
- verified user_id/open_id alias maps only within the bound chat;
- wrong user/chat/missing identity rejected;
- old profiles build the same persona content/toolsets where unaffected.

### Task P1.3: Local cross-boundary smoke

Run:
- actual Hermes PluginManager;
- flight MCP subprocess;
- Core socket;
- one provider fixture/live-safe public query as allowed;
- delivery adapter in non-sending/fake mode.

Acceptance:
- one compare request produces comparison_id;
- one provider result persists;
- duplicate message remains idempotent;
- no watch is created.

### Task P1.4: Live gate

Only when current production action is authorized:
- deploy minimal integrated release;
- confirm actual plugin enabled;
- send one future-date flight query from the real Frugal Lark conversation;
- confirm comparison exists and current result is delivered;
- execute one safe card action such as verify/refresh;
- inspect delivery receipt/readback.

LIVE_VERIFIED only after the client-visible result is observed. Otherwise record LIVE_PENDING.

Rollback:
- revert profile/release pointer;
- preserve schema8 tables/data;
- do not clear travel rows.

---

# P2 — Shared intelligence execution

**Spec:** EXECUTION.md sections 1–6.

**Create:**
- adapters/intelligence/__init__.py
- adapters/intelligence/contracts.py
- adapters/intelligence/policy.py
- adapters/intelligence/openai_client.py
- adapters/intelligence/runner.py
- adapters/intelligence/evidence.py
- adapters/intelligence/usage.py
- adapters/intelligence/tests/test_contracts.py
- adapters/intelligence/tests/test_runner.py
- adapters/intelligence/tests/test_usage.py

**Modify only as needed:**
- dependency lock/requirements for isolated adapter environment
- Core usage spool/bridge integration if current record_usage cannot be called directly

### Task P2.1: Contracts

Implement ExecutionRequest/Context/Result and Budget as explicit typed structures.

Tests:
- unknown task_kind rejected;
- model input cannot inject owner/profile/file path permission;
- invalid budget rejected;
- status enum closed.

### Task P2.2: Direct OpenAI client

Implement one Responses call with injectable transport for tests.

Tests using fake transport:
- structured result parse;
- response model captured;
- refusal/truncation handled;
- 401/403 fail without retry;
- 429 bounded retry;
- timeout -> uncertain when provider execution cannot be ruled out.

Then run one explicitly authorized low-cost real API smoke:
- one tiny structured output request;
- save actual request/model/usage metadata;
- no web search yet.

If credentials/model unavailable, mark the real smoke BLOCKED but continue fake/local tasks.

### Task P2.3: Function loop

Implement local read-only tool registry and function_call_output continuation.

Tests:
- zero function call;
- one function call;
- multiple calls;
- unknown function rejected;
- bad args rejected;
- cancellation before next call;
- total local-call budget enforced.

Run one real API smoke with a harmless local echo/lookup function when authorized.

### Task P2.4: Usage sink

Map every provider response attempt to existing Core usage fields.

Tests:
- unique attempt id;
- cached tokens not double counted;
- missing billing data -> NULL/unknown;
- Core unavailable -> local spool;
- resend spool idempotent.

Acceptance P2:
- LOCAL_VERIFIED for contracts, loop, usage;
- real API status separately noted;
- no business module yet depends on it until P3/P4/P5/P7.

---

# P3 — Public web and GitHub research

**Spec:** EXECUTION.md sections 7–12.

**Create:**
- adapters/public_research/__init__.py
- adapters/public_research/contracts.py
- adapters/public_research/service.py
- adapters/public_research/web.py
- adapters/public_research/github.py
- adapters/public_research/evidence.py
- adapters/public_research/mcp_server.py
- adapters/public_research/tests/

**Core:** add the smallest persisted research request/result relation required for get_research_result. Prefer one resource-request structure over a new research database.

### Task P3.1: Persisted request/result

Interfaces:
- create_research_request(...)
- record_research_result(...)
- read_research_result(...)

Tests:
- owner/profile scope;
- duplicate trusted message idempotent;
- cancellation/stale result fenced;
- get does not rerun provider.

### Task P3.2: Web adapter

Expose a bounded public research call through P2.

Tests:
- sources preserved;
- unsupported/insufficient result stays partial/unknown;
- query language preserved;
- domains enforced when supplied;
- no private context fields serialized.

Real smoke:
- one current public fact with at least one source;
- inspect the source annotation/readback.

### Task P3.3: GitHub adapter

Implement repository search, repository metadata and exact file/ref read using existing connector/runtime capability when available; otherwise minimal GitHub REST GET wrapper.

Tests:
- URL/ref/path encoding;
- pagination;
- exact ref used;
- binary/large files return explicit unsupported;
- owned/private repo requires allowlist;
- private content not forwarded to web_search.

### Task P3.4: MCP integration

Expose:
- research_public
- inspect_github
- get_research_result

Update only the profiles intended to use public research. Keep current Parallel path until live smoke succeeds.

Live acceptance:
- real Hermes turn -> tool -> source-linked result -> original conversation;
- second get retrieves same result with no extra provider usage.

Rollback:
- disable new MCP;
- restore previous default web tool;
- retain usage/evidence.

---

# P4 — Ebook resource and delivery

**Spec:** EBOOKS.md.

**Create:**
- adapters/ebook_acquire/...
- adapters/resources/download.py
- adapters/resources/pdf_verify.py
- adapters/resources/epub_verify.py
- adapters/resources/safe_paths.py
- tests for each
- minimal Core resource tables/repository/service
- next migration after v8

### Task P4.1: Resource persistence

Define:
- resource request
- source result/candidate snapshot
- artifact
- delivery receipt

Tests:
- owner/profile scope;
- version fencing;
- duplicate request idempotency;
- same sha reuses bytes but not authorization;
- cancellation blocks late delivery.

### Task P4.2: Work/Edition identity

Implement book identity merge with deterministic metadata first and P2 entity_resolve for ambiguity.

Tests:
- same title different author separate;
- same work different translator separate editions;
- original + Chinese translation linked work but separate edition;
- unknown ISBN allowed;
- model cannot add confirmed ISBN absent from sources.

### Task P4.3: Source adapters

Implement Open Library, Internet Archive metadata/file list and public-web discovery behind one source contract.

Tests:
- pagination;
- source failure isolated;
- metadata-only not downloadable;
- preview/borrow/login/direct-download separated;
- one selected IA file downloaded, never whole item by default.

### Task P4.4: Safe acquisition

Implement streamed temp download, redirect validation, size/time limits, hash and Core adoption.

Tests:
- private/link-local SSRF refused;
- redirect rechecked;
- remote filename traversal refused;
- partial/cancelled temp file not adopted;
- same content hash dedupes.

### Task P4.5: PDF/EPUB verification

Tests:
- HTML login page with .pdf rejected;
- corrupt PDF;
- valid PDF format with identity uncertain remains uncertain;
- preview stays partial;
- EPUB traversal rejected;
- ZIP bomb/resource limit rejected;
- broken OPF/spine rejected;
- valid EPUB identity matched separately from completeness.

### Task P4.6: Delivery

Reuse existing Lark upload/send path or add narrow document upload/send adapter.

Tests:
- target current chat only;
- unknown send not blindly retried;
- delivery receipt persisted;
- expired/revoked private link denied if fallback link is used.

Live acceptance:
- one lawful English open ebook;
- one Chinese sample;
- one work with distinct Chinese editions;
- actual file arrives to user and can be opened with Books.
Record edition correctness and completeness separately.

---

# P5 — Secretary-school learning

**Spec:** SCHOOL.md sections 1–9.

**Create:**
- adapters/secretary_school/mcp_server.py
- adapters/secretary_school/service.py
- adapters/secretary_school/reader.py
- adapters/secretary_school/notes.py
- adapters/secretary_school/tests/
- Core learning repository/service + migration
- deploy/hermes/secretary-school/ROLE.md
- deploy/hermes/secretary-school/config.sample.yaml
- deploy/hermes/secretary-school/.env.example
- narrow profile ingress if existing trusted ingress cannot safely generalize

### Task P5.1: Enrollment grant

Expose enroll_learning_book and revoke/status operations.

Tests:
- downloaded/uploaded book alone not enrolled;
- ordinary chat not enrolled;
- trusted user action creates grant bound to artifact revision;
- wrong owner/profile rejected;
- source revision change blocks stale study.

### Task P5.2: Unit reader/progress

PDF and EPUB locators per SCHOOL.md.

Tests:
- deterministic next unit;
- explicit unit inside allowed range;
- out-of-range rejected;
- commit progress idempotent;
- crash before commit does not advance;
- crash after commit resumes next unit.

### Task P5.3: book_note

Call P2 with only current source unit plus necessary prior notes.

Tests:
- quoted/source text must be found or flagged;
- author claim separate from model proposal;
- unknowns retained;
- conflicting sources coexist.

### Task P5.4: Scoped recall

Implement first-pass normalized English/Chinese lexical index.

Tests:
- source grant filter applied before result exposure;
- revoked source disappears;
- exact title/author works;
- basic Chinese recall;
- English recall;
- no cross-profile memory leak.

Do not install Hindsight/OpenViking in this task.

### Task P5.5: Profile isolation

Check actual Hermes version for background review, /learn, skill_manage, curator and external memory auto-write paths. Disable/remove write tools rather than relying on prompt text.

Acceptance:
- school profile has only intended learning/read tools;
- no public web/shell/production write tools;
- existing profiles persona/tool lists unchanged.

Live acceptance:
- user explicitly enrolls one real book;
- study at least two units;
- progress survives new session/restart;
- query returns source locators.

---

# P6 — Skill candidates and controlled release

**Spec:** SCHOOL.md sections 10–16.

**Create/modify:**
- adapters/secretary_school/skills.py
- adapters/secretary_school/publisher.py
- skill validation tests
- Core action type and executor for secretary_skill_publish
- released skill directory/manifest structure
- no direct skill_manage production write path

### Task P6.1: Candidate format

Implement versioned candidate:
- trigger
- inputs
- procedure
- required tools
- outputs
- stop/failure rules
- provenance
- applicability/counterexample
- validation state

Tests:
- missing real tool -> procedure_only/blocked;
- no source -> cannot move to awaiting approval;
- revisions change content hash/version.

### Task P6.2: Scenario validation

Require positive, negative and missing-capability scenarios.

Tests pin each result. A model saying “looks good” is not validation evidence.

### Task P6.3: Approval action

Extend existing action_requests with secretary_skill_publish P2 or equivalent explicit approval level.

Tests:
- approval binds content hash + target profiles;
- modified candidate invalidates approval;
- expired/cancelled approval cannot execute;
- model-generated approval text has no effect.

### Task P6.4: Publisher/readback

Publisher writes immutable version + manifest, atomically updates current pointer, then checks target Hermes skills list/view.

Tests:
- partial write never becomes current;
- local same-name shadowing detected;
- readback failure -> unknown/failed, not published;
- ordinary school process lacks filesystem permission.

### Task P6.5: Revoke/rollback

Tests:
- switch to prior approved version;
- remove current when no prior version;
- source revoke marks dependent release needs_review;
- existing audit records preserved.

Live acceptance requires a separate explicit user approval of an actual candidate.

---

# P7 — Flight intelligence and source expansion

**Spec:** FRUGAL.md sections 6–10.

**Create/modify:**
- adapters/flight_compare/intelligence.py
- adapters/flight_compare/promotions.py
- adapters/flight_compare/mcp_server.py
- frugal ingress tool allowlist/mapping
- flight skill docs
- optional one provider at a time

### Task P7.1: Promotion extraction

Tests:
- missing fields remain unknown;
- evidence locator required;
- wrong market/currency excluded from confirmed recommendation;
- advertised maximum not treated as realized discount;
- Luna unavailable leaves existing quote intact.

### Task P7.2: find_travel_promotions

Implement narrow tool tied to existing comparison.

Tests:
- query cannot override confirmed trip constraints;
- wrong owner/comparison rejected;
- repeated trusted request idempotent;
- candidate goes through validation/Core;
- no implicit watch.

### Task P7.3: One-source increments

For each new provider:
- capabilities contract;
- source_group;
- parser fixtures;
- one live-safe query;
- source-specific failure state;
- cleanup/resource release.

Do not batch five speculative OTA parsers into one change. Keep full catalog gaps visible.

---

# P8 — Subscription assets

**Spec:** SUBSCRIPTIONS.md.

**Create:**
- Core subscription repository/service + migration
- adapters/subscriptions/ with MCP/ingest/reminder logic
- tests

### Task P8.1: Asset and observation model

Implement subscription asset, observation and reminder records.

Tests:
- original currency retained;
- unknown renewal nullable;
- plan version history;
- duplicate invoice idempotent;
- cancellation keeps historical cost.

### Task P8.2: Named tools

Expose:
- get_subscriptions
- record_subscription
- record_subscription_observation
- manage_subscription_reminder

Permissions follow existing P0/P1 semantics; payment/renewal purchase is not a tool.

### Task P8.3: Source extraction

Reuse P2 for non-structured bills/emails.

Tests:
- unsupported field -> unknown;
- source locator required;
- model cannot convert usage into balance;
- stale observation surfaced.

### Task P8.4: Reminder projection

Reuse existing jobs/scheduling/notification mechanisms.

Tests:
- no renewal date -> no fake reminder;
- actual renewal updates next date;
- cancelled asset stops future renewal reminder;
- provider balance unavailable != zero.

Live acceptance may use one user-confirmed subscription and one real renewal observation; do not touch VPN configuration.

---

# P9 — Cross-package closeout

### Task P9.1: Requirements checklist

For every implemented package record:
- code status;
- deployment status;
- live status;
- tests actually run;
- real external samples;
- uncovered cases;
- rollback.

Unimplemented packages remain NOT_STARTED/BLOCKED, not silently omitted.

### Task P9.2: Focused cross-boundary review

One fresh capable reviewer checks:
- Core single-writer violations;
- trusted ingress;
- secret leakage;
- stale attempt/cancellation;
- action approvals;
- file SSRF/path/archive limits;
- evidence promotion;
- cross-profile memory/skill leakage;
- migration rollback;
- usage accounting.

Do not rerun every unchanged suite solely for a bigger test count.

### Task P9.3: Live regression

Only affected existing capabilities:
- old secretary profile starts and handles a normal message;
- Google/Moodle/SRE paths touched by shared Hermes/Core changes get one relevant smoke;
- Frugal query;
- ebook delivery;
- school recall;
- subscription read.

VPN/network tests only if the programme actually changed network code, which it must not by default.

### Task P9.4: Documentation promotion

When a feature is truly live:
- update relevant component README;
- update docs/program/NEXT.md;
- update docs/SERVER_STATE.md with dated observation;
- move stable architecture conclusions to docs/architecture only if they are now current;
- archive or mark this plan appropriately under repository policy.

Final delivery note is one concise record: changed, verified, uncovered, rollback. No duplicate evidence package.

---

# Execution handoff

User has already selected the execution method: Opus 5.5 as controller, one GPT-6 worker as implementer. The controller must not ask the user to choose subagent-driven/native again.

Start with P0 and return its bounded baseline result. P0 performs no product implementation. After P0, the controller may schedule P1, P2 and P8 according to real dependencies and current authorization; only one worker writes code at a time.
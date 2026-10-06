# Universal Link Intake Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generalize ChatGPT Share Intake into one URL-to-material pipeline covering the frozen 12 sources without changing MaterialRef v1.

**Architecture:** Create a new `adapters/link_intake` core with LinkResolution and provider ports, then keep `adapters/share_intake` as a compatibility facade during cutover. Resolution, byte acquisition, Core material adoption, derivation, and delivery remain separate receipts.

**Tech Stack:** Python 3.11+, stdlib-first, SQLite, unittest; existing adapter/runtime dependencies only where explicitly named.

**Spec:** `../D0.2-CONSTRUCTION-DESIGN.md`

## Global Constraints

- No production deployment, VPS mutation, credential changes, or real external sends are authorized by this plan.
- Shared schema/contracts/registry have exactly one owner: I0.
- Do not add `case_steps`; Task/Waiting/Event remain step owners.
- Do not change MaterialRef v1 for Universal Intake.
- Google Calendar remains projection-only for v0.1.
- Research OS remains scholarly workflow authority until a consumer census proves a narrower change safe.
- New paths start shadow/read-only where possible; cut over one consumer path at a time.
- TDD for every product behavior; exact fixture-only target simulations are not product acceptance.
- One logical, revertable commit per task.


## Review Focus

- URL resolution never mints a MaterialRef before bytes are verified.
- Redirect to private/link-local addresses is blocked per hop.
- Large video/audio never enters Core JSON/base64 line transport.
- One provider failure cannot break other providers.
- Analysis/publish failure does not erase successful original acquisition.

---

### Task 1: Freeze LinkResolution and provider protocol

**Files:**
- Create: `adapters/link_intake/__init__.py`
- Create: `adapters/link_intake/contracts.py`
- Create: `adapters/link_intake/providers/__init__.py`
- Create: `adapters/link_intake/tests/test_contracts.py`

**Interfaces:**
- `LinkProvider.can_handle(url: str) -> bool`
- `LinkProvider.resolve(url: str, host_ctx: Mapping) -> LinkResolution`
- LinkResolution contains source/source_id/canonical_url/kind/title/author/published_at plus candidate representations with ephemeral locators; no sha/blob_ref before fetch/adopt.

- [ ] Strict contract tests, unknown fields, private credentials, expiry metadata.
- [ ] Commit `feat(intake): add universal link contracts`.

### Task 2: Implement secure resolve/fetch/adopt pipeline

**Files:**
- Create: `adapters/link_intake/service.py`
- Create: `adapters/link_intake/fetch.py`
- Create: `adapters/link_intake/tests/test_service.py`
- Reuse: Core `materials.adopt_original`.

**Interfaces:**
- `resolve(url, options) -> LinkResolution`
- `fetch(resolution, candidate_ids) -> staged refs/job`
- `adopt(staged_ref) -> MaterialRef`
- `derive(material_ref, requested_outputs) -> Evidence/ProviderJob refs`
- `publish(selection, delivery_binding) -> delivery receipt`

- [ ] RED interrupted download -> no MaterialRef.
- [ ] RED >8 MiB -> only staged/blob ref crosses control plane.
- [ ] RED each redirect hop into private network.
- [ ] Adopt verifies bytes through existing Core material service.
- [ ] Separate statuses for original acquired vs ASR failed.

### Task 3: Lifecycle and authorization

**Files:**
- Create: `adapters/link_intake/retention.py`
- Create tests.
- Modify `adapters/search_evidence/extract.py` only if shared read-time material authorization contract is approved by I0.

**Interfaces:**
- Ephemeral resolution/snapshot TTL is distinct from adopted material lifetime.
- Active derive job owns durable material ref before temp cleanup.
- Revocable private material rechecks current host grant at read time.

- [ ] Tests for TTL cleanup after adoption and revoked private material.
- [ ] No generic global pin table unless a real unadopted durable consumer requires it.

### Task 4: Compatibility facade for existing ChatGPT Share Intake

**Files:**
- Modify: `adapters/share_intake/service.py`
- Modify: `adapters/share_intake/extractor.py`
- Add provider: `adapters/link_intake/providers/chatgpt.py`
- Preserve existing share-intake tool names during transition.

- [ ] Existing ChatGPT fixture suite passes through compatibility facade.
- [ ] Existing confirmation/apply semantics unchanged.
- [ ] No duplicate snapshot analysis cost.

### Task 5: Implement 12 provider leaves

**Files:**
- Create providers:
  - `bilibili.py`
  - `douyin.py`
  - `youtube.py`
  - `x.py`
  - `reddit.py`
  - `xiaohongshu.py`
  - `instagram.py`
  - `tiktok.py`
  - `wechat.py`
  - `chatgpt.py`
  - `claude.py`
  - `gemini.py`
- One fixture/test module per provider.

**Interfaces:** every provider only resolve/fetch/normalize; no Core business writes.

- [ ] Each provider has offline canonical URL fixture, deleted/private/rate-limit fixture, and representation coverage test.
- [ ] Generic media transports may share a permissively licensed dependency, but no AGPL code is copied into a permissive public core.
- [ ] Provider branches may run in parallel after contracts/service freeze.

### Task 6: Cross-boundary acceptance

Create `adapters/link_intake/tests/test_end_to_end.py`:
- resolve → staged fetch → Core adopt → derive → publish fake;
- large media;
- ASR running/cancel;
- delivery failure;
- TTL after adoption.

Run affected adapter/core suites before cutover.

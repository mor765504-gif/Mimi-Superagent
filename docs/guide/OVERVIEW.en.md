# Mimi · Product and technical overview

Bring Mimi your questions, materials and tasks. Keep progress visible and outcomes grounded.

> 2026-11-04 · Private integration. This guide describes product direction and scoped evidence, not a claim that every feature is live.

![Mimi](assets/mimi.png)

## The work Mimi is designed to support

### Search & research

Search for sources, read originals and keep evidence.

**Current scope:** One desktop-backend case verified; web path pending.

### Materials & memory

Continue with files, references and preferences, with source and revision visibility.

**Current scope:** Components exist; complete user journeys pending.

### Tasks & workshop

Break goals into tasks and inspect execution, waits, verification and delivery.

**Current scope:** Native orchestration deployed; web intake unverified.

### Finance & meetings

Trace figures to materials and create tasks after reviewing meeting notes.

**Current scope:** Finance export is JSON; live incremental transcription unproven.

### Daily work & connections

Briefs, routines, mail and calendar with explicit next actions.

**Current scope:** External actions require receipts; approval is not completion.

### Specialist seats

Enter maintenance, research and departmental work through clear role entries.

**Current scope:** Connect default/maint first; other seats follow in scoped packages.

## From input to outcome

![Architecture](assets/architecture.svg)

This is the intended integration: the browser and future Mac shell share one web UI. A trusted host owns identity and session routing. Core stores authoritative business state; Hermes uses configured models and tools. Outcomes return with receipts. The web search and orchestration paths still require live verification.

## Reading interface states

Queued means accepted by the system; running requires activity evidence. Needs you identifies missing information or approval. Completed requires an accepted outcome and the relevant receipt. Failed, partial and unknown remain distinct. Mascot expressions complement these labels.

## Deployment and data

The repository remains private. Initial web access uses an authenticated private connection. The Mac shell will reuse the backend without a second business database. Selected tools may send material to configured models or services. Zero-access inference remains a design goal; ordinary encryption or private deployment does not establish it.

## What comes next

![Delivery sequence](assets/roadmap.svg)

Read back the baseline and inventory the interface, freeze interaction and API contracts, then verify real default/maint journeys. Expand feature packages with testing, localization and visual refinement in parallel. Start Mac adaptation once web contracts stabilize; finish with three-runner regression and installation, upgrade and rollback checks on the actual release package.

See the [integration plan](INTEGRATION-PLAN.md) and [frontend design](FRONTEND-DESIGN.md).

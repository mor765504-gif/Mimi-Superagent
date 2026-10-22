# Mimi / AssistHub

Mimi is a personal agent built around Hermes, source adapters, a durable Lean Core,
and explicit permissions and receipts. This repository is a sanitized source snapshot.
It contains portable product code, tests, scripts, and documentation; it carries no
private source Git history, personal persona, credentials, or production state.

Start with [Lean Core](docs/architecture/LEAN_CORE.md), component READMEs, and
[local configuration and sync](docs/release/ORG_SYNC.md). Use the component's
`*.example.*`, `*.sample.*`, and environment variable templates, then keep your real
configuration locally outside tracked files. The installed persona inputs are neutral
examples; configure your own private persona before use. Generic persona engine code
and synthetic test fixtures remain available.

[Sync progress](docs/program/SYNC_PROGRESS.md) records source main and supplied PR
metadata. An open PR is unmerged work; neither merged code nor this snapshot proves
runtime deployment or overall release acceptance. No runtime changes happen during sync.

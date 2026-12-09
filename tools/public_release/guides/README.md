# Mimi-Superagent

**English** · [简体中文](README.zh-CN.md)

> Current candidate, not a finished release: see [scoped checks and known limitations](docs/PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制). Final combined source and the sanitized Mac package are not frozen or accepted. No download or release hash is available yet.

<p align="center"><img src="frontend/web/assets/mimi/pixel-idle.png" alt="Mimi" width="96" height="96" /></p>

Mimi is a self-owned personal agent harness. It starts its pinned Hermes kernel and Core itself, serves the shared workspace, and manages local configuration and state. You do not run a separate Hermes service. Bring questions and materials, follow task progress and approvals, and inspect results and receipts in the workspace.

For the Mac arm64 candidate, start with [installation, first configuration and login](docs/OPERATIONS.md#macos-mimi-preparation), then use the same guide for updates, backup, recovery and troubleshooting. The package must first be prepared from the reviewed export; this repository is not a finished installer. [Product guide](docs/guide/OVERVIEW.en.md) · [Publication history and boundaries](docs/PUBLICATION.md).

The private repository and its imported history must not be made public. A public source release requires a separately reviewed, sanitized export with independent history. `sources.lock.json`, if present, records import provenance, not the final paired release version. Third-party notices remain applicable.

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/mimi-icon-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/mimi-icon-light.png" />
  <img alt="Mimi · 秘秘" src="docs/assets/mimi-icon-light.png" width="96" height="96" />
</picture>

# Mimi · 秘秘 (`Mimi-Superagent`)

**Self-owned, local-first personal Superagent harness — paired release repository**

**English** · [简体中文](README.zh-CN.md) · [Releases / 下载页](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) · [MGRS Architecture & Spec](https://github.com/mor765504-gif/MGRS)

</div>

---

## Current Release Status · 当前版本状态

| Channel / 渠道 | Version / 版本 | Status / 状态 | Entry / 入口 |
| :--- | :--- | :--- | :--- |
| **macOS (Apple Silicon `arm64`)** | **`v18.0.0-alpha.1`** (`Mimi · 秘秘 Alpha 01 \| Developer Preview`) | **Pre-release** · Developer ID Signed, Apple Notarized & Stapled (`GO_WITH_SANDBOX_CAVEAT`) | [Download on GitHub Releases](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) |
| **iOS (Internal TestFlight)** | `v18.0.0-alpha.1` (`95174ed79444` / `v18/ios-xcode-cloud-alpha01`) | **`WAIT_USER_XCODE_CLOUD_LINK`** · Xcode 16.4 simulator tests 41/41 PASS; awaiting one-time Xcode Cloud GitHub OAuth link (no Public Beta) | [Status & Boundary](docs/releases/v18.0.0-alpha.1-evidence.md#ios-internal-testflight-status) |
| **Full V18 GA** | VNext18 GA | **`NO-GO`** · 17 deferred Post-Alpha items, external waits & full 72h soak preserved | [Public Engineering Evidence](docs/releases/v18.0.0-alpha.1-evidence.md) |

> **Pre-release notice:** `v18.0.0-alpha.1` is an installable **Developer Preview** for macOS Apple Silicon, not a Full V18 GA release. The paired release candidate is frozen at `assisthub` `95174ed79444` ↔ `Mimi-Superagent` `dd3bd7cac2d1` (`release/vnext18-plan-rc`), with MGRS 0.2 specification `8398bd96dec8`. Historical pre-freeze candidates are archived separately and never presented as latest — see [Historical Candidate Archive](docs/releases/HISTORICAL-ARCHIVE.md).

---

## What is Mimi?

Mimi (**秘秘**) is a self-owned personal agent harness that manages its pinned Hermes kernel (`c07501ec`) and Core locally—no separately operated Hermes service required:

- **Hierarchical Orchestration (`T0`)**: Single-controller task delegation, in-flight revision handling, crash recovery, and epoch fencing.
- **Isolated Computer Use**: Guest-VM browser automation streamed over WebRTC (`wpe_capture_aiortc_webrtc`) with live human takeover, zero-leak privacy slate, and deterministic handback (`409 BROWSER_STALE`).
- **MGRS 0.2 Continuous Learning**: Native Hermes `background_review`, `skill_manage`, and `curator` closed loop for automatic skill creation, cross-session reuse, correction updates, and cross-executor sedimentation.
- **Privacy Gateway & Local Vault**: Outbound PII redaction (`ST-C1`), explicit approval gates, encrypted secret isolation, immediate revocation stop, and local SQLite/workspace persistence.

---

## Quick Start (macOS Apple Silicon)

1. Download **`Mimi-v18.0.0-alpha.1-macos-arm64.zip`** and **`SHA256SUMS.txt`** from the [v18.0.0-alpha.1 Release Page](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1).
2. *(Recommended)* Verify integrity before unzipping:
   ```sh
   shasum -a 256 -c SHA256SUMS.txt
   ```
3. Unzip and drag `Mimi.app` into `/Applications` or `~/Applications`, then double-click to launch (Developer ID signed, Apple notarized & offline-stapled; Gatekeeper accepts directly).
4. Complete first-launch model setup (supports BYOK API keys or existing authorized local provider sessions).

For source preparation, backup/restore, and optional CLI tooling, see [Operations Guide](docs/OPERATIONS.md#macos-mimi-preparation) and [Product Overview](docs/guide/OVERVIEW.en.md).

---

## Governance, Engineering Evidence & Boundaries

- **MGRS Specification & Governance**: [mor765504-gif/MGRS](https://github.com/mor765504-gif/MGRS) · [MGRS 0.2 Continuous Learning (`spec/mgrs-0.2-continuous-learning`)](https://github.com/mor765504-gif/MGRS/tree/spec/mgrs-0.2-continuous-learning)
- **Public Engineering Verification (Separated from User Download Entry)**: [v18.0.0-alpha.1 Engineering Evidence](docs/releases/v18.0.0-alpha.1-evidence.md)
- **Historical Candidate Archive**: [HISTORICAL-ARCHIVE.md](docs/releases/HISTORICAL-ARCHIVE.md)
- **Publication Policy & Known Limitations**: [docs/PUBLICATION.md](docs/PUBLICATION.md) · [Privacy Withdrawal](docs/PRIVACY-WITHDRAWAL.md)

Development and fixes land first in `mor765504-gif/assisthub` and promote by pinned SHA into `Mimi-Superagent` (`sources.lock.json`). Existing third-party notices and licenses in [`NOTICE.md`](NOTICE.md) and [`LICENSE`](LICENSE) apply.

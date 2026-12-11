# Publication and Version Status / 发布与版本状态

[English README](../README.md) · [中文 README](../README.zh-CN.md) · [Desktop Developer Preview (`v0.1.18-1812`)](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v0.1.18-1812) · [Engineering Evidence](releases/v18.0.0-alpha.1-evidence.md) · [Historical Archive](releases/HISTORICAL-ARCHIVE.md)

## Current Release Status / 当前版本状态

- **Current Desktop Developer Preview**: [`v0.1.18-1812`](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v0.1.18-1812). Installers for macOS (Apple silicon) and Windows (x64) are available for developer testing. Automated packaging checks have passed, but real tasks after a clean installation have not yet been verified. This is not recommended as a primary daily workspace. Feedback is welcome in [GitHub Issues](https://github.com/mor765504-gif/Mimi-Superagent/issues). iOS is not open for public testing at this time. The original Alpha 01 evidence below applies only to its original build.
  - macOS（Apple 芯片）和 Windows（x64）安装包可供开发者试用。已通过自动打包检查，尚未在全新安装后验证真实任务，不建议作为日常主力。欢迎在 [GitHub Issues](https://github.com/mor765504-gif/Mimi-Superagent/issues) 提交反馈。iOS 暂不开放公开测试。
- **Published Developer Preview (Pre-release)**: [`v18.0.0-alpha.1`](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) — **Mimi · 秘秘 Alpha 01 | Developer Preview** (`prerelease: true`).
- **Frozen Dual-Repo RC**:
  - `mor765504-gif/Mimi-Superagent` (`v18/plan-int`): `95174ed794445cc74b35e083226288313f6d71a4`
  - `mor765504-gif/Mimi-Superagent` (`release/vnext18-plan-rc`): `dd3bd7cac2d17585d154b78084712c6051122b10`
  - `mor765504-gif/MGRS` (`spec/mgrs-0.2-continuous-learning`): `8398bd96dec81249b0d0a54c40d2ff986d087698`
- **macOS Apple Silicon (`arm64`)**: Developer ID signed (`T927Q3RUJ8`), Apple notarized (`ff49041f-8d76-406a-ad3c-ac5769550e2d`), offline-stapled, Gatekeeper-accepted (`Notarized Developer ID`), and independently audited by Terra XHigh Round 3 (`GO_WITH_SANDBOX_CAVEAT`, `veto_exercised: false`, `blocking_defects_found: []`).
- **iOS Internal TestFlight**: `WAIT_USER_XCODE_CLOUD_LINK`. Local Xcode 16.4 simulator tests (41/41 PASS) and release preflight passed; awaiting one-time Xcode Cloud GitHub OAuth onboarding inside Xcode to build with Apple's hosted Xcode 26+ SDK for internal testing only (no Public Beta). Historical App Store Connect build `1.8.0 (61)` is pre-RC-2 and is explicitly NOT claimed as Alpha 01.
- **Full V18 GA**: `NO-GO`. This Pre-release does not claim GA completion or production deployment.

## Known Limitations / 已知限制

1. **Developer Preview Scope**: 17 non-blocking Audit295 items are intentionally deferred past Alpha 01 and remain openly tracked in the full 295-item denominator.
2. **Computer Use Transport**: Uses `wpe_capture_aiortc_webrtc` (WPE WebKit capture encoded via `aiortc` WebRTC, 180 ms Normal / 55 ms Performance), not native GStreamer Selkies.
3. **Platform Coverage**: Only macOS Apple Silicon (`arm64`) is packaged for direct download in `v18.0.0-alpha.1`. Linux x64, Android Phone Agent, full 277-MCP live external connections, commercial payment production authorization, public OAuth services, and completed 72-hour soak are outside Alpha 01 scope.
4. **Independent Audit Sandbox Caveat**: Terra XHigh Round 3 ran in strict macOS read-only Seatbelt sandbox mode; host-level `codesign`/`spctl`/`stapler`/`ps` syscalls were sandbox-blocked and corroborated by SHA-bound real host logs (`HOST_LOG_CORROBORATED_SANDBOX_BLOCKED`).

## Historical Candidates & Evidence Separation / 历史候选与证据分离

Pre-freeze draft candidates (2026-11-28 to 2026-12-01) have been separated from the public download entry and archived in-place without deleting original evidence. Historical candidates must never be presented as the latest release. See [HISTORICAL-ARCHIVE.md](releases/HISTORICAL-ARCHIVE.md) and [v18.0.0-alpha.1-evidence.md](releases/v18.0.0-alpha.1-evidence.md).

## Notices & Provenance / 声明与来源

`sources.lock.json` records paired source provenance. Third-party notices and licenses in [`NOTICE.md`](../NOTICE.md) and [`LICENSE`](../LICENSE) remain applicable. See also [Privacy Withdrawal](PRIVACY-WITHDRAWAL.md) and [Source Promotion](SOURCE-PROMOTION.md).

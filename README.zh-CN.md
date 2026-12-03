<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/mimi-icon-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/mimi-icon-light.png" />
  <img alt="Mimi · 秘秘" src="docs/assets/mimi-icon-light.png" width="96" height="96" />
</picture>

# Mimi · 秘秘（`Mimi-Superagent`）

**本地优先、自有可控的个人 Superagent 发行仓**

[English](README.md) · **简体中文** · [Releases 下载页](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) · [MGRS 架构与规范](https://github.com/mor765504-gif/MGRS)

</div>

---

## 当前版本状态

| 分发渠道 | 版本 | 当前状态 | 入口 |
| :--- | :--- | :--- | :--- |
| **macOS（Apple Silicon `arm64`）** | **`v18.0.0-alpha.1`**（`Mimi · 秘秘 Alpha 01 \| Developer Preview`） | **Pre-release** · 已完成 Developer ID 签名、Apple 公证与离线 Staple（独立终审：`GO_WITH_SANDBOX_CAVEAT`） | [前往 GitHub Releases 下载](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) |
| **iOS（内部 TestFlight）** | `v18.0.0-alpha.1`（`95174ed79444` / `v18/ios-xcode-cloud-alpha01`） | **`WAIT_USER_XCODE_CLOUD_LINK`** · Xcode 16.4 模拟器测试 41/41 通过；待在 Xcode 完成一次性免费 Xcode Cloud 绑定后上传至内部测试组（不开放公开 Beta） | [查看状态与边界](docs/releases/v18.0.0-alpha.1-evidence.md#ios-internal-testflight-status) |
| **Full V18 GA** | VNext18 正式版 | **`NO-GO`** · 17 项 Post-Alpha 缺陷、外部等待项与 72h 耐久均完整保留 | [查看公开工程验收记录](docs/releases/v18.0.0-alpha.1-evidence.md) |

> **Pre-release 声明**：`v18.0.0-alpha.1` 是面向 macOS Apple Silicon 的可安装 **Developer Preview**，并非 Full V18 GA 正式版。唯一冻结双仓 RC 为 `assisthub` `95174ed79444` ↔ `Mimi-Superagent` `dd3bd7cac2d1`（`release/vnext18-plan-rc`），MGRS 0.2 规范为 `8398bd96dec8`。冻结前的历史候选已单独归档，绝不冒充最新版本——详见 [历史候选归档索引](docs/releases/HISTORICAL-ARCHIVE.md)。

---

## 产品简介

**秘秘（Mimi）** 是一款本地优先、自有可控的个人 Superagent（Personal Agent Harness），内置固定版本的 Hermes 内核（`c07501ec`）与 Core，无需另行搭建后台服务：

- **分层总控编排（`T0`）**：单总控权威隔离（Epoch Fencing）、在途任务修订消费、硬重启状态恢复。
- **隔离虚拟机 Computer Use**：基于隔离 Guest VM 的 WebRTC 连续画面流（`wpe_capture_aiortc_webrtc`）、DataChannel 真实键鼠输入、零泄露隐私幕布人工接管与控制权确定性回交（`409 BROWSER_STALE`）。
- **MGRS 0.2 持续学习闭环**：复用 Hermes 原生 `background_review` / `skill_manage` / `curator`，自动沉淀 Skill、跨会话主动复用、纠错更新及跨执行器经验沉淀。
- **隐私网关与本地 Vault**：出网自动脱敏（`ST-C1`）、显式审批拦截、凭据隔离与撤权立即停止、本地资料库与持久化。

---

## 快速安装（macOS Apple Silicon）

1. 前往 [v18.0.0-alpha.1 下载页](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) 下载 **`Mimi-v18.0.0-alpha.1-macos-arm64.zip`** 与 **`SHA256SUMS.txt`**。
2. *（推荐）* 校验安装包完整性：
   ```sh
   shasum -a 256 -c SHA256SUMS.txt
   ```
3. 解压后将 `Mimi.app` 拖入 `/Applications` 或 `~/Applications`，双击即可启动（已完成 Apple 公证与离线 Staple，Gatekeeper 直接放行）。
4. 按首次引导完成模型接入（支持自带 API Key / BYOK 或本机已授权模型登录态）。

如需从源码准备、备份恢复或配置可选工具，请参阅 [中文运维指南](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版) 与 [功能总览](docs/guide/OVERVIEW.zh-CN.md)。

---

## 规范、工程验收与发布边界

- **MGRS 治理与架构规范**：[mor765504-gif/MGRS](https://github.com/mor765504-gif/MGRS) · [MGRS 0.2 持续学习规范（`spec/mgrs-0.2-continuous-learning`）](https://github.com/mor765504-gif/MGRS/tree/spec/mgrs-0.2-continuous-learning)
- **公开工程验收记录（与用户下载入口分离）**：[v18.0.0-alpha.1 公开工程验收报告](docs/releases/v18.0.0-alpha.1-evidence.md)
- **历史候选归档索引**：[HISTORICAL-ARCHIVE.md](docs/releases/HISTORICAL-ARCHIVE.md)
- **发布边界与已知限制**：[docs/PUBLICATION.md](docs/PUBLICATION.md) · [隐私撤回说明](docs/PRIVACY-WITHDRAWAL.md)

研发与修复均先进入 `mor765504-gif/assisthub`，再按固定 SHA 晋级同步至本仓（见 `sources.lock.json`）。第三方组件声明与许可见 [`NOTICE.md`](NOTICE.md) 与 [`LICENSE`](LICENSE)。

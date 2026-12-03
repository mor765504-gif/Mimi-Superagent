<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/guide/assets/mimi-logo-dark.png" />
    <img src="docs/guide/assets/mimi-logo-light.png" alt="秘秘" width="160" />
  </picture>
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>你的工作，你的智能體，由你掌控。</strong></p>

<p align="center">
  面向研究、工作與日常生活的個人超級智能體。
</p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Alpha_01-Developer_Preview-8B5CF6?style=flat-square" alt="Alpha 01 · 開發者預覽" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT 許可證" /></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>繁體中文</strong> · <a href="README.en.md">English</a> ·
  <a href="docs/guide/OVERVIEW.zh-CN.md">產品文檔</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

秘秘是一個個人智能體 Harness，旨在將你的意圖轉化為有組織的行動。它將對話、研究、知識、工具和多個協作智能體匯聚到同一個工作區。

向秘秘提出一個目標，查看工作的進展，在需要時調整方向，並審閱最終結果及其依據。重要決定始終由你掌控。

## 從提出問題到完成工作

| 能力 | 產品設計 |
| --- | --- |
| **研究** | 探索問題、檢索與閱讀來源、分析文檔，並追溯研究發現的證據。 |
| **多智能體工坊（Agent Workshop）** | 將複雜任務委託給多個協作智能體，協調分工、查看進展，並在需要時介入。 |
| **Computer Use** | 在工具與 API 無法滿足任務需要時，將智能體的工作延伸到瀏覽器和遠程計算環境。 |
| **Library 與記憶** | 匯集文檔、對話與相關工作上下文，使工作能夠跨會話延續。 |
| **生成式界面（GenUI）** | 在對話和工作區內直接呈現交互式結果、資源預覽和審批控件。 |
| **Skills 與連接器** | 通過可複用技能、MCP 工具及已配置的外部服務擴展秘秘。 |
| **原生客戶端** | 將工作區帶到 macOS 與 iOS，保持工作的連續性和用戶的控制權。 |

以上是 Alpha 01 的產品能力範圍。具體可用性取決於構建版本、設備、服務配置及授權條件。

## 為持續進行的工作而設計

複雜工作很少在一次回答後結束。秘秘圍繞持久化任務狀態、協作執行，以及隨時審閱和調整正在進行的工作而設計。

其架構由統一工作區、管理任務與授權狀態的 Core、智能體運行時，以及工具與遠程執行接口組成。秘秘自行管理固定版本的運行時，無須另行運行 Hermes 服務。

## 治理是運行時的一部分

[MGRS（Mimi Governed Runtime Standard）](https://github.com/mor765504-gif/MGRS) 是與秘秘同步發展的智能體治理框架，關注一個基本問題：智能體應當如何代表人開展工作？

其核心設計原則包括：

- **明確授權：** 重要操作受明確的權限與審批邊界約束。
- **用戶介入：** 用戶能夠修改指令，並調整正在進行的工作。
- **可查驗的執行：** 通過任務狀態、結果與執行回執審閱工作過程及成果。
- **有依據的完成：** 任務完成應當有證據支持，部分完成與失敗狀態應當被明確呈現。

MGRS 作為獨立規範發布，秘秘是這些治理原則逐步落實到產品中的實踐。

## Alpha 01

首批客戶端面向 macOS 與 iOS。Alpha 01 為正在進行集成和驗收的開發者預覽版本，最終安裝包及 TestFlight 分發尚未確認。

- [產品指南](docs/guide/OVERVIEW.zh-CN.md)
- [macOS 安裝與配置](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版)
- [版本狀態與已知限制](docs/PUBLICATION.md)
- [隱私與數據控制](docs/PRIVACY-WITHDRAWAL.md)

## 許可證與致謝

秘秘以 Hermes 為運行時基礎。項目自有原創內容採用 [MIT 許可證](LICENSE)，第三方組件保留各自的許可證及[聲明](NOTICE.md)。

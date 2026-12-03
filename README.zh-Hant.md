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
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Target-macOS_%7C_iOS-64748B?style=flat-square" alt="Target macOS and iOS" /></a>
</p>

<p align="center">
  <a href="https://github.com/mor765504-gif/MGRS"><img src="https://img.shields.io/badge/Governance-MGRS-2563EB?style=flat-square" alt="MGRS" /></a>
  <a href="docs/guide/OVERVIEW.zh-CN.md"><img src="https://img.shields.io/badge/Docs-Available-16A34A?style=flat-square" alt="Documentation" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT 授權條款" /></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>繁體中文</strong> · <a href="README.en.md">English</a> ·
  <a href="docs/guide/OVERVIEW.zh-CN.md">產品文件（簡體中文）</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

秘秘是一個個人智能體 Harness，旨在將你的意圖轉化為有組織的行動。它將對話、研究、知識、工具和多個協作智能體匯聚到同一個工作區。

向秘秘提出一個目標，查看工作的進展，在需要時調整方向，並審閱最終結果及其依據。重要決定始終由你掌控。

## 為甚麼做秘秘

秘秘最早來自一個具體的需要：日程太多，電郵、資料和正在做的項目又分散在不同軟件裏。助手如果只能回答問題，最後仍要由人自己在各種工具之間協調工作。

例如請秘秘整理下星期的日程，它可以查找邀請原文、整理衝突、提出調整方案。如果星期五的會議改為網上進行，只需要在主對話中補充一句。負責閱讀電郵和安排時間的智能體都應該根據新安排繼續工作。至於是否發送改期電郵、修改日曆，以及哪些私人資料可以讀取，仍由你決定。

[秘秘的產品哲學（簡體中文）](https://github.com/mor765504-gif/MGRS/blob/main/docs/MIMI-OVERVIEW.md)

## 從提出問題到完成工作

| 能力 | 產品設計 |
| --- | --- |
| **研究** | 探索問題、檢索與閱讀來源、分析文件，並追溯研究發現的證據。 |
| **多智能體工坊（Agent Workshop）** | 將複雜任務委託給多個協作智能體，協調分工、查看進展，並在需要時介入。 |
| **Computer Use** | 在工具與 API 無法滿足任務需要時，將智能體的工作延伸至瀏覽器和遠端運算環境。 |
| **Library 與記憶** | 匯集文件、對話與相關工作脈絡，使工作能夠跨對話延續。 |
| **生成式介面（GenUI）** | 在對話和工作區內直接呈現互動式結果、資源預覽和審批控制項。 |
| **Skills 與連接器** | 透過可重複使用的技能、MCP 工具及已配置的外部服務擴展秘秘。 |
| **原生客戶端** | 將工作區帶到 macOS 與 iOS，保持工作的連續性和用戶的控制權。 |
| **Persona** | 適應互動方式與表達偏好，與權威事實及任務狀態分開管理。 |
| **日程、目標與 Routines** | 整理日曆、待辦、等待事項及週期性任務，跟進長期目標。 |
| **專業工作區** | 面向會議記錄、財務資料及組織協作的專門工作流程。 |

以上是 Alpha 01 的產品能力範圍。實際可用性取決於建置版本、裝置、服務配置及授權條件。

## 不同的任務，同一個工作區

**研究。** 研究者提出問題、確定標準，秘秘協助檢索、閱讀原始來源、整理資料和核查證據。重點是找到甚麼證據、怎樣支持結論，而不只是返回更多連結。[檢索策略](https://github.com/mor765504-gif/MGRS/blob/main/docs/006-search-strategy.md)

**Agent Workshop。** 多個智能體圍繞同一個目標分工；工坊展示任務、依賴、執行者、產物和驗收狀態。修改目標時，新指令應傳達至受影響的執行者，而無須重做已有效完成的工作。

**日常生活。** 秘秘希望連接用戶已經使用的電郵、日曆、知識庫和專業軟件，購物、出行和配送是進一步擴展的方向。實際服務可用性取決於地區、介面及授權；涉及付款等重要步驟，用戶可以保留最後的操作權。

## 為持續進行的工作而設計

複雜工作很少在一次回答後結束。秘秘圍繞持久化任務狀態、協作執行，以及隨時審閱和調整正在進行的工作而設計。

其架構由統一工作區、管理任務與授權狀態的 Core、智能體執行環境，以及工具與遠端執行介面組成。秘秘自行管理固定版本的執行環境，無須另行運行 Hermes 服務。

| 架構層 | 職責 |
| --- | --- |
| Workspace | 主對話、工坊、Library 與執行介面 |
| Persona | 個人化互動與表達 |
| Core | 身份、記憶、任務、授權與持久化狀態 |
| Agent runtime | 模型調用、工具使用與協作執行 |
| Tools & Remote | Skills、MCP、瀏覽器與遠端環境 |
| GenUI | 結構化結果、資源預覽與互動 |

Persona 負責如何與人交流，Core 負責可追溯的事實與狀態。長期記憶與短期任務脈絡應當區分。切換對話、智能體或模型時，工作應盡可能從權威狀態繼續。

[架構與主對話](https://github.com/mor765504-gif/MGRS/blob/main/docs/002-architecture.md) · [脈絡與記憶](https://github.com/mor765504-gif/MGRS/blob/main/docs/003-context-and-memory.md)

## 治理是執行環境的一部分

[MGRS（Mimi Governed Runtime Standard）](https://github.com/mor765504-gif/MGRS) 是與秘秘同步發展的智能體治理框架，關注一個基本問題：智能體應當如何代表人開展工作？

其核心設計原則包括：

- **明確授權：** 重要操作受明確的權限與審批邊界約束。
- **用戶介入：** 用戶能夠修改指令，並調整正在進行的工作。
- **可查驗的執行：** 透過任務狀態、結果與執行回執審閱工作過程及成果。
- **有依據的完成：** 任務完成應當有證據支持，部分完成與失敗狀態應當被明確呈現。

MGRS 作為獨立規範發佈，秘秘是這些治理原則逐步落實到產品中的實踐。

[MGRS 六部分規範](https://github.com/mor765504-gif/MGRS/blob/main/MGRS.md) · [治理準則](https://github.com/mor765504-gif/MGRS/blob/main/spec/01-purpose-and-boundaries.md#mgrs-1) · [開放討論](https://github.com/mor765504-gif/MGRS/blob/main/docs/OPEN-QUESTIONS.md)

## 模型、部署與私隱

秘秘容許用戶配置模型服務。macOS 準備指南列出 OpenAI、OpenRouter、Anthropic、DeepSeek 與 Google 等服務商的配置入口。產品設計支援自有裝置部署及用戶管理的工作目錄；配置外部模型和工具時，所選資料可能傳送至相應服務。機密運算與零存取推理是獨立的技術目標，目前並不宣稱已經實現。

[模型與部署配置](docs/OPERATIONS.zh-CN.md) · [私隱與資料控制](docs/PRIVACY-WITHDRAWAL.md)

## Alpha 01

首批客戶端面向 macOS 與 iOS。Alpha 01 為正在進行整合和驗收的開發者預覽版本，最終安裝套件及 TestFlight 分發尚未確認。

- [功能清單](docs/guide/FRONTEND-INVENTORY.md)：源碼層級能力索引及歷史驗證邊界
- [產品哲學（簡體中文）](https://github.com/mor765504-gif/MGRS/blob/main/docs/MIMI-OVERVIEW.md)：產品起點、信任與部署理念
- [產品指南（簡體中文）](docs/guide/OVERVIEW.zh-CN.md)
- [macOS 安裝與配置（簡體中文）](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版)
- [版本狀態與已知限制](docs/PUBLICATION.md)
- [私隱與資料控制](docs/PRIVACY-WITHDRAWAL.md)

## 授權條款與致謝

秘秘以 Hermes 為執行環境基礎。項目自有原創內容採用 [MIT 授權條款](LICENSE)，第三方組件保留各自的授權條款及[聲明](NOTICE.md)。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/guide/assets/mimi-logo-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="docs/guide/assets/mimi-logo-light.png" />
    <img src="docs/guide/assets/mimi-logo-light.png" alt="秘秘" width="160" />
  </picture>
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>你的工作，你的智能體，由你掌控。</strong></p>

<p align="center">
  面向研究、工作與日常生活的個人超級智能體。
</p>

<p align="center">
  <a href="https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1"><img src="https://img.shields.io/badge/Alpha_01-Developer_Preview_(Pre--release)-8B5CF6?style=flat-square" alt="Alpha 01 · Developer Preview (Pre-release)" /></a>
  <a href="https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1"><img src="https://img.shields.io/badge/macOS_arm64-Notarized_Pre--release-16A34A?style=flat-square" alt="macOS arm64 Notarized" /></a>
  <a href="docs/releases/v18.0.0-alpha.1-evidence.md#ios-internal-testflight-status"><img src="https://img.shields.io/badge/iOS_TestFlight-Pending_Xcode_Cloud-D97706?style=flat-square" alt="iOS TestFlight Pending Xcode Cloud" /></a>
</p>

<p align="center">
  <a href="https://github.com/mor765504-gif/MGRS"><img src="https://img.shields.io/badge/Governance-MGRS-2563EB?style=flat-square" alt="MGRS" /></a>
  <a href="docs/guide/OVERVIEW.zh-CN.md"><img src="https://img.shields.io/badge/Docs-Available-16A34A?style=flat-square" alt="Documentation" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT 許可證" /></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>繁體中文</strong> · <a href="README.en.md">English</a> ·
  <a href="https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1"><strong>下載 Alpha 01</strong></a> ·
  <a href="docs/guide/OVERVIEW.zh-CN.md">產品文檔</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

秘秘是一個個人智能體 Harness，旨在將你的意圖轉化為有組織的行動。它將對話、研究、知識、工具和多個協作智能體匯聚到同一個工作區。

向秘秘提出一個目標，查看工作的進展，在需要時調整方向，並審閱最終結果及其依據。重要決定始終由你掌控。

## 下載安裝 · macOS Developer Preview（Pre-release）

- **macOS（Apple Silicon `arm64`）**：前往 [Mimi · 秘秘 Alpha 01 | Developer Preview（`v18.0.0-alpha.1`）](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) 下載 **`Mimi-v18.0.0-alpha.1-macos-arm64.zip`** 與 `SHA256SUMS.txt`（已完成 Developer ID 簽名、Apple 公證與離線 Staple），解壓後拖入 `/Applications` 或 `~/Applications` 雙擊啟動。
- **iOS（內部 TestFlight）**：目前為 `WAIT_USER_XCODE_CLOUD_LINK`（Xcode 16.4 本地測試 41/41 通過，待一次性完成 Xcode Cloud 免費通道綁定後推送至內部測試組，不開放公開 Beta；ASC 舊版 `1.8.0 (61)` 並非 Alpha 01）。

## 源碼啟動 · CLI 安裝

目前提供源碼準備方式，適用於獲授權的開發者和測試人員。進入已審查的配套源碼導出目錄後，在終端執行以下命令。需要 Python 3.11–3.13、venv、pip 和網絡；使用尚未安裝的私有目錄。

```sh
export MIMI_SOURCE="$(pwd -P)"
export MIMI_HOME="$HOME/Mimi-Web"
export MIMI_STATE_ROOT="$MIMI_HOME/state"

"$MIMI_SOURCE/mac/setup_runtime.sh" "$MIMI_SOURCE" "" python3
export PYTHONPATH="$MIMI_SOURCE/backend:$MIMI_SOURCE/backend/core"
```

啟動本地工作區：

```sh
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness start \
  --state-root "$MIMI_STATE_ROOT" \
  --frontend-root "$MIMI_SOURCE/frontend" \
  --config "$MIMI_HOME/config.json" --port 18260
```

打開終端顯示的本地設置地址，按[命令行 Web 指南（簡體中文）](docs/OPERATIONS.zh-CN.md#命令行-web-入口)完成模型配置和登入，保存後按 Ctrl+C 停止，再執行上述啟動命令。

完成模型配置後，也可以直接在終端與秘秘對話（沿用上述環境變量，使用獨立 CLI 會話目錄）：

```sh
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.chat_cli \
  --config "$MIMI_HOME/config.json" \
  --state-root "$MIMI_HOME/cli-state"
```

上述為源碼與 CLI 入口；已公證的 macOS Apple Silicon 桌面安裝包請直接前往 [`v18.0.0-alpha.1` Releases 下載頁](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) 獲取。已有安裝請勿重複執行初始化。終端對話入口不代表完整工作區能力均已接入 CLI。[CLI 文檔](backend/deploy/mimi_cli/README.md) · [已知限制](docs/PUBLICATION.md)

## 為什麼做秘秘

秘秘最早來自一個具體的需要：日程太多，郵件、資料和正在做的項目又分散在不同軟件裏。助手如果只能回答問題，最後仍要由人自己在各種工具之間協調工作。

例如請秘秘整理下周的日程，它可以查找邀請原文、整理衝突、提出調整方案。如果周五的會議改為線上進行，只需要在主對話中補充一句。負責閱讀郵件和安排時間的智能體都應該根據新安排繼續工作。至於是否發送改期郵件、修改日曆，以及哪些私人資料可以讀取，仍由你決定。

[秘秘的產品哲學（簡體中文）](https://github.com/mor765504-gif/MGRS/blob/main/docs/MIMI-OVERVIEW.md)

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
| **Persona** | 適應交互方式與表達偏好，與權威事實及任務狀態分開管理。 |
| **日程、目標與 Routines** | 整理日曆、待辦、等待事項及週期性任務，跟進長期目標。 |
| **專業工作區** | 面向會議記錄、財務資料及組織協作的專門工作流程。 |

以上是 Alpha 01 的產品能力範圍。具體可用性取決於構建版本、設備、服務配置及授權條件。

## 不同的任務，同一個工作區

**研究。** 研究者提出問題、確定標準，秘秘協助檢索、閱讀原始來源、整理資料和核查證據。重點是找到什麼證據、怎樣支持結論，而不只是返回更多連結。[檢索策略](https://github.com/mor765504-gif/MGRS/blob/main/docs/006-search-strategy.md)

**Agent Workshop。** 多個智能體圍繞同一個目標分工；工坊展示任務、依賴、執行者、產物和驗收狀態。修改目標時，新指令應傳達至受影響的執行者，而無須重做已有效完成的工作。

**日常生活。** 秘秘希望連接用戶已經使用的郵件、日曆、知識庫和專業軟件，購物、出行和配送是進一步擴展的方向。實際服務可用性取決於地區、界面及授權；涉及付款等重要步驟，用戶可以保留最後的操作權。

## 為持續進行的工作而設計

複雜工作很少在一次回答後結束。秘秘圍繞持久化任務狀態、協作執行，以及隨時審閱和調整正在進行的工作而設計。

其架構由統一工作區、管理任務與授權狀態的 Core、智能體運行時，以及工具與遠程執行接口組成。秘秘自行管理固定版本的運行時，無須另行運行 Hermes 服務。

| 架構層 | 職責 |
| --- | --- |
| Workspace | 主對話、工坊、Library 與執行界面 |
| Persona | 個人化交互與表達 |
| Core | 身份、記憶、任務、授權與持久化狀態 |
| Agent runtime | 模型調用、工具使用與協作執行 |
| Tools & Remote | Skills、MCP、瀏覽器與遠程環境 |
| GenUI | 結構化結果、資源預覽與交互 |

Persona 負責如何與人交流，Core 負責可追溯的事實與狀態。長期記憶與短期任務上下文應當區分。切換對話、智能體或模型時，工作應盡可能從權威狀態繼續。

[架構與主對話](https://github.com/mor765504-gif/MGRS/blob/main/docs/002-architecture.md) · [上下文與記憶](https://github.com/mor765504-gif/MGRS/blob/main/docs/003-context-and-memory.md)

## 治理是運行時的一部分

[MGRS（Mimi Governed Runtime Standard）](https://github.com/mor765504-gif/MGRS) 是與秘秘同步發展的智能體治理框架，關注一個基本問題：智能體應當如何代表人開展工作？

其核心設計原則包括：

- **明確授權：** 重要操作受明確的權限與審批邊界約束。
- **用戶介入：** 用戶能夠修改指令，並調整正在進行的工作。
- **可查驗的執行：** 通過任務狀態、結果與執行回執審閱工作過程及成果。
- **有依據的完成：** 任務完成應當有證據支持，部分完成與失敗狀態應當被明確呈現。

MGRS 作為獨立規範發布，秘秘是這些治理原則逐步落實到產品中的實踐。

[MGRS 六部分規範](https://github.com/mor765504-gif/MGRS/blob/main/MGRS.md) · [治理準則](https://github.com/mor765504-gif/MGRS/blob/main/spec/01-purpose-and-boundaries.md#mgrs-1) · [開放討論](https://github.com/mor765504-gif/MGRS/blob/main/docs/OPEN-QUESTIONS.md)

## 模型、部署與隱私

秘秘允許用戶配置模型服務。macOS 準備指南列出 OpenAI、OpenRouter、Anthropic、DeepSeek 與 Google 等服務商的配置入口。產品設計支持自有設備部署及用戶管理的工作目錄；配置外部模型和工具時，所選資料可能傳送至相應服務。機密計算與零訪問推理是獨立的技術目標，目前並不宣稱已經實現。

[模型與部署配置](docs/OPERATIONS.zh-CN.md) · [隱私與資料控制](docs/PRIVACY-WITHDRAWAL.md)

## Alpha 01（`v18.0.0-alpha.1` · Developer Preview）

首批客戶端面向 macOS 與 iOS，目前已發布 **Pre-release**：[**Mimi · 秘秘 Alpha 01 | Developer Preview（`v18.0.0-alpha.1`）**](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1)。

| 維度 | 當前狀態 |
| --- | --- |
| **唯一凍結雙倉 RC** | `assisthub` `95174ed79444` ↔ `Mimi-Superagent` `dd3bd7cac2d1`（MGRS `8398bd96dec8`） |
| **macOS ARM64 安裝包** | 已簽名、Apple 公證（`ff49041f-8d76-406a-ad3c-ac5769550e2d`）並離線 Staple；獨立只讀終審 `GO_WITH_SANDBOX_CAVEAT` |
| **iOS 內部 TestFlight** | `WAIT_USER_XCODE_CLOUD_LINK`（Mac 本地 41/41 通過；ASC 舊版 `1.8.0 (61)` 為 pre-RC-2，非本版） |
| **Full V18 GA** | `NO-GO`（完整保留 69 項基礎門禁、295 項 Audit295 分母與 17 項 Post-Alpha 延期項） |

工程驗收記錄已與用戶下載入口分離；2026-11-28 至 2026-12-01 的凍結前歷史候選已完整歸檔且不刪除原始證據：

- [Releases 下載頁（`v18.0.0-alpha.1`）](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1)：唯一驗收安裝包、校驗文件與脫敏公開證據包
- [Alpha 01 公開工程驗收報告](docs/releases/v18.0.0-alpha.1-evidence.md)：七閉環實測數據、同 SHA 證明與三輪獨立終審軌跡
- [歷史候選歸檔索引](docs/releases/HISTORICAL-ARCHIVE.md)：凍結前候選歸檔清單（不作為最新版本）
- [版本狀態與已知限制](docs/PUBLICATION.md) · [產品指南](docs/guide/OVERVIEW.zh-CN.md) · [macOS 運維指南](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版) · [隱私與數據控制](docs/PRIVACY-WITHDRAWAL.md)

## 許可證與致謝

秘秘以 Hermes 為運行時基礎。項目自有原創內容採用 [MIT 許可證](LICENSE)，第三方組件保留各自的許可證及[聲明](NOTICE.md)。

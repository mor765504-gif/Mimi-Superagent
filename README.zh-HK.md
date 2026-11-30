<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/mimi-dark.png" />
    <img src="docs/assets/mimi-light.png" alt="Mimi" width="84" height="84" />
  </picture>
</p>

<h1 align="center">Mimi Superagent · 秘秘</h1>

<p align="center">你的智能代理，你的模型，你的工作空間。</p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img alt="Status: Preview Candidate" src="https://img.shields.io/badge/Status-Preview_Candidate-72246C?style=flat-square"></a>
  <a href="docs/guide/OVERVIEW.en.md"><img alt="Harness: Mimi" src="https://img.shields.io/badge/Harness-Mimi-3855FF?style=flat-square"></a>
  <a href="https://github.com/mor765504-gif/MGRS"><img alt="Governance: MGRS" src="https://img.shields.io/badge/Governance-MGRS-8B5CF6?style=flat-square"></a>
</p>

<p align="center">
  <a href="docs/OPERATIONS.md"><img alt="Models: BYOK" src="https://img.shields.io/badge/Models-BYOK-64748B?style=flat-square"></a>
  <a href="docs/guide/OVERVIEW.en.md"><img alt="Docs: Available" src="https://img.shields.io/badge/Docs-Available-16A34A?style=flat-square"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-64748B?style=flat-square"></a>
</p>

<p align="center"><a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <strong>繁體中文</strong></p>

秘秘是一個為個人而設的 Superagent Harness，以模型互通、持續委託及使用者自主權為設計核心。它將對話、資料、工作、審批和結果整合到同一工作空間。秘秘自行啟動指定版本的 Hermes 核心及 Core，毋須另外執行 Hermes 服務。

項目圍繞統一模型入口、自備 API（BYOK）、受治理的工作執行，以及可擴充的工具和互動介面構建。[MGRS](https://github.com/mor765504-gif/MGRS) 記錄秘秘的治理原則。

[使用指南（簡體中文）](docs/guide/OVERVIEW.zh-CN.md) · [安裝與維護（簡體中文）](docs/OPERATIONS.zh-CN.md) · [版本說明](docs/PUBLICATION.md)

## 開發者預覽

秘秘仍處於積極開發階段，介面及設定格式可能出現不相容的變更。現有原始碼為預覽候選版本，並非已通過驗收的公開版本或最終安裝套件。公開原始碼須經獨立審查，以移除私人資料的方式匯出，並採用獨立提交紀錄。

執行前請閱讀[已知限制及發佈範圍](docs/PUBLICATION.md)與[安全說明](SAFETY.md)。

## 執行

參閱 [macOS arm64 準備、設定及維護指南（簡體中文）](docs/OPERATIONS.zh-CN.md)，設定自己的模型服務及現有工作空間。最終安裝套件與校驗摘要將於驗收及公開發佈後提供；目前尚未有已確認的最終下載連結。

## 社群與支援

擬透過 GitHub Discussions 集中收集使用意見、故障報告、功能建議及擴充作品。分享相容擴充時，可使用 `mimi-plugin` 主題，方便社群搜尋。初期貢獻政策見[貢獻指南](CONTRIBUTING.md)。

## 貢獻

參閱 [CONTRIBUTING.md](CONTRIBUTING.md)。初期預覽階段擬集中透過 Discussions 接收外部意見，暫不接受外部 Pull Request。

## 開發

由[使用指南（簡體中文）](docs/guide/OVERVIEW.zh-CN.md)、[維護文件（簡體中文）](docs/OPERATIONS.zh-CN.md)與[版本說明](docs/PUBLICATION.md)入手。評測及驗收證據的披露準則見[評測說明](BENCHMARK.md)。

## 引用

研究引用時，請註明實際公開的原始碼庫網址、版本或提交紀錄，以及所評測的具體發佈套件。正式公開後將補充穩定的引用資料。

## 授權

項目自有原創軟件採用 [MIT](LICENSE) 授權。第三方元件保留各自的授權條款，詳見[第三方聲明](THIRD_PARTY_NOTICES.md)。MGRS 規範文本另行授權。品牌資源見[品牌指南](BRAND_GUIDELINES.md)。

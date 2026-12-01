# 秘秘（Mimi）— 開源工作區與裝置執行助手

[English](README.md) | [简体中文](README.zh-CN.md) | 繁體中文

秘秘（Mimi）是一個圍繞統一 Core 任務生命週期、嚴格隱私邊界與按需授權裝置執行面建構的開源工作區助手。

> **測試與實驗性說明**：本儲存庫中部分能力屬於實驗性實作且預設關閉；在真實裝置與環境驗收門檻通過前，不作為正式可用能力對外宣稱。

## 能力狀態

| 能力面 | 狀態 | 說明 |
| --- | --- | --- |
| Core 工作區與 Web 介面 | 原始碼可用 | 統一任務生命週期、審批、記憶與工具契約 |
| macOS 宿主（`mac/`） | 原始碼可用 | 需於 macOS 建置環境編譯 |
| iOS 原生應用（`ios/`） | 原始碼就緒 / 建置依賴 Xcode | 需完整 Xcode 與簽章（或未簽章側載建置流程） |
| Android 手機執行代理（`android/`、`adapters/android_phone_agent/`） | **實驗性（預設關閉）** | 需 Android SDK（API 31+，建議 API 34+）並完成實機驗收（`A01-A12`） |

## 建置與測試說明

- **Python 介面卡與發佈稽核（Python 3.11+）**：
  ```bash
  python3 -m pytest adapters/android_phone_agent/tests/ tools/release/tests/
  ```
- **iOS（`ios/`）**：
  需要安裝完整 `Xcode.app` 的 macOS 主機，詳見 `ios/SIDELOAD.md` 與 `ios/project.yml`。
- **Android（`android/`，實驗性）**：
  需要 JDK 17+、Android SDK Platform 35 與 Gradle 8.9+：
  ```bash
  cd android && gradle testDebugUnitTest assembleDebug
  ```

## 安全與權限限制

- **零機密匯出**：嚴禁在公開原始碼樹中包含 API 金鑰、`.env`、`.sqlite3` 資料庫、簽章私鑰或個人私有路徑。
- **Android 手機代理硬邊界**（獨立於模型提示詞於裝置與策略層強制執行）：
  - 必須顯式本地配對、依任務授予應用程式白名單，並支援即時停止與撤銷。
  - 硬拒絕 QQ（`com.tencent.mobileqq`）與微信（`com.tencent.mm`）私訊讀取或操控。
  - 硬拒絕受保護畫面（`FLAG_SECURE`、密碼欄位、生物辨識、鎖定畫面）的擷圖與輸入。
  - 不需要 Root，禁止無限制 Shell、簡訊／驗證碼收集、通知擷取，且預設禁止自動撥號、傳送簡訊與付款。

## 授權條款與第三方聲明

詳見 `LICENSE` 與 `THIRD_PARTY_NOTICES.md`（包含對 Apache-2.0 上游參考專案 [wangzan101/Mika](https://github.com/wangzan101/Mika) 固定提交 `834f331afdd5f4d3e063da2fb49d13a3dac8fac7` 之署名與修改說明）。

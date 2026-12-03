# 秘秘（Mimi）— 开源工作区与设备执行助手

[English](README.md) | 简体中文 | [繁體中文](README.zh-TW.md)

秘秘（Mimi）是一个围绕统一 Core 任务生命周期、严格隐私边界与按需授权设备执行面构建的开源工作区助手。

> **测试与实验性说明**：本仓库中部分能力为实验性实现，默认关闭；在真实设备与环境验收门禁通过前，不作为正式发布能力宣传。

## 能力状态

| 能力面 | 状态 | 说明 |
| --- | --- | --- |
| Core 工作区与 Web 界面 | 源码可用 | 统一任务生命周期、审批、记忆与工具契约 |
| macOS 宿主（`mac/`） | 源码可用 | 需在 macOS 构建环境中编译 |
| iOS 原生应用（`ios/`） | 源码就绪 / 构建依赖 Xcode | 需完整 Xcode 与签名（或无签名侧载构建流程） |
| Android 手机执行代理（`android/`、`adapters/android_phone_agent/`） | **实验性（默认关闭）** | 需 Android SDK（API 31+，建议 API 34+）并完成真机验收（`A01-A12`） |

## 构建与测试说明

- **Python 适配器与发布审计（Python 3.11+）**：
  ```bash
  python3 -m pytest adapters/android_phone_agent/tests/ tools/release/tests/
  ```
- **iOS（`ios/`）**：
  需要安装完整 `Xcode.app` 的 macOS 主机，详见 `ios/SIDELOAD.md` 与 `ios/project.yml`。
- **Android（`android/`，实验性）**：
  需要 JDK 17+、Android SDK Platform 35 与 Gradle 8.9+：
  ```bash
  cd android && gradle testDebugUnitTest assembleDebug
  ```

## 安全与权限边界

- **零密钥导出**：严禁在公开源码树中包含 API 密钥、`.env`、`.sqlite3` 数据库、签名私钥或个人私有路径。
- **Android 手机代理硬边界**（独立于模型提示词在设备与策略层强制执行）：
  - 必须显式本地配对、按任务授予应用白名单，并支持随时立即停止与撤销。
  - 硬拒绝 QQ（`com.tencent.mobileqq`）与微信（`com.tencent.mm`）私聊读取或操控。
  - 硬拒绝受保护界面（`FLAG_SECURE`、密码框、生物识别、锁屏）的截屏与输入。
  - 不要求 Root，禁止无限制 Shell、短信/验证码收割、通知抓取，且默认禁止自动拨号、发短信与支付。

## 许可证与第三方声明

详见 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`（包含对 Apache-2.0 上游参考项目 [wangzan101/Mika](https://github.com/wangzan101/Mika) 固定提交 `834f331afdd5f4d3e063da2fb49d13a3dac8fac7` 的署名与修改说明）。

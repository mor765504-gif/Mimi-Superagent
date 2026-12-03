# Mimi — Open-Source Workspace & Device Agent

English | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md)

Mimi is an open-source workspace assistant built around a unified Core task lifecycle, strict privacy boundaries, and opt-in device execution surfaces.

> **Beta & Experimental Notice**: Some capabilities in this repository are experimental and disabled by default until independent device/environment acceptance gates pass.

## Capability Status

| Surface | Status | Notes |
| --- | --- | --- |
| Core Workspace & Web UI | Available (source) | Local runtime + unified task/approval/memory lifecycle |
| macOS Host (`mac/`) | Available (source) | Requires macOS host build environment |
| iOS Native App (`ios/`) | Source ready / Build requires Xcode | Requires full Xcode + Apple signing or unsigned sideload build |
| Android Phone Agent (`android/`, `adapters/android_phone_agent/`) | **Experimental (default disabled)** | Requires Android SDK (API 31+, API 34+ recommended) and physical-device verification (`A01-A12`) |

## Build Instructions

- **Backend / Adapters (Python 3.11+)**:
  ```bash
  python3 -m pytest adapters/android_phone_agent/tests/ tools/release/tests/
  ```
- **iOS (`ios/`)**:
  Requires macOS with full `Xcode.app`. See `ios/SIDELOAD.md` and `ios/project.yml`.
- **Android (`android/`, Experimental)**:
  Requires JDK 17+, Android SDK Platform 35, and Gradle 8.9+:
  ```bash
  cd android && gradle testDebugUnitTest assembleDebug
  ```

## Security & Permissions Limitations

- **Zero-secret repository**: Never commit API keys, `.env`, databases (`.sqlite3`), signing keys, or personal data.
- **Android Phone Agent boundaries** (enforced independently of model prompts):
  - Explicit local pairing, task-scoped app allowlists, and immediate STOP / REVOKE.
  - Hard denial of QQ (`com.tencent.mobileqq`) and WeChat (`com.tencent.mm`) private chat control/access.
  - Refusal of protected screens (`FLAG_SECURE`, password fields, biometric prompts, lock screens).
  - No root, no unrestricted shell, no SMS/OTP harvesting, no notification scraping, and no default payment/call/SMS automation.

## License & Third-Party Notices

See `LICENSE` and `THIRD_PARTY_NOTICES.md` for open-source licenses and pinned upstream references (including Apache-2.0 architectural attribution to [wangzan101/Mika](https://github.com/wangzan101/Mika) at commit `834f331afdd5f4d3e063da2fb49d13a3dac8fac7`).

# Upstream Architecture Reference — Mika (Apache-2.0)

Status: **EXPERIMENTAL / NOT_RUN ON PHYSICAL DEVICE (WAIT_HOST_ANDROID_SDK_DEVICE)**

## Pinned Upstream Reference

- **Project**: [wangzan101/Mika](https://github.com/wangzan101/Mika)
- **License**: Apache License 2.0 (`https://github.com/wangzan101/Mika/blob/834f331afdd5f4d3e063da2fb49d13a3dac8fac7/LICENSE`)
- **Upstream NOTICE**: `Mika` / `Copyright 2026 wangzan101` (`https://github.com/wangzan101/Mika/blob/834f331afdd5f4d3e063da2fb49d13a3dac8fac7/NOTICE`)
- **Pinned Commit SHA**: `834f331afdd5f4d3e063da2fb49d13a3dac8fac7` (`refs/heads/main`, resolved via `git ls-remote`)
- **No Floating Production Dependency**: Mimi does not depend on Mika as a floating submodule or runtime library.

## Referenced Architecture Patterns

This narrow Mimi Android host (`android/`) and its paired Mimi Core adapter (`adapters/android_phone_agent/`) reference Mika's documented Android execution-host architecture patterns:

1. **Private Virtual Display Execution** (Android 12+ / API 31 minimum, Android 14+ / API 34 recommended) so background tasks avoid consuming the user's foreground screen on supported hardware.
2. **Accessibility-Based UI Observation & Bounded Input Dispatch** with independent post-action world-state readback.
3. **User-Controlled Manual Handover & Live Safe Preview** with immediate user STOP / REVOKE controls.
4. **Explicit Local Pairing & Scoped Foreground Service Lifecycle** without requiring root access.

## Deliberate Exclusions & Mimi Modifications

Per Mimi VNext18 architecture and safety boundaries (`ANDROID_PHONE_AGENT_OPEN_SOURCE.md`), the following upstream Mika subsystems were **deliberately NOT imported or implemented**:

- **No second agent loop or model router**: Mimi Core owns T0, BYOK, task lifecycle, approval, memory, GenUI, MGRS, and turn steering. Android is strictly a device-scoped tool executor.
- **No independent canonical memory database**: No duplicate memory store on Android.
- **No Mika branding, floating capsule, or assistant hijacking**: Compose UI uses Mimi mobile design tokens (`Mist Blue #5C7CF6`, `Quiet Violet #72246C`, Light `#F2F3F7`, OLED Dark `#000000`).
- **No telephony / AI phone calls** (`FlashPhone` / Volcengine real-time call stack excluded).
- **No ASR / voice UI / speech providers** in launch scope.
- **No browser engine clone**: Mimi's official Agent Browser remains WPE-only.
- **Hard-denied safety boundaries (enforced on-device independent of model prompts)**:
  - Hard denial of QQ (`com.tencent.mobileqq`, `com.tencent.tim`, etc.) and WeChat (`com.tencent.mm`, `com.tencent.wework`) private chat control/access.
  - No root, no unrestricted shell, no SMS/OTP harvesting, no notification scraping, no credential extraction, and no protected-surface (`FLAG_SECURE` / password / biometric) bypass.
  - High-risk actions (calls, SMS, messaging, payments, deletion) disabled by default.

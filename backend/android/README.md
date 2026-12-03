# Mimi Android Phone Agent Host (`android/`)

> **Status: EXPERIMENTAL / NOT_RUN ON PHYSICAL HARDWARE (`WAIT_HOST_ANDROID_SDK_DEVICE`)**
>
> Do not advertise as generally available until real physical-device acceptance gates `A01-A12` pass with signed APK, hardware model, Android version, and verified execution receipts.

## Role in Mimi Architecture

`android/` is a narrow Kotlin / Jetpack Compose device execution host for Mimi Core (`adapters/android_phone_agent/`).
- **Not a second T0 / agent loop / memory DB**: all orchestration, approvals, and memory stay in Mimi Core.
- **Least-privilege manifest**: no `READ_SMS`, `CALL_PHONE`, `RECORD_AUDIO`, `BIND_NOTIFICATION_LISTENER_SERVICE`, `QUERY_ALL_PACKAGES`, or root permissions.
- **Independent on-device policy enforcement**: `DevicePolicyEnforcer.kt` enforces app allowlists, task-scoped grants, immediate revocation, protected-surface (`FLAG_SECURE`) refusal, and hard denial of QQ (`com.tencent.mobileqq`) & WeChat (`com.tencent.mm`) private chat access independently of any model prompt.
- **Mimi mobile tokens**: Mist Blue `#5C7CF6`, Quiet Violet `#72246C`, Light `#F2F3F7`, OLED Dark `#000000`, zero ASR UI, zero Mika branding.

## Requirements (Build Host)

- JDK 17+
- Android SDK Platform 35 (`compileSdk = 35`, `minSdk = 31` / Android 12; Android 14+ / API 34 recommended)
- Gradle 8.9+
- Physical Android 12+ / 14+ device with ADB for real acceptance gates `A01-A12`

## Build & Test Commands (on an Android SDK-equipped host)

```bash
cd android
gradle testDebugUnitTest
gradle assembleDebug
```

See [UPSTREAM_REFERENCE.md](UPSTREAM_REFERENCE.md) for pinned Apache-2.0 upstream attribution.

## Payment handoff links

Set the Gradle property `mimiPaymentAppLinkHost` to the bare HTTPS hostname used for payment
returns. Android matches `/payment-handoff/return` on that host. Publish
`/.well-known/assetlinks.json` for `com.mimi.android.agent` with the release signing
certificate fingerprint to enable verified App Links. Development builds default to
`payment-handoff.invalid`. The custom return URI is `mimi://payment-handoff/return`.

The Android activity accepts a return only after an in-process caller registers a Core-approved
dispatch. It stores the dispatch binding digest and original expiry in private app storage to
validate a return after process restart. A matching return consumes the binding and reports
that merchant verification is pending. The Android host still needs an authenticated Core
dispatch and callback transport for live PAY03.

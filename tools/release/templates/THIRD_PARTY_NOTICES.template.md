# Third-Party Notices

This open-source distribution incorporates or references the following third-party open-source works under their respective licenses:

## Mika (Architecture Reference — Android Phone Agent)

- **Upstream Repository**: https://github.com/wangzan101/Mika
- **Pinned Reference Commit**: `834f331afdd5f4d3e063da2fb49d13a3dac8fac7`
- **License**: Apache License, Version 2.0
- **Upstream NOTICE**:
  ```text
  Mika
  Copyright 2026 wangzan101
  ```
- **Scope & Modifications**: Referenced for narrow Android virtual-display execution, Accessibility observation/input bridge, and user-controlled handover patterns in `android/` and `adapters/android_phone_agent/`. Mimi excludes Mika's agent loop, memory database, model router, telephony/calls stack, ASR/voice UI, and branding, and enforces independent on-device allowlist, protected-surface, and QQ/WeChat private-chat hard denials.

## Mobile UI Icons (`ios/Mimi/MobileIcons-Licenses.txt`)

- **License**: MIT / Apache-2.0 (see `ios/Mimi/MobileIcons-Licenses.txt` for per-icon attribution).

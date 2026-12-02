# Third-Party Notices

These notices cover dependencies, bundled assets, and upstream references used in Mimi. Each entry describes its scope and applicable terms.

## Python dependencies

| Project | License | Use in Mimi |
| --- | --- | --- |
| cryptography | [Apache-2.0 OR BSD-3-Clause](https://github.com/pyca/cryptography/blob/main/LICENSE) | Cryptography for the vault, device attestation, and signed updates. |
| PyJWT | [MIT](https://github.com/jpadilla/pyjwt/blob/master/LICENSE) | JWT validation for account authentication. Copyright (c) 2015-2022 José Padilla. |

## Apple platform references

| Project | License | Scope |
| --- | --- | --- |
| DeviceKit | [MIT](https://github.com/devicekit/DeviceKit/blob/master/LICENSE) | Evaluated as a device catalog reference. Copyright (c) 2015 Dennis Weissmann. |
| SFSafeSymbols | [MIT](https://github.com/SFSafeSymbols/SFSafeSymbols) | Evaluated as an SF Symbols reference. The license covers the Swift library. SF Symbols artwork is subject to Apple's terms. |

Mimi's Apple targets use native APIs. These evaluated Swift libraries are absent from the build dependency graph.

## Mika (Architecture Reference — Android Phone Agent)

- **Upstream Repository**: https://github.com/wangzan101/Mika
- **Pinned Reference Commit**: `834f331afdd5f4d3e063da2fb49d13a3dac8fac7`
- **License**: [Apache License, Version 2.0](https://github.com/wangzan101/Mika/blob/834f331afdd5f4d3e063da2fb49d13a3dac8fac7/LICENSE) (Apache-2.0)
- **[Upstream NOTICE](https://github.com/wangzan101/Mika/blob/834f331afdd5f4d3e063da2fb49d13a3dac8fac7/NOTICE)**:
  ```text
  Mika
  Copyright 2026 wangzan101
  ```
- **Scope & Modifications**: Referenced for narrow Android virtual-display execution, Accessibility observation/input bridge, and user-controlled handover patterns in `android/` and `adapters/android_phone_agent/`. Mimi excludes Mika's agent loop, memory database, model router, telephony/calls stack, ASR/voice UI, and branding, and enforces independent on-device allowlist, protected-surface, and QQ/WeChat private-chat hard denials.

## Mobile UI Icons (`ios/Mimi/MobileIcons-Licenses.txt`)

- **Licenses**: ISC and MIT. See `ios/Mimi/MobileIcons-Licenses.txt` for copyright and license texts.

## elepay-payment-logos (Payment assets)

- **Source**: [elestyle/elepay-payment-logos at `1d2caa44bc7782034959552f8c016e64c92953da`](https://github.com/elestyle/elepay-payment-logos/blob/1d2caa44bc7782034959552f8c016e64c92953da/README.md).
- **Usage terms**: The pinned upstream README permits commercial use of the payment logos. The upstream repository supplies no formal SPDX license for these assets. Trademark rights remain with their respective owners.
- **Scope**: Visa, Mastercard, and UnionPay PNG badges. The asset inventory and attribution are in `frontend/web/assets/icons/payment/THIRD_PARTY_NOTICES.md`.

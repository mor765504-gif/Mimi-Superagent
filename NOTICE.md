# Third-Party Notices and License Compliance

The root `LICENSE` (MIT License) applies to original first-party material authored for `Mimi-Superagent`. Third-party dependencies, references, and assets retain their respective licenses and copyright notices below.

**Zero GPL / AGPL / SSPL copyleft code is vendored in this repository.** Previously vendored GPL modules under `backend/adapters/link_intake/vendor/` (`html2text`, `XHS-Downloader`, `gallery-dl`) have been replaced with clean-room first-party Python implementations.

---

## 1. Frontend / Mobile UI & GenUI Attribution

- **Lucide Icons** (`frontend/web/shared/genui/lucide-icons.js`, `ios/Mimi/MobileIcons-Licenses.txt`)
  - License: **ISC License**, Copyright (c) 2026 Lucide Icons and Contributors.
  - Icons derived from **Feather** (`check`, `x`, `alert-triangle`, `info`, `search`, `clock`, `calendar`, `star`, `lock`, `globe`, `terminal`, `cpu`, `database`, `layers`, `send`, `chevron-right`, `play`, `pause`, `navigation`, `compass`, `folder`) remain subject to the **MIT License**, Copyright (c) 2013-present Cole Bemis.
  - Full verbatim notices are included in [`ios/Mimi/MobileIcons-Licenses.txt`](ios/Mimi/MobileIcons-Licenses.txt).
- **d3-array (Nice Ticks Algorithm)** (`frontend/web/shared/genui/d3-scale-axis.js`)
  - `tickStep` (`E10` / `E5` / `E2`) implements the axis tick increment algorithm from `d3-array`.
  - License: **ISC License**, Copyright (c) 2010-2023 Mike Bostock.
- **Mika Android Architecture Reference** (`android/NOTICE`)
  - [`android/NOTICE`](android/NOTICE) retains architectural reference attribution for `wangzan101/Mika` under the **Apache License 2.0**.

---

## 2. Backend Adapters & Vendored Assets (`backend/`)

- **`backend/adapters/link_intake/vendor/bilibili_opus/`**: **MIT License** (`KaiHuaDou/BBDownNext`, see directory `LICENSE` and `NOTICE`).
- **`backend/adapters/link_intake/vendor/douyin/`**: **Apache License 2.0** (`Evil0ctal/Douyin_TikTok_Download_API`, see directory `LICENSE` and `NOTICE`).
- **`backend/adapters/link_intake/vendor/x/`**: **MIT License** (`FxEmbed/FxEmbed`, see directory `LICENSE.md` and `NOTICE.md`).
- **`backend/core/assisthub_core/travel/AIRPORT_DATA_LICENSE.txt`**: **MIT License**, Copyright (c) 2020- Mike Borsetti / 2014 mwgg.

---

## 3. Runtime & Optional External Packages (`backend/runtime/mimi_harness/`)

All runtime dependencies in the unified harness stack use permissive licenses:

- **`@earendil-works/pi-ai`** (`backend/runtime/mimi_harness/pi_bridge/package.json`): **MIT License** (upstream npm dependency, no forked source code).
- **`tantivy`** (`tantivy-py`): **MIT License**.
- **`warcio`**: **Apache License 2.0**.
- **`playwright`**: **Apache License 2.0**.
- **`httpx`**: **BSD-3-Clause License**.
- **`onnxruntime`**: **MIT License**; **`tokenizers`**: **Apache License 2.0**.
- **AstrLink Guard (`QuantumNous/astrlink-guard`)**: **Apache License 2.0** (optional local privacy weights fetched at runtime; if redistributed in a bundle, include upstream `LICENSE` and `licenses/` attribution files).
- **Cua Driver (`cua-driver`) & Magpie (`yetone/magpie`)**: **MIT License**.
- **Stract**: Architectural concept reference only (`0` copied lines; zero AGPL dependency).

---

## 4. Distribution Packaging Notes (Non-Vendored Runtime Recipes)

- **Linux Desktop VM Recipe** (`backend/runtime/mimi_harness/computer/cua_desktop.py`): Contains a user-built Dockerfile recipe referencing standard Linux packages (`xfce4`, `tigervnc-standalone-server`, `novnc`, `websockify`). No binaries or GPL/MPL/LGPL packages are committed to this repository; any pre-built VM image redistribution must satisfy upstream distribution notices.
- **PyAV (`av`) in `requirements-convergence.txt`**: PyAV itself is **BSD-3-Clause**; packaged installers bundling FFmpeg binaries must verify LGPL-configured builds (or provide upstream FFmpeg corresponding source notices if distributing GPL builds).

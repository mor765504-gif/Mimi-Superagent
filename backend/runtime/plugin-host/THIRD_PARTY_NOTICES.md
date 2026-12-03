# Third-Party Notices — Mimi Plugin Host (`@mimi/plugin-host`)

This document preserves the verbatim copyright notices, license texts, upstream provenance pins, and explicit exclusion boundaries for third-party software reused in, vendored into, or verified against Mimi's standalone pure-ESM plugin runtime (`runtime/plugin-host/`).

- **Packaging Workstream**: V17P-W12 (`P01`, `P19`, `P20`)
- **Runtime Dependency Closure**: Zero external runtime npm dependencies (`dependencies: {}`; Node `>=26.13.1` pure ESM).
- **Pinned Upstream Source**: `deepseek-ai/deepseek-harness` commit `4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (version `0.2.3-alpha.2`, MIT).

Nothing in this notice alters the original terms of any listed third-party project, nor does MIT reuse require open-sourcing Mimi's first-party business layer.

---

## 1. DeepSeek Harness (Root Upstream Pin)

- **Repository**: `https://github.com/deepseek-ai/deepseek-harness`
- **Pinned Commit**: `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`
- **Version**: `0.2.3-alpha.2`
- **License**: `MIT`
- **Upstream Root `LICENSE` SHA-256**: `ebb4f09972aee8608be255debaf78451a68e95c290f55c240dec2ecfa16ea6be`

### Verbatim License Notice (`deepseek-ai/deepseek-harness/LICENSE`)

```text
MIT License

Copyright (c) 2026 DeepSeek

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. Vendored Cordis Runtime Foundation (`runtime/plugin-host/vendor/dsh-cordis/`)

Compiled from pinned upstream TypeScript sources in `deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96` to standalone Node ESM (`.mjs`) with zero external runtime npm dependencies (`@standard-schema/spec@1.1.0` MIT is type-only and erases completely at compile time).

| Package | Version | Upstream Origin | Upstream Path | Vendored File | License |
| --- | --- | --- | --- | --- | --- |
| `@deepseek-ai/cordis` | `4.2.0-alpha.1` | `https://github.com/cordiverse/cordis@01b396240ce47cf2779c40af9bc445bb748fe112` | `vendor/cordis` | `vendor/dsh-cordis/cordis.mjs` | MIT |
| `@deepseek-ai/cosmokit` | `1.10.0-alpha.1` | `https://github.com/shigma/cosmokit@02e691c5aa7f37f6e0b1cee7ee8f4a21c2e34507` | `vendor/cosmokit` | `vendor/dsh-cordis/cosmokit.mjs` | MIT |
| `@deepseek-ai/schemastery` | `3.20.0-alpha.1` | `https://github.com/shigma/schemastery@cf0b7e5481d0e31d10cdc30bc45c09366c332f27` | `vendor/schemastery` | `vendor/dsh-cordis/schemastery.mjs` | MIT |
| `@deepseek-ai/cordis-plugin-timer` (`timer`) | `1.3.0-alpha.1` | `https://github.com/cordiverse/cordis@01b396240ce47cf2779c40af9bc445bb748fe112` | `vendor/timer` | `vendor/dsh-cordis/timer.mjs` | MIT |

- **Upstream Cordis/Cosmokit/Schemastery/Timer `LICENSE` SHA-256**: `034fb52b1d57360ecbae6cb1632a88f86fd7c3d3f5631a5f082710203dda0be7`
- **Vendored Combined `LICENSE` SHA-256**: `2854b922763569d9e1e3128d48de75372a8e5ca9ffc0de0e4b662c14195d3a10`
- **Provenance Manifest**: `runtime/plugin-host/vendor/dsh-cordis/UPSTREAM_PROVENANCE.json`

### Verbatim License Notice (`vendor/dsh-cordis/LICENSE`)

```text
MIT License

Copyright (c) 2021-present Shigma
Copyright (c) 2026 DeepSeek

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 3. Extracted DeepSeek Harness MIT Utilities (`vendor/dsh-installer/` and `vendor/dsh-market/`)

Selectively extracted pure MIT utility modules from `deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (`0.2.3-alpha.2`), compiled to pure Node ESM with zero external runtime npm dependencies.

| Logical Module | Upstream Path(s) | Vendored Path(s) | License | Provenance |
| --- | --- | --- | --- | --- |
| `plugin-market-index` | `packages/util/plugin-market-index/src/{index,source,types}.ts` | `vendor/dsh-market/{plugin-market-index,source}.mjs` | MIT | `vendor/dsh-market/UPSTREAM_PROVENANCE.json` |
| `package-manifest` | `packages/util/package-manifest/src/{index,types}.ts` | `vendor/dsh-installer/package-manifest.mjs`, `vendor/dsh-market/package-manifest.mjs` | MIT | `vendor/dsh-installer/UPSTREAM_PROVENANCE.json`, `vendor/dsh-market/UPSTREAM_PROVENANCE.json` |
| `install-spec` | `packages/boot/plugin-manager/src/install-spec.ts` | `vendor/dsh-installer/install-spec.mjs`, `vendor/dsh-market/install-spec.mjs` | MIT | `vendor/dsh-installer/UPSTREAM_PROVENANCE.json`, `vendor/dsh-market/UPSTREAM_PROVENANCE.json` |
| `atomic-write` | `packages/util/atomic-write/src/index.ts`, `packages/util/error/src/index.ts` | `vendor/dsh-installer/{atomic-write,error}.mjs` | MIT | `vendor/dsh-installer/UPSTREAM_PROVENANCE.json` |
| `plugin-compatibility` | `packages/boot/app-boot/src/{plugin-compatibility,bundle-platform}.ts`, `packages/util/native-command/src/host-environment.ts` | `vendor/dsh-installer/compatibility.mjs`, `vendor/dsh-market/plugin-compatibility.mjs` | MIT | `vendor/dsh-installer/UPSTREAM_PROVENANCE.json`, `vendor/dsh-market/UPSTREAM_PROVENANCE.json` |
| `plugin-manager` operations helpers | `packages/boot/plugin-manager/src/{operations,run-tree}.ts` | `vendor/dsh-installer/operations-helpers.mjs` | MIT | `vendor/dsh-installer/UPSTREAM_PROVENANCE.json` |
| `plugin-market` read/search helpers | `packages/boot/plugin-market/src/{index-url,parse,search,error}.ts` | `vendor/dsh-market/{index-url,parse,search,error}.mjs` | MIT | `vendor/dsh-market/UPSTREAM_PROVENANCE.json` |

All extracted DSH utilities retain the verbatim `Copyright (c) 2026 DeepSeek` MIT license reproduced in Section 1 and preserved at `vendor/dsh-installer/LICENSE` and `vendor/dsh-market/LICENSE`.

### Note on Zero-Dependency SemVer / Search / YAML Replacements and ISC Reference License

In W01's upstream closure audit (`LICENSE_AUDIT.json`), upstream DSH's `plugin-market-index` and `plugin-compatibility` referenced `semver@7.8.5` (ISC), `vendor/include` referenced `yaml@2.9.0` (ISC), and `plugin-market` referenced `minisearch@7.2.0` (MIT). In Mimi's shipped `runtime/plugin-host/` closure, `vendor/dsh-installer/semver.mjs`, `vendor/dsh-market/semver.mjs`, and `vendor/dsh-market/search.mjs` implement self-contained pure-ESM equivalents with zero external runtime npm packages. For reference completeness with the audited ISC allowlist:

```text
ISC License

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 4. Pinned Verified Community Samples and External Test Targets

The following community packages and indexes are pinned for compatibility verification and acceptance testing (`runtime/plugin-host/audit/PINNED_SAMPLES.json`). None of these third-party sample payloads are vendored into Mimi's core runtime distribution; they are fetched or exercised strictly under explicit test/installation controls.

### 4.1 `dsh-test-autofix@0.1.3` (MIT)

- **Role**: Primary real community native Cordis plugin (`tested_native_cordis`)
- **Repository**: `https://github.com/1250589385/DSH-Test-Autofix`
- **Tarball URL**: `https://registry.npmjs.org/dsh-test-autofix/-/dsh-test-autofix-0.1.3.tgz`
- **Tarball SHA-256**: `7973c41f8d2c8d8031d7b313c8a92f94a5996735998e27ee5ad487a0309bb4c8`
- **npm Integrity (SRI)**: `sha512-/S6hX07A8PTtIH9RANnF6+d7663bCqMFAuA8NOIDGsnzbjjZ0uKsbspGmJg54ImMW5OFx9udQyecL79z3ARwpw==`
- **License**: `MIT`

```text
MIT License

Copyright (c) 1250589385 (DSH-Test-Autofix contributors)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 4.2 `qiushi-dsh-evidence-audit@0.1.0` (MIT)

- **Role**: Secondary audited community native Cordis lifecycle observer plugin (`tested_native_cordis`)
- **Repository**: `https://github.com/030611/qiushi-dsh-evidence-audit`
- **Tarball URL**: `https://registry.npmjs.org/qiushi-dsh-evidence-audit/-/qiushi-dsh-evidence-audit-0.1.0.tgz`
- **Tarball SHA-256**: `2faf1b1cdd60437b54b43097464ae5062804f58865d5666c0593027c8beee0cb`
- **npm Integrity (SRI)**: `sha512-akVLrAo6Fi9TGfDUEYGqUTPCTdt0htoZDaejlSfiXKVfl4NTtsDatnWJqDYMFtZQhulTvbOm3fm51/zOP5FwKQ==`
- **License**: `MIT`

```text
MIT License

Copyright (c) 030611 (qiushi-dsh-evidence-audit contributors)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 4.3 `@modelcontextprotocol/server-basic-vanillajs@2.1.0` (MIT)

- **Role**: Pinned MCP Apps bidirectional UI sample server (`mcp_app`)
- **Repository**: `https://github.com/modelcontextprotocol/ext-apps` (commit `87bcdc8cb626d214917f7485595169d1540db61d`, `examples/basic-server-vanillajs`)
- **Reference SDK**: `@modelcontextprotocol/ext-apps@2.0.4` (MIT, `sha512-B+PcbuGiaf0e5I3uy4iO5tS3Abo+5w8JvZFzHMzQdq9yVwP836zJkw2+KCGOQ0r4TM1fuQi4JdnbuWjkS4aBvg==`)
- **License**: `MIT`

```text
MIT License

Copyright (c) 2025-present Model Context Protocol contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 4.4 `dsh-plugin-catalog@2026.1126.27880` (CC0-1.0)

- **Role**: Pinned upstream DSH format-1 community plugin market index (6,974 entries)
- **Pinned Immutable URL**: `https://cdn.jsdelivr.net/npm/dsh-plugin-catalog@2026.1126.27880/index.json`
- **Index SHA-256**: `6ef15cd8cc52d0256c4e69d7aeff765d2bf21f937bedd7fd5b9d5d80cceaac72`
- **npm Tarball Integrity (SRI)**: `sha512-ziGpG6jz1l77KL9deXZRsPwxAB+du3TP++N5oKVUfZbr8CDwSs+3qAhBzJhM2252TCbinWLVJHoq8KdMtt4Btw==`
- **License**: `CC0-1.0` (Creative Commons Zero v1.0 Universal)

```text
CC0 1.0 Universal (CC0 1.0) Public Domain Dedication

The person who associated a work with this deed has dedicated the work to the
public domain by waiving all of his or her rights to the work worldwide under
copyright law, including all related and neighboring rights, to the extent
allowed by law.

You can copy, modify, distribute and perform the work, even for commercial
purposes, all without asking permission.

Statement of Purpose:
To the greatest extent permitted by, but not in contravention of, applicable
law, Affirmer hereby overtly, fully, permanently, irrevocably and
unconditionally waives, abandons, and surrenders all of Affirmer's Copyright
and Related Rights and associated claims and causes of action, whether now
known or unknown (including existing as well as future claims and causes of
action), in the Work (i) in all territories worldwide, (ii) for the maximum
duration provided by applicable law or treaty (including future time
extensions), (iii) in any current or future medium and for any number of
copies, and (iv) for any purpose whatsoever, including without limitation
commercial, advertising or promotional purposes (the "Waiver").

THE WORK IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
AFFIRMER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE WORK OR THE USE OR OTHER DEALINGS IN THE WORK.
```

### 4.5 `@modelcontextprotocol/sdk` and `@modelcontextprotocol/server-everything` (Test-Only Note — Never Bundled)

- **`@modelcontextprotocol/sdk` / `@modelcontextprotocol/client@2.2.0` / `@modelcontextprotocol/core@2.2.0`** (`MIT`, `https://github.com/modelcontextprotocol/typescript-sdk`): Audited in W01 Tier 3 as an optional Node-side MCP client SDK reference. Mimi's canonical MCP transport layer is implemented natively in Python (`adapters/plugin_gateway/mcp/`) without bundling the Node MCP SDK into `runtime/plugin-host/`.
- **`@modelcontextprotocol/server-everything@2026.8.31`** (`https://github.com/modelcontextprotocol/servers`, declared npm license string `SEE LICENSE IN LICENSE`; upstream MIT / Apache-2.0 dual-license transition): **TEST-ONLY FIXTURE — NEVER BUNDLED OR REDISTRIBUTED** in Mimi runtime artifacts. Used solely as an external protocol test target when exercising MCP integration suites.

---

## 5. Explicitly Excluded DeepSeek Harness Components and Licenses

The following upstream DSH components, subsystems, and non-permissive or proprietary dependencies are **EXPLICITLY EXCLUDED** from Mimi's runtime closure (`runtime/plugin-host/` and `adapters/plugin_gateway/`) and MUST NOT be imported, bundled, or redistributed:

| Excluded Category / Package | Declared License / Type | Exclusion Rationale |
| --- | --- | --- |
| `@deepseek-ai/libreoffice-kit` (and platform/wasm packages) | `MPL-2.0` (file-level copyleft) | Outside Mimi's permissive runtime allowlist; document conversion kit is not part of V17P plugin host. |
| `lightningcss` | `MPL-2.0` | DSH dev/CSS tooling only; never installed or bundled in Mimi. |
| `eslint-plugin-sonarjs` | `LGPL-3.0-only` | DSH repository linter devDependency only; never installed or bundled in Mimi. |
| `lru-cache@11.5.1` (via `hosted-git-info@9.0.3`), `tar@7.5.22` | `BlueOak-1.0.0` | Outside standard MIT/Apache-2.0/BSD/ISC/CC0 allowlist; avoided by extracting pure `install-spec` and `plugin-market-index/source` and excluding `apps/plugin-market-generator`. |
| `@anthropic-ai/claude-agent-sdk@0.3.263` (and Claude Code platform payloads) | `SEE LICENSE IN README.md` (Proprietary) | Commercial proprietary payload in DSH; strictly excluded from Mimi V17P. |
| Electron desktop shell (`apps/desktop`, `electron`, `electron-builder`, `@electron/*`) | MIT / Desktop runtime | Mimi ships its own native Mac/Web shell; Electron is excluded. |
| DSH React/Web frontend (`apps/web`, `packages/client/*`, `ctx.ui`, `@deepseek-ai/dsh-client-ui-*`) | MIT / UI framework | `mimi-ui/1` and Mimi Capability Center remain sole UI authority; DSH frontend plugins fail closed (`unsupported_host_service`). |
| Typert RPC server & protocol (`packages/typert/*`, `@deepseek-ai/dsh-typert-protocol`) | MIT / RPC subsystem | Replaced by Mimi's frozen `v17p-ipc/1` UDS/NDJSON protocol and `UnifiedPluginGateway`. |
| DSH Agent Loop, LLM Router, Session/Storage Stores (`packages/core/agent-loop`, `packages/core/agent`, `packages/core/session`, `ctx.agent`, `ctx.llm`, `ctx.sessions`, `ctx.storage`) | MIT / Second agent runtime | Mimi Hermes + MGRS + Core remain sole orchestration & state authority; no second agent loop or shadow DB. |
| DSH HMR & Config Editor (`vendor/hmr`, `packages/boot/hmr`, `packages/boot/config-editor`, `chokidar`, `execa`, `node-addon-require-builtin`) | MIT / Unbounded host watchers | Incompatible with Mimi's explicit generation-fenced lifecycle and fail-closed OS isolation boundary. |

---

## 6. Lancer Light-UI Visual Mechanics Reference (MIT)

- **Lancer v1.0.1 (`raylee-ai/lancer`, commit `78307bfdaf80d776ebf17d32509fd63c18c730ba`, MIT License)**:
  - Referenced strictly for engineering mechanics in `frontend/web/shared/workshop/beam.js` (stable `event_id` / `dedupeKey` deduplication, cubic Bézier endpoint dynamic tracking across scroll/resize, single active `requestAnimationFrame` loop with batched DOM read/compute/write and idle stop, and `prefers-reduced-motion` cleanup).
  - Visual geometry remains Mimi's original arc-following tapered luminous beam with white hot inner core and local bloom; Lancer's runtime/Harness is never imported or redistributed.

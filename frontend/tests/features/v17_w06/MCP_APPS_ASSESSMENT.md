# VNext17 W06 · MCP Apps Compatibility Boundary & Minimal Adapter Assessment

- **Workstream**: VNext17 W06 (`Seam-3`)
- **Authoritative UI Protocol**: `mimi-ui/1` (`frontend/web/shared/genui/{catalog.js,blocks.js,renderer.js}`, `frontend/web/shared/genui-state.js`, `frontend/web/features/gu_actions/`)
- **Adapter Implementation**: `frontend/web/shared/genui/artifacts/mcp-apps-adapter.js` (re-exported from `frontend/web/shared/genui/artifacts/index.js`)
- **Notice / Provenance**: `frontend/web/shared/genui/artifacts/NOTICE.md` (`copied_lines: 0`)

## 1. Upstream Protocol Baseline

| Attribute | Upstream Value | AssistHub / Mimi Handling |
| --- | --- | --- |
| Extension Identifier | `io.modelcontextprotocol/ui` (SEP-1865, `2026-01-26`) | Recognized via `_meta.ui.resourceUri` (and legacy `_meta["ui/resourceUri"]`) |
| Reference SDK | `@modelcontextprotocol/ext-apps` (`v1.1.x`, Apache-2.0) | Clean-room descriptor inspection only; zero SDK dependencies added to `frontend/web/` |
| Resource Transport | `ui://` URI scheme with `text/html;profile=mcp-app` | Self-contained static HTML/CSS/JS bundles adapted into `renderAppArtifact` |
| Host Communication | Bidirectional JSON-RPC 2.0 over `window.parent.postMessage` (`ui/initialize`, `tools/call`, etc.) | **Rejected by default** (`REQUIRES_HOST_RPC_BRIDGE`); iframe cannot invoke tools or mutate Core state |
| Artifact UX Reference | `open-webui/open-webui` (`Artifacts.svelte`) | Clean-room iterative version selector (`v1..vN`) + Preview/Source toggle on `<Artifact>` cards |

## 2. Compatibility & Security Boundary Matrix

| Capability / Descriptor Shape | Verdict | Native GenUI Target | Rationale |
| --- | --- | --- | --- |
| Structured MCP tool result matching supported domain (`schedule`, `tasks`, `inbox`, `finance`, `metrics_cost`, `github`) | **Supported** (`ADAPTED_NATIVE_TEMPLATE`) | `renderToolTemplate` (`<ToolCard>`) | Preserves native typography, raw units, `UNKNOWN` honesty, and U14/S3 action safety without iframe overhead |
| Verified `MaterialRef` or `ResultCapsule` output | **Supported** (`ADAPTED_NATIVE_ARTIFACT`) | `renderArtifactCard` (`<Artifact>`) | Enforces SHA-256 content parity on preview/download, missing-file failure badges, and session-scoped refs |
| Self-contained `ui://` `text/html;profile=mcp-app` with inline CSS/JS and zero external network / RPC bridge | **Supported** (`ADAPTED_STATIC_SANDBOX`) | `renderAppArtifact` (`<App>`) | Mounted inside `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">` with `default-src 'none'` CSP; only bounded `{ gu: 'h', h }` resize messages accepted |
| `ui://` app calling `parent.postMessage` JSON-RPC (`tools/call`, `ui/initialize`, `AppBridge`) | **Blocked** (`REQUIRES_HOST_RPC_BRIDGE`) | Degraded summary card (`data-app-runnable="false"`) | Guest iframe code must never bypass U14 `createActionController` or trigger unconfirmed host tool calls |
| Descriptor requesting `allow-same-origin`, `_meta.ui.permissions` (`camera`, `microphone`, `clipboardWrite`), or `_meta.ui.csp` external `connectDomains`/`resourceDomains` | **Blocked** (`BLOCKED_BY_SANDBOX_POLICY`) | Degraded summary card (`data-app-runnable="false"`) | `allow-scripts` + `allow-same-origin` would allow sandbox escape into the AssistHub shell origin |
| Raw host paths (`/Users/...`, `file:///...`, `~/...`) or unverified `ui://` URI without fetched content | **Blocked** (`RAW_HOST_PATH_FORBIDDEN` / `MISSING_RESOURCE_CONTENT`) | Degraded summary card | Prevents local path disclosure and fabricated UI readiness |

## 3. Authority & Non-Goals

1. **`mimi-ui/1` Remains Authoritative**: Native GenUI components (`Card`, `Slider`, `Choice`, `Checklist`, `Actions`, `Button`, `Artifact`, `GithubCard`, `ToolCard`, `App`) and Core state persistence (`/api/features/gu_renderer/state`, `/api/features/gu_actions/turns`) remain the sole interactive authority.
2. **Zero Heavy Dependencies**: No React, Svelte, Node bundler, or `@modelcontextprotocol/ext-apps` runtime is added to `frontend/web/`. All files comply with `tools/public_release/frontend_rules.py`.
3. **Verification Honesty**: Deterministic descriptor assessment and static `ui://` adaptation are verified by unit/component tests in `frontend/tests/features/v17_w06/w06-artifacts-genui.test.mjs`. Live third-party MCP UI server execution is explicitly recorded as `NOT_RUN` (`live_server_verification: "NOT_RUN"`) when no authorized third-party MCP UI server is configured in the test environment.

# V17P-W01 · Dependency Closure & Minimal Cordis Host Report

- **Date**: 2026-11-27
- **Workstream / Seat**: `V17P-W01` (`P01`)
- **Mimi Baseline**: `mor765504-gif/assisthub@955ea2927581d173caf9db65e4deb5375b200bf4`
- **Pinned Upstream DSH**: `deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (`0.2.3-alpha.2`, MIT)
- **Observed Runtimes**:
  - Node.js: `v26.13.1`
  - Bun: `1.4.4` (`/Users/jeonchoi/.bun/bin/bun`)
  - Python: `3.12.16` (`/Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python`)
- **Constraint Respected**: Zero `pnpm install` across the upstream DSH monorepo (no `node_modules` created in upstream or workspace).

---

## 1. Executive Conclusion (Go / Narrow Extraction Verdict)

**Verdict: VIABLE WITH MINIMAL MIT EXTRACTION + ESM COMPILATION — DO NOT IMPORT FULL DSH MONOREPO OR `dsh-plugin-manager` / `dsh-app-boot` / `dsh-mcp-client` PACKAGES DIRECTLY.**

1. **Zero-heavy-dependency core closure proven live on Node `v26.13.1`**:
   - DSH's vendored Cordis foundation (`vendor/cosmokit`, `vendor/schemastery`, `vendor/cordis`, `vendor/timer`) plus DSH's pure MIT utility sources (`packages/boot/plugin-manager/src/install-spec.ts`, `packages/util/plugin-market-index/src/source.ts`, `packages/util/atomic-write/src/index.ts`, `packages/util/error/src/index.ts`, `packages/util/package-manifest/src/index.ts`, `packages/util/official-bundles/src/index.ts`) compile cleanly into **122,413 bytes of standalone pure ESM** with **zero external runtime npm dependencies** (`@standard-schema/spec@1.1.0` is type-only and erases completely).
   - Adding full format-1 market index validation (`packages/util/plugin-market-index/src/index.ts`) and DSH compatibility evaluation (`packages/boot/app-boot/src/plugin-compatibility.ts`) adds **only 1 external runtime dependency**: `semver@7.8.5` (ISC, 0 transitive dependencies).
   - Adding static `cordis.patch.yml` YAML parsing and offline market search adds **only 2 external runtime dependencies**: `yaml@2.9.0` (ISC, 0 transitive) and `minisearch@7.2.0` (MIT, 0 transitive).
2. **Critical Node `v26.13.1` TypeScript Compatibility Finding**:
   - Node `v26.13.1` enables strip-only TypeScript execution by default (`--experimental-strip-types`) and does **not** accept `--experimental-transform-types` (exit code `9: node: bad option`).
   - Direct `.ts` imports in Node `v26.13.1` **succeed** for pure erasable-TS DSH modules (`packages/util/plugin-market-index/src/source.ts`, `packages/util/package-manifest/src/index.ts`, `packages/util/official-bundles/src/index.ts`, `packages/util/error/src/index.ts`), but **fail with `ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX`** on:
     - `vendor/cosmokit/src/index.ts` (uses TS `namespace` declarations)
     - `vendor/cordis/src/index.ts`, `vendor/schemastery/src/index.ts`, `packages/boot/plugin-manager/src/install-spec.ts`, `packages/util/plugin-detail/src/index.ts` (use TS constructor parameter properties such as `constructor(readonly spec: string)`).
   - **Actionable Decision for W03/W04/W08/W12**: Transpile the pinned MIT DSH sources to standard `.mjs` ESM artifacts (matching DSH's own published `lib/*.js` distribution model) during build/extraction using pinned `tsc` or `bun build --target=node --format=esm`, so runtime execution requires **only Node `v26.13.1`** with zero TypeScript transpiler overhead or runtime `tsx` dependency.
3. **Why Full DSH Boot/MCP Packages Are Not Imported Whole**:
   - `packages/boot/plugin-manager` pulls 11 workspace peers (including `@deepseek-ai/dsh-typert-protocol`, `@deepseek-ai/dsh-hmr`, `@deepseek-ai/dsh-user-approval`, `@deepseek-ai/dsh-sandbox`) plus `execa@10.0.1` (18 pkgs) and `hosted-git-info@9.0.3` (which pulls `lru-cache@11.5.1` under `BlueOak-1.0.0`).
   - `packages/boot/app-boot` pulls `node-addon-require-builtin@0.1.10` (11 platform native packages) and `ajv@8.20.0` (5 pkgs).
   - `packages/mcp/mcp-client` declares 15 DSH workspace peers (`dsh-agent`, `dsh-llm`, `dsh-host-webserver`, `dsh-attachment`, `dsh-credentials`, etc.).
   - `packages/core/tools` declares 7 DSH workspace peers (`dsh-agent`, `dsh-llm`, `dsh-session`, `dsh-scope`, `dsh-system-prompt`, `dsh-user-approval`).
   - Extracting the pure MIT utility logic and implementing thin Mimi adapters avoids pulling a second agent runtime, Typert RPC server, Electron/React UI, or shadow DB.

---

## 2. Measured Dependency Closure Tiers (from DSH `pnpm-lock.yaml`)

| Closure Tier | Included DSH MIT Modules | Direct External npm Deps | Transitive External npm Deps | Total External Runtime Pkgs | All Permissive (MIT/Apache/BSD/ISC)? |
|---|---|---|---|---|---|
| **Tier 0 · Core Cordis + Install Spec + Atomic Write** | `vendor/cosmokit`, `vendor/schemastery`, `vendor/cordis`, `vendor/timer`, `packages/util/package-manifest`, `packages/util/error`, `packages/util/atomic-write`, `packages/boot/plugin-manager/src/install-spec.ts`, `packages/util/plugin-market-index/src/source.ts` | `@standard-schema/spec@1.1.0` (type-only; 0 runtime bytes) | 0 | **0 runtime** (1 type-only) | Yes (MIT) |
| **Tier 1 · Market Index Validator + Compatibility** | Tier 0 + `packages/util/plugin-market-index`, `packages/boot/app-boot/src/plugin-compatibility.ts`, `packages/util/official-bundles` (subset), `packages/util/plugin-detail` | `semver@7.8.5` | 0 | **1** | Yes (ISC) |
| **Tier 2 · Static Patch YAML + Market Search** | Tier 1 + static `cordis.patch.yml` parser (subset of `vendor/include`), market search ranking | `yaml@2.9.0`, `minisearch@7.2.0` | 0 | **3 cumulative** | Yes (ISC, MIT) |
| **Tier 3 · Optional Node MCP Client SDK (W05/W10)** | Node-side MCP stdio/Streamable HTTP bridge (only where Node host owns a connection; existing Python `bound_mcp.py` remains canonical for existing bindings) | `@modelcontextprotocol/client@2.2.0`, `@modelcontextprotocol/core@2.2.0`, `zod@4.6.6` | `cross-spawn@7.0.6`, `eventsource-parser@3.1.0`, `eventsource@3.0.7`, `isexe@2.0.0`, `jose@6.2.3`, `path-key@3.1.1`, `pkce-challenge@5.0.1`, `shebang-command@2.0.0`, `shebang-regex@3.0.0`, `which@2.0.2` | **13 in SDK** (16 cumulative) | Yes (MIT, ISC) |
| **Explicitly Excluded** | `packages/core/agent-loop`, `packages/core/agent`, `packages/core/session`, `packages/typert/*`, `packages/api/remotes`, `packages/client/*`, `apps/desktop`, `apps/web`, `vendor/hmr`, `apps/plugin-market-generator` | `execa`, `hosted-git-info`, `tar`, `chokidar`, `electron`, `@anthropic-ai/claude-agent-sdk`, `@deepseek-ai/libreoffice-kit`, etc. | Hundreds (incl. proprietary, MPL-2.0, LGPL-3.0-only, BlueOak-1.0.0) | **Excluded** | Excluded |

---

## 3. Observed Smoke Checks (Commands, Outputs, Exit Codes)

### 3.1 Node `v26.13.1` Direct Type-Stripping Probe on Raw Upstream `.ts`
- **Observed**:
  - `PASS` direct import: `packages/util/plugin-market-index/src/source.ts`, `packages/util/package-manifest/src/index.ts`, `packages/util/official-bundles/src/index.ts`, `packages/util/error/src/index.ts`.
  - `FAIL (ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX)` in strip-only mode: `vendor/cosmokit/src/index.ts` (`namespace`), `vendor/cordis/src/index.ts` (parameter properties), `vendor/schemastery/src/index.ts` (parameter properties), `packages/boot/plugin-manager/src/install-spec.ts` (parameter properties), `packages/util/plugin-detail/src/index.ts` (parameter properties).
  - `FAIL (ERR_MODULE_NOT_FOUND)` without npm install: `packages/boot/app-boot/src/plugin-compatibility.ts` (only missing `semver`).

### 3.2 Node `v26.13.1` Live Execution of Compiled Zero-External-Dep Tier-0 Closure
- **Build step**: `bun build` (Bun `1.4.4`) bundling only the 10 upstream MIT Tier-0 source files with workspace specifier map -> `BUILT_BYTES: 122413` (pure ESM `.mjs`, zero `node_modules`).
- **Execution on Node `v26.13.1`**: Exit code `0`:
  - Cordis `new Context()`, `ctx.plugin(TimerPlugin)`, `ctx.plugin(EchoService)`, `ctx.inject(['echo'], ...)` with `sub.effect(() => () => { disposed = true })`, `await Promise.all([timerFiber.await(), echoFiber.await(), depFiber.await()])`, `ctx.echo.ping(...)` -> `"echo:node-v26.13.1"`, `await ctx.fiber.dispose()` -> `disposed: true`.
  - `Schema.object({ name: Schema.string().required(), count: Schema.number().default(2) })({ name: "cordis-ok" })` -> `{ "name": "cordis-ok", "count": 2 }`.
  - `parseInstallSpec("@deepseek-ai/cordis@4.1.0")` -> `{ "kind": "registry", "spec": "@deepseek-ai/cordis@4.1.0", "name": "@deepseek-ai/cordis", "range": "4.1.0" }`.
  - `pinnedGitOrigin(...)` -> `"github.com/deepseek-ai/deepseek-harness#packages/util/plugin-market-index"`.
  - `parseGitMarketIndexSource(...)` -> canonical `git+https://github.com/deepseek-ai/deepseek-harness.git?ref=4b399c39a6d1479cd84ca591b4d7c88e24d38a96`.
  - `cosmokit.deepEqual({ a: [1, 2] }, { a: [1, 2] })` -> `true`.
  - `typeof atomicWrite.writeFileAtomic === "function"` -> `true`.
  - `officialBundles.OPTIONAL_BUNDLES.length` -> `17`.

### 3.3 Python `3.12.16` Mimi Baseline Anchor Verification
- **Command**: `PYTHONPATH=/Users/jeonchoi/Dev/v17p-worktrees/w01:/Users/jeonchoi/Dev/v17p-worktrees/w01/core /Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python -c "..."`
- **Exit code**: `0`
- **Output**: `PY312_SMOKE: 3.12.16 CAPABILITIES: 52 IMPLEMENTED_TOOLS: 52 PROTOCOL: capability/v1 BOUND_UTILITIES: 4 PATCH_SHA: 226d6b8d928b`.

---

## 4. Exact Minimal `ctx` Service Interface for Native Cordis Plugins (W04 Contract Input)

To run real version-pinned DSH native Cordis plugins (verified against `dsh-test-autofix@0.1.3`, `qiushi-dsh-evidence-audit@0.1.0`, and DSH's own `@deepseek-ai/dsh-linear` / `@deepseek-ai/dsh-tool-workspace-dependencies` patterns) **without importing DSH's agent loop, LLM router, Typert server, or session DB**, Mimi's isolated Node/Cordis compatibility host (`W04`) MUST provide exactly this minimal surface:

### 4.1 Built-in Cordis Runtime Surface (`vendor/cordis` + `vendor/cosmokit` + `vendor/schemastery`)
- `ctx.plugin(plugin, config?) -> Fork` / `fiber.await()` / `fiber.dispose()`
- `ctx.inject(deps, callback)` (service dependency gating)
- `ctx.provide(name, value)` and `ctx.get(name)` (returns `undefined` for unavailable/ungranted optional services)
- `ctx.effect(callback, label?) -> disposer` (reversible registrations; automatically unwound on plugin unload or reload)
- `ctx.on(event, listener)` / `ctx.emit(event, ...args)` / `ctx.parallel(event, ...args)` / `ctx.waterfall(...)`
- `ctx.logger.{debug,info,warn,error}` (Mimi IPC logger adapter with secret redaction)

### 4.2 Minimal Mimi-Owned Service Adapters (Bridged to W06 Plugin Gateway)

| Service Key | Required / Optional | Exact Minimal Methods / Events | Security & Ownership Boundary |
|---|---|---|---|
| `ctx.tools` | **Required (core)** | `register(definition: { name, description, parameters, output: { schema, render, presentationMeta? }, execute(args, exec), timeoutMs?, presentCall? }, options?) => () => void`; emits `tools/result(exec, result)` on completion | Validates tool schema, rejects reserved names (`run_code`) and duplicates, binds registration to Cordis fiber `ctx.effect()` so unload immediately removes tool visibility; never directly calls Mimi Core SQLite or mutates static `NAMED_TOOLS`. |
| `ctx.subprocess` | **Optional (grant-gated)** | `spawn({ argv: string[], cwd?: string, env?: Record<string,string>, signal?: AbortSignal, timeoutMs?: number }) => { stdout, stderr, exitCode, kill() }` | Injected **only** when the plugin holds an explicit W07 subprocess grant under OS-level isolation (`sandbox-exec` / container / restricted UID). Scrubs all `ASSISTHUB_*`, `MIMI_*`, and host credential env vars; enforces cwd containment. Absent (`ctx.get('subprocess') === undefined`) by default. |
| `ctx.mcpManager` | **Optional (connector bridge)** | `register(name: string, entry: { transport: 'stdio' \| 'streamable-http', command?, args?, env?, cwd?, url?, headers?, oauth?: { credentialKey }, toolLoading? }) => () => void` | Forwards declarative MCP server registration to Mimi's canonical W05 MCP Manager. Never opens a duplicate transport inside the Cordis sidecar; disposal withdraws registration synchronously. |
| `ctx.systemPrompt` | **Optional (bounded text)** | `section({ name, order?, text }) => () => void`; `getSectionOrder(key: 'MCP_SERVERS' \| 'TOOLS') => number` | Collects bounded, sanitized declarative guidance text projected by W06/C0. Cannot alter tool authority, grants, or approval policies. |
| `ctx.timer` | **Optional (`vendor/timer`)** | `setTimeout`, `setInterval`, `sleep` | Fiber-scoped timers automatically cleared on plugin dispose. |

### 4.3 Explicitly Unsupported `ctx` Services (Fail Closed)
Plugins declaring `inject` on any of the following DSH host services MUST be classified as `unsupported_host_service` during inspection/preflight and MUST NOT silently mock or pull DSH subsystems:
- `ctx.agent` / `ctx.agents` / `ctx.llm` (DSH agent loop & LLM router)
- `ctx.sessions` / `ctx.sessionQuery` / `ctx.storage` (DSH session & storage stores)
- `ctx.settings` / `ctx.configEditor` / `ctx.hmr` (DSH YAML config mutator & HMR)
- `ctx.connection` / `ctx.webserver` / `ctx.typert` (DSH HTTP/WebSocket server & Typert RPC)
- `ctx.credentials` raw secret store (Mimi W07 credential broker resolves scoped refs outside the plugin process; raw secrets never enter third-party Cordis runtime)
- `ctx.ui` / `@deepseek-ai/dsh-client-ui-*` (DSH React/Electron frontend extensions)

---

## 5. Risks, Gaps & Downstream Guidance

1. **Non-erasable TS syntax in upstream DSH**: Any W03/W04/W08 code consuming vendored DSH TS sources MUST emit standard ESM `.mjs`/`.js` artifacts (verified in W12 clean packaging) rather than assuming raw `.ts` imports work under Node `v26.13.1` strip-only mode.
2. **Untrusted `cordis.patch.yml` `!!js` tag risk**: DSH's `vendor/include` supports `!!js` expressions evaluated at config load time. Mimi W03/W04 MUST reject `!!js` tags on third-party bundles (fail closed) and only parse static YAML declarations.
3. **Lifecycle install scripts & supply chain**: Upstream npm packages (including community plugins in `dsh-plugin-catalog`) may ship `preinstall`/`postinstall` scripts. W03 MUST default to `--ignore-scripts`, verify SHA-512 SRI / SHA-256 digests against pinned plans, and require separate scoped consent + OS isolation (W07) if any build script is ever requested.
4. **OS sandbox prerequisite (P09)**: Process separation (Node sidecar PID) alone is NOT a security boundary. If W07 cannot verify OS-level isolation on a target host, native third-party Cordis plugin activation MUST fail closed.
5. **MCP Apps bridge upgrade boundary (W10)**: Existing `frontend/web/shared/genui/artifacts/mcp-apps-adapter.js` (`vnext17-seam3-mcp-apps/1`) intentionally rejects bidirectional JSON-RPC `postMessage` (`REQUIRES_HOST_RPC_BRIDGE`). W10 must extend this adapter with a strictly brokered, scope-bound, revocable host bridge for `ui://` + `text/html;profile=mcp-app` while preserving `mimi-ui/1` as sole UI authority and keeping `allow-same-origin` forbidden.

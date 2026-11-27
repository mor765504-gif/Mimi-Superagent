# C0 Wiring Note · `mimi_desktop_gui` & `NativeGuiRuntime` (VNext17 W07 / Seam-4)

This document records the W07 audit of Hermes `tools/computer_use/*` (`c07501ec411b5364e5b12b7258c25a6a4c758545`) and `deploy/mimi_cli/mimi_product_runtime.py`, and provides the exact minimal C0-only wiring hooks required to integrate W07 into `ProductRuntime` and `mimi_context_features.py`.

---

## 1. Audit Summary (Why Native GUI Was Not Yet Wired Into Mimi Runtime)

1. **`hermes-api-server` explicitly drops `computer_use`**:
   - `MimiKernel` serves Mimi turns through `APIServerAdapter` (`gateway/platforms/api_server.py:2207`), which resolves `enabled_toolsets = _get_platform_tools(user_config, "api_server")`.
   - `toolsets.py:203-207` defines `"hermes-api-server"` as `_core_without("text_to_speech", "clarify", "computer_use", kanban=False)`. Neither `mimi_product_runtime.py` nor `mimi_context_features.py` re-enables `computer_use` or mounts `mimi_desktop_gui`.
2. **Missing `cua-driver` binary fails `check_computer_use_requirements()`**:
   - `tools/computer_use_tool.py:13-18` gates `computer_use` behind `check_computer_use_requirements()` (`sys.platform in ("darwin", "win32", "linux") and cua_driver_binary_available()`).
   - Mini isolated installs lacked `cua-driver` on `PATH` / canonical install locations and did not set `HERMES_CUA_DRIVER_CMD` (W08 closes packaging/install).
3. **Optional `mcp` Python SDK absent in `venv-py312`**:
   - Hermes `CuaDriverBackend.start()` (`cua_backend.py:293-294`) requires `mcp==2.0.0` (extra `computer-use` in `pyproject.toml:306`), which is absent (`mcp: None`) in `/Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python`.
   - W07's `CuaDriverStdioTransport` speaks the exact Cua Driver `>=0.20.0` newline-delimited JSON-RPC 2.0 MCP-over-stdio protocol using pure Python stdlib, eliminating that runtime failure mode even when `mcp` SDK is absent.
4. **Headless approval gate fails closed**:
   - `tools/computer_use/tool.py:318-340` runs `_request_approval(..., fail_closed_when_no_human=True)`, blocking every mutating desktop action in API-server turns unless a host-owned runtime/takeover gate manages policy.
5. **Missing Seam-4 identity, locking, launch/menu actions, and W04/W11 activity events**:
   - Upstream `COMPUTER_USE_SCHEMA` (`schema.py`) omits `launch_app` and `menu`, has no `(environment_id, node_id, session_id, window_id)` binding or anti-host-fallback guard for VMs, has no per-desktop focus/clipboard conflict lock across concurrent sessions, and emits no `mimi-ui/1` events.
6. **Cua Driver `>=0.20.0` ABI & License Findings**:
   - Verified ABI in `cua_backend_driver.py:24-29`: `binary_version >= 0.20.0`, `mcp_invocation.args`, and subcommands/flags:
     - `mcp`: `--socket`, `--grant`
     - `serve`: `--socket`, `--permission-mode`, `--capability-manifest`, `--approve-capability-manifest`, `--embedded`
     - `stop`: `--socket`
   - Platform support: `darwin` (SkyLight + AX + ScreenCaptureKit, requires TCC Accessibility + Screen Recording on `com.trycua.driver`, `--no-overlay` default on macOS), `win32` (UIA + optional `cua-driver-uia.exe`), `linux` (X11 / XWayland alpha, optional Wayland via `CUA_DRIVER_RS_ENABLE_WAYLAND=1`).
   - Licenses: Hermes `c07501ec` is **MIT** (`hermes-c07501ec/LICENSE`). `cua-driver` is an external third-party binary (`trycua/cua`, `libs/cua-driver`) not vendored in `hermes-c07501ec`; its exact bundled release license/checksum must be verified and pinned by W08 on the delivered artifact (stays `UNVERIFIED` here rather than assumed).

---

## 2. Exact C0 Wiring Proposal (C0-Owned Files Only)

### A. `deploy/mimi_cli/mimi_context_features.py`
Add `'mimi_desktop_gui'` to `PLUGINS` (line 14):
```python
PLUGINS = (
    'mimi_memory',
    'mimi_tavern',
    'mimi_capabilities',
    'mimi_search_strategy',
    'mimi_media_evidence',
    'mimi_orchestration',
    'mimi_desktop_gui',
)
```

### B. `deploy/mimi_cli/mimi_product_runtime.py`
1. In `__init__`, initialize `self.native_gui_runtime = None`.
2. In `start()` plugin bootstrap loop (line 117), include `'mimi_desktop_gui'`:
   ```python
   for plugin in ('mimi_search_strategy', 'mimi_media_evidence', 'mimi_orchestration', 'mimi_desktop_gui'):
   ```
3. If W08's `cua_driver_bundle.py` installs `cua-driver` inside `root / 'bin'`, forward its path via `HERMES_CUA_DRIVER_CMD` (or pass `private_bin_dirs=(root / 'bin',)` to `mount()`).
4. Immediately after `self.native_browser_bridge = mount_native_browser(...)` (around line 694), mount `NativeGuiRuntime`:
   ```python
   from .native_gui_runtime import mount as mount_native_gui
   native_gui = mount_native_gui(
       app,
       self.kernel,
       private_bin_dirs=(root / 'bin',),
       screenshot_dir=root / 'gui-captures',
       require_bound_context=True,
   )
   self.native_gui_runtime = native_gui
   gui_prior_cleanup = self.ui_cleanup
   def cleanup_native_gui():
       try:
           native_gui.close()
           self.native_gui_runtime = None
       except BaseException as gui_error:
           try:
               gui_prior_cleanup()
           except BaseException as prev_error:
               raise BaseExceptionGroup('native GUI and prior cleanup failed', [gui_error, prev_error])
           raise
       gui_prior_cleanup()
   self.ui_cleanup = cleanup_native_gui
   ```
   *(No extra `close()` branch needed if chained onto `self.ui_cleanup`, mirroring `native_browser_bridge`.)*

### C. `deploy/hermes/ui26_native_turn.py` (Turn Environment Binding)
Wrap native turn execution with `bind_turn_gui_context(...)` using W10's active environment identity (`mimi_environment.py`):
```python
from mimi_desktop_gui import bind_turn_gui_context

with bind_turn_gui_context(
    active_environment,
    session_id=effective_native_sid,
    run_id=run_id,
    message_id=stream_message_id,
    runtime=app.services.get('native_gui_runtime'),
    event_sink=emit_mimi_ui_event,
):
    ...
```
When W10 creates a GUI-capable VM environment, register its guest transport with `app.services['native_gui_runtime'].register_environment_transport(env.environment_id, guest_transport_factory)`. Non-GUI VMs/sandboxes (`"gui" not in env.capabilities`) and unbound VMs fail closed automatically without touching the host desktop.

---

## 3. Rollback

- Remove `'mimi_desktop_gui'` from `PLUGINS` / `plugins.enabled` (or set `MIMI_DESKTOP_GUI_DISABLED=1`).
- Remove the `mount_native_gui(...)` block from `mimi_product_runtime.py`.
- Revert the W07 commit (`git revert <commit_sha>`). Zero schema migrations or Core SQLite changes are involved.

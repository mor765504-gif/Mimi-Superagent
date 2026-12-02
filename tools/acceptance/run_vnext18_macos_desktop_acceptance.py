#!/usr/bin/env python3
"""VNext18 macOS Native Desktop Acceptance & Evidence Runner (MACD01-MACD12).

Builds (or uses a provided) signed Mimi.app, starts a real ephemeral loopback
backend backed by CoreStore + WorkshopStore + live deepseek-flash GenUI + real
approvals + real connections, launches the native AppKit/WKWebView app with
``--acceptance-capture <cfg.json>``, verifies native NSRect geometry against
``original-layout-preview.webp``, generates ``index.html`` and
``unfrozen_candidates_review.html``, and writes a SHA-256 bound acceptance
receipt.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
import hashlib
from http.cookiejar import CookieJar
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import html as html_mod
import json
import os
from pathlib import Path
import platform as py_platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Mapping, Sequence
from urllib.parse import quote
import urllib.request

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_DIR = REPO_ROOT / "core"
FRONTEND_DIR = REPO_ROOT / "frontend"
PLUGINS_DIR = REPO_ROOT / "deploy" / "hermes" / "plugins"
for _p in (str(REPO_ROOT), str(CORE_DIR), str(FRONTEND_DIR), str(PLUGINS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_OUTPUT_DIR = Path("/Users/jeonchoi/Dev/vnext18-runtime/acceptance/v18-macos-desktop")
DEFAULT_RECEIPT_PATH = Path("/Users/jeonchoi/Dev/vnext18-runtime/receipts/v18_macos_native_desktop_acceptance.json")
EXPECTED_MOBILE_BLOB_SHA1 = "51600c36ba8d23eccecc2df663a739d04f7f6d08"
REFERENCE_LAYOUT_REL = "docs/plans/2026-11-28-v18-ios-testflight-motion/assets/original-layout-preview.webp"
DESKTOP_CONTRACT_REL = "design-system/desktop/USER_CONFIRMED_MACOS_20261130.json"
MOBILE_CONTRACT_REL = "design-system/components/USER_CONFIRMED_20261130.json"

from adapters.browser_runtime.host import BrowserHostService  # noqa: E402
from adapters.multimodal.ui26_materials import AttachmentMaterials, HermesMessageReader  # noqa: E402
from adapters.notify.ui26_notifications import (  # noqa: E402
    NotificationService,
    NotificationSources,
    ReservedOutbox,
    TrustedChannels,
)
from adapters.personal_migration import PersonalMigrationManager  # noqa: E402
from adapters.plugin_gateway import UnifiedPluginGateway  # noqa: E402
from assisthub_core.chat_feedback import HermesMessageAuthorizer  # noqa: E402
from assisthub_core.groups import GroupsService  # noqa: E402
from assisthub_core.memory_service import MemoryService, bind_host_memory  # noqa: E402
from assisthub_core.service_host import CoreServiceHost  # noqa: E402
from assisthub_core.store import Store as CoreStore  # noqa: E402
from assisthub_core.ui26_routines import RoutineService  # noqa: E402
from deploy.hermes.patch_hermes_approval import create_core_approval_service  # noqa: E402
from deploy.hermes.ui26_actions import CoreActionService, NativeSessionSender  # noqa: E402
from deploy.hermes.ui26_blocks import CoreBlockRepository, NativeRenderer  # noqa: E402
from deploy.hermes.ui26_routines import HermesJobs  # noqa: E402
from deploy.mimi_cli.account_auth import (  # noqa: E402
    AccountAuthAuthority,
    OAuthProviderConfig,
    ProviderCapabilities,
    build_default_registry,
)
from deploy.mimi_cli.ota_client import OtaClient  # noqa: E402
from deploy.mimi_cli.ota_publisher import AdminAuthRegistry, OtaPublisher  # noqa: E402
from deploy.mimi_cli.ui26_connections import compose as compose_connections  # noqa: E402
from deploy.mimi_cli.ui26_host import MemoryPort, NativeTransport, ScopedFeed  # noqa: E402
from engineering.parallel_control.contracts import RegisterTask, TaskSpec, Transition  # noqa: E402
from engineering.parallel_control.mimi_native_eval_runner import (  # noqa: E402
    _deepseek_http_transport,
    resolve_local_deepseek_credential,
)
from server.app import App, create_server  # noqa: E402
from server.auth.host import HostSessions  # noqa: E402
from server.features.groups.adapter import NativeClientTransport, NativeSessions  # noqa: E402
from server.features.groups.feature import authorize_session  # noqa: E402
from server.features.mimi_memory.feature import MemoryBackend  # noqa: E402
from server.features.org_formal.registry import RegistryReader  # noqa: E402
from server.features.target_role.hermes import HermesClient  # noqa: E402
from server.shared.ui26_host import NativeMessageSource  # noqa: E402
from tools.acceptance.run_vnext18_full_feature_acceptance import (  # noqa: E402
    _AcceptanceWorkshopHost,
    _EphemeralOIDCIdP,
    _HermesLoopbackProtocol,
    _OwnedConnectionSource,
    _PreferencesProfileAdapter,
    _build_ota_release,
    _build_seats_registry,
    _http_json,
)


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    """Static HTTP handler serving repository files without stdout noise."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_blob_sha1(path: Path) -> str:
    raw = path.read_bytes()
    header = f"blob {len(raw)}\0".encode("utf-8")
    return hashlib.sha1(header + raw).hexdigest()  # noqa: S324


def _run_text_cmd(argv: Sequence[str], *, cwd: Path | None = None, timeout: int = 30) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(argv),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except Exception as exc:
        return 1, "", str(exc)


def _resolve_repo_sha(repo_root: Path) -> str:
    rc, out, _ = _run_text_cmd(["git", "-C", str(repo_root), "rev-parse", "HEAD"])
    return out if rc == 0 and out else "UNKNOWN"


def collect_host_metadata() -> dict[str, Any]:
    """Collect real macOS host OS, SDK, and hardware metadata."""
    _, prod_name, _ = _run_text_cmd(["sw_vers", "-productName"])
    _, prod_ver, _ = _run_text_cmd(["sw_vers", "-productVersion"])
    _, build_ver, _ = _run_text_cmd(["sw_vers", "-buildVersion"])
    _, sdk_ver, _ = _run_text_cmd(["xcrun", "--sdk", "macosx", "--show-sdk-version"])
    _, arch, _ = _run_text_cmd(["uname", "-m"])
    return {
        "os_name": prod_name or py_platform.system(),
        "os_version": prod_ver or py_platform.mac_ver()[0],
        "build_version": build_ver or "",
        "sdk_version": sdk_ver or "",
        "arch": arch or py_platform.machine(),
    }


def verify_app_bundle_codesign(app_bundle: Path) -> dict[str, Any]:
    """Verify codesign --verify --deep --strict and collect binary digest."""
    binary_path = app_bundle / "Contents" / "MacOS" / "Mimi"
    rc_verify, out_v, err_v = _run_text_cmd(
        ["codesign", "--verify", "--deep", "--strict", str(app_bundle)]
    )
    rc_info, out_i, err_i = _run_text_cmd(["codesign", "-dvv", str(app_bundle)])
    info_text = "\n".join(x for x in (out_i, err_i) if x).strip()
    binary_sha256 = _sha256_file(binary_path) if binary_path.is_file() else ""
    return {
        "app_bundle_path": str(app_bundle),
        "binary_path": str(binary_path),
        "binary_exists": binary_path.is_file(),
        "binary_sha256": binary_sha256,
        "codesign_verified": rc_verify == 0 and binary_path.is_file(),
        "codesign_verify_exit_code": rc_verify,
        "codesign_verify_output": "\n".join(x for x in (out_v, err_v) if x).strip(),
        "codesign_details_exit_code": rc_info,
        "codesign_details": info_text,
    }


def _stage_clean_source_for_build(repo_root: Path, dest_source: Path) -> Path:
    """Copy paired product directories without .git metadata so mac/build.sh succeeds."""
    dest_source.mkdir(parents=True, exist_ok=True)
    for rel_dir in ("core", "deploy", "adapters", "frontend", "design-system", "sre"):
        src = repo_root / rel_dir
        if src.is_dir():
            shutil.copytree(
                src,
                dest_source / rel_dir,
                ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "node_modules"),
            )
    req_file = repo_root / "requirements-convergence.txt"
    if req_file.is_file():
        shutil.copy2(req_file, dest_source / "requirements-convergence.txt")
    return dest_source


def build_signed_test_app(repo_root: Path, build_dir: Path, mimi_home: Path) -> Path:
    """Build a fresh signed test Mimi.app via mac/build.sh using an isolated temp MIMI_HOME."""
    build_sh = repo_root / "mac" / "build.sh"
    if not build_sh.is_file():
        raise FileNotFoundError(f"Missing build script: {build_sh}")
    clean_source = build_dir / "clean_source"
    app_dest = build_dir / "bundle"
    app_dest.mkdir(parents=True, exist_ok=True)
    _stage_clean_source_for_build(repo_root, clean_source)
    rc, out, err = _run_text_cmd(
        ["/bin/sh", str(build_sh), str(app_dest), str(clean_source), str(mimi_home)],
        cwd=repo_root,
        timeout=180,
    )
    if rc != 0:
        raise RuntimeError(f"mac/build.sh failed (rc={rc}): {out}\n{err}")
    app_bundle = app_dest / "Mimi.app"
    if not (app_bundle / "Contents" / "MacOS" / "Mimi").is_file():
        raise RuntimeError(f"Built Mimi.app missing executable: {app_bundle}")
    return app_bundle


def _extract_rect_metrics(rect: Mapping[str, Any] | None) -> dict[str, float] | None:
    if not isinstance(rect, Mapping):
        return None
    try:
        w = float(rect.get("width", rect.get("w", 0.0)))
        h = float(rect.get("height", rect.get("h", 0.0)))
        x = float(rect.get("x", 0.0))
        y = float(rect.get("y", 0.0))
        return {"x": x, "y": y, "width": w, "height": h}
    except (TypeError, ValueError):
        return None


def evaluate_geometry_and_reference(
    telemetry: Mapping[str, Any],
    repo_root: Path,
) -> dict[str, Any]:
    """Measure native NSRect pane proportions against original-layout-preview.webp & contract."""
    ref_path = repo_root / REFERENCE_LAYOUT_REL
    ref_info: dict[str, Any] = {
        "reference_path": REFERENCE_LAYOUT_REL,
        "exists": ref_path.is_file(),
        "expected_wide_approx_percent": {"sidebar": 16, "frontstage": 64, "backstage": 20},
        "wide_defaults_pt": {"sidebar": 232, "backstage": 290},
    }
    if ref_path.is_file():
        ref_info["sha256"] = _sha256_file(ref_path)
        with Image.open(ref_path) as im:
            ref_info["image_size_px"] = list(im.size)
            ref_info["format"] = im.format

    raw_geoms = telemetry.get("geometry")
    alias_map = {
        "wide_1440x900_empty_tasks": "wide_1440_empty_home",
        "wide_1440x900_active_tasks": "wide_1440_active_tasks",
        "narrow_1024x768": "narrow_1024_768",
        "compact_760x700_sidebar_collapsed": "compact_760_700",
    }
    geom_dict: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_geoms, Mapping):
        for k, v in raw_geoms.items():
            if isinstance(v, Mapping):
                geom_dict[str(k)] = v
    elif isinstance(raw_geoms, list):
        for v in raw_geoms:
            if isinstance(v, Mapping) and v.get("label"):
                lbl = str(v["label"])
                geom_dict[alias_map.get(lbl, lbl)] = v

    scenarios_out: dict[str, Any] = {}
    violations: list[str] = []

    for key, item in geom_dict.items():
        if not isinstance(item, Mapping):
            continue
        win = _extract_rect_metrics(item.get("window_content_rect") or item.get("window_content_bounds"))
        sb = _extract_rect_metrics(item.get("sidebar_rect") or item.get("sidebar_bounds"))
        fg = _extract_rect_metrics(item.get("frontstage_rect") or item.get("frontstage_bounds"))
        bg = _extract_rect_metrics(item.get("backstage_rect") or item.get("backstage_bounds"))
        cw = win["width"] if win and win["width"] > 0 else float(item.get("content_width_pt") or 0.0)
        sb_w = sb["width"] if sb else float(item.get("sidebar_width_pt") or 0.0)
        fg_w = fg["width"] if fg else float(item.get("frontstage_width_pt") or 0.0)
        bg_w = bg["width"] if bg else float(item.get("backstage_width_pt") or 0.0)

        sb_frac = round(sb_w / cw, 4) if cw > 0 else 0.0
        fg_frac = round(fg_w / cw, 4) if cw > 0 else 0.0
        bg_frac = round(bg_w / cw, 4) if cw > 0 else 0.0
        backstage_visible = bool(item.get("backstage_visible", not item.get("backstage_collapsed", bg_w <= 1.0) and bg_w > 1.0))
        floating_panels = item.get("persistent_floating_main_panels")
        if floating_panels is None and isinstance(item.get("frontstage_panel_bounds"), Mapping) and fg_w > 0:
            panel_m = _extract_rect_metrics(item.get("frontstage_panel_bounds"))
            if panel_m and panel_m["width"] > 0 and panel_m["width"] < fg_w:
                floating_panels = 1

        scenarios_out[str(key)] = {
            "content_width_pt": cw,
            "sidebar_width_pt": sb_w,
            "frontstage_width_pt": fg_w,
            "backstage_width_pt": bg_w,
            "sidebar_fraction": sb_frac,
            "frontstage_fraction": fg_frac,
            "backstage_fraction": bg_frac,
            "backstage_visible": backstage_visible,
            "persistent_floating_main_panels": floating_panels,
            "window_content_rect": win,
            "sidebar_rect": sb,
            "frontstage_rect": fg,
            "backstage_rect": bg,
        }

    wide_active = scenarios_out.get("wide_1440_active_tasks") or scenarios_out.get("wide_active")
    if not wide_active:
        violations.append("MISSING_WIDE_ACTIVE_GEOMETRY")
    else:
        if wide_active["backstage_fraction"] > 0.24:
            violations.append(f"WIDE_RIGHT_PANE_TOO_WIDE:{wide_active['backstage_fraction']}>0.24")
        if wide_active["frontstage_fraction"] < 0.55:
            violations.append(f"WIDE_CENTER_PANE_TOO_NARROW:{wide_active['frontstage_fraction']}<0.55")
        if wide_active.get("persistent_floating_main_panels") not in (None, 1):
            violations.append(f"MULTIPLE_FLOATING_PANELS:{wide_active.get('persistent_floating_main_panels')}")

    wide_empty = scenarios_out.get("wide_1440_empty_home") or scenarios_out.get("wide_empty")
    if not wide_empty:
        violations.append("MISSING_WIDE_EMPTY_GEOMETRY")
    else:
        if wide_empty["backstage_visible"] or wide_empty["backstage_width_pt"] > 1.0:
            violations.append("EMPTY_HOME_BACKSTAGE_NOT_HIDDEN")

    narrow_keys = [k for k in ("narrow_1024_768", "compact_760_700") if k in scenarios_out]
    if not narrow_keys:
        violations.append("MISSING_NARROW_GEOMETRY")
    for nk in narrow_keys:
        if scenarios_out[nk]["frontstage_fraction"] < 0.58:
            violations.append(f"NARROW_CENTER_BELOW_58PCT:{nk}={scenarios_out[nk]['frontstage_fraction']}")

    collapse_check = telemetry.get("independent_collapse_check")
    if isinstance(collapse_check, Mapping) and collapse_check.get("ok") is not True:
        violations.append(f"INDEPENDENT_COLLAPSE_RESIZED_OPPOSITE_PANE:{collapse_check}")

    resize_audit = telemetry.get("sidebar_header_resize_audit")
    if not isinstance(resize_audit, Mapping):
        violations.append("MISSING_SIDEBAR_HEADER_RESIZE_AUDIT")
    else:
        if resize_audit.get("ok") is not True:
            violations.append(f"SIDEBAR_HEADER_RESIZE_AUDIT_FAILED:{resize_audit.get('jump_1025_to_1024')}")
        for k in ("brand_header_1024_light", "brand_header_1024_dark", "brand_header_760_drawer"):
            item = resize_audit.get(k)
            if not isinstance(item, Mapping) or item.get("ok") is not True:
                violations.append(f"SIDEBAR_HEADER_{k.upper()}_FAILED")

    toggle_dual = telemetry.get("sidebar_toggle_mimi_and_workshop")
    if not isinstance(toggle_dual, Mapping) or toggle_dual.get("ok") is not True:
        violations.append(f"SIDEBAR_TOGGLE_MIMI_AND_WORKSHOP_FAILED:{toggle_dual}")

    return {
        "ok": len(violations) == 0,
        "reference": ref_info,
        "scenarios": scenarios_out,
        "independent_collapse_check": collapse_check if isinstance(collapse_check, Mapping) else None,
        "sidebar_header_resize_audit": resize_audit if isinstance(resize_audit, Mapping) else None,
        "sidebar_toggle_mimi_and_workshop": toggle_dual if isinstance(toggle_dual, Mapping) else None,
        "violations": violations,
    }


def _collect_live_deepseek_genui(
    hermes_proto: _HermesLoopbackProtocol,
    gu_renderer: CoreBlockRepository,
    live_sid: str,
) -> dict[str, Any]:
    """Run real deepseek-flash GenUI generation if credentials exist; never fake a model call."""
    cred = resolve_local_deepseek_credential(env=os.environ, allow_local_files=True)
    if not cred.get("present"):
        fallback_inner = (
            '<Card title="Focus Planner" sub="Fallback validated mimi-ui/1 (DeepSeek key absent)">\n'
            '  <Slider name="hours" label="Focus Hours" min="1" max="8" step="1" value="3" unit="h" />\n'
            '  <Choice name="mode" label="Mode" options="Deep|Balanced|Light" value="Balanced" />\n'
            '  <Actions><Button turn="Apply {hours}h in {mode} mode" primary="true" /></Actions>\n'
            "</Card>"
        )
        validated = gu_renderer.renderer.call({"operation": "validate", "block": {"raw_markup": fallback_inner}})
        if validated.get("valid"):
            hermes_proto.seed_verified_assistant_message(live_sid, f"```mimi-ui\n{fallback_inner}\n```")
        return {
            "live_genui_status": "WAIT_AUTH",
            "model_called": False,
            "model_id": "deepseek-flash",
            "blocker": cred.get("reason") or "DEEPSEEK_API_KEY_NOT_SET",
            "validated_render_fixture": bool(validated.get("valid")),
        }

    prompt = (
        "Generate a compact interactive mimi-ui/1 block for desktop focus planning.\n"
        'Return ONLY valid JSON with exact keys "markup" and "summary".\n'
        '"markup" MUST start with ```mimi-ui\\n and end with \\n``` and use valid tags ONLY from: '
        "Card(title, sub), Slider(name, label, min, max, step, value, unit), Choice(name, label, options, value), Actions, Button(turn, primary).\n"
        'Use Slider name="hours" min="1" max="8" step="1" value="4" unit="h", '
        'Choice name="mode" options="Deep|Balanced|Light" value="Deep", '
        'and Button turn="Apply {hours}h in {mode} mode" primary="true".'
    )
    try:
        model_resp = _deepseek_http_transport(
            api_key=cred["api_key"],
            base_url=cred["base_url"],
            model_id=cred.get("model_id") or "deepseek-flash",
            final_request={"messages": [{"role": "user", "content": prompt}]},
            timeout=30.0,
        )
        parsed = json.loads(model_resp["text"])
        raw_reply = str(parsed["markup"]).strip()
        match = re.search(r"```mimi-ui\s*\n([\s\S]*?)\n```", raw_reply)
        inner_markup = (match.group(1) if match else raw_reply).strip()
        validated = gu_renderer.renderer.call({"operation": "validate", "block": {"raw_markup": inner_markup}})
        if not validated.get("valid"):
            return {
                "live_genui_status": "FAIL",
                "model_called": True,
                "model_id": cred.get("model_id") or "deepseek-flash",
                "blocker": f"validate.mjs rejected model output: {validated}",
            }
        hermes_proto.seed_verified_assistant_message(live_sid, f"```mimi-ui\n{inner_markup}\n```")
        return {
            "live_genui_status": "PASS",
            "model_called": True,
            "model_id": cred.get("model_id") or "deepseek-flash",
            "block_id": validated["block"]["block_id"],
            "summary": parsed.get("summary"),
        }
    except Exception as exc:
        return {
            "live_genui_status": "FAIL",
            "model_called": True,
            "model_id": cred.get("model_id") or "deepseek-flash",
            "blocker": f"deepseek_call_failed:{type(exc).__name__}:{exc}",
        }


def _build_capture_scenarios() -> list[dict[str, Any]]:
    return [
        {"id": "wide_1440_empty_home", "width": 1440, "height": 900, "mode": "empty_home", "refs": ["F10", "B03"]},
        {"id": "wide_1440_active_tasks", "width": 1440, "height": 900, "mode": "active_tasks", "refs": ["MACD02", "S02", "B02", "B03", "B04", "B06"]},
        {"id": "narrow_1024_768", "width": 1024, "height": 768, "mode": "active_tasks", "refs": ["MACD02", "F06", "F08"]},
        {"id": "compact_760_700", "width": 760, "height": 700, "mode": "active_tasks", "refs": ["MACD02", "MACD09"]},
        {"id": "fullscreen", "fullscreen": True, "mode": "active_tasks", "refs": ["MACD01", "MACD09"]},
        {"id": "appearance_mist_blue_light", "theme": "mist-blue", "appearance": "light", "refs": ["MACD07"]},
        {"id": "appearance_mist_blue_dark", "theme": "mist-blue", "appearance": "dark", "refs": ["MACD07"]},
        {"id": "appearance_quiet_violet_light", "theme": "quiet-violet", "appearance": "light", "refs": ["MACD07"]},
        {"id": "appearance_quiet_violet_dark", "theme": "quiet-violet", "appearance": "dark", "refs": ["MACD06", "MACD07"]},
        {"id": "sidebar_collapse_s09", "action": "toggle_sidebar_collapse", "refs": ["S09", "MACD04"]},
        {"id": "more_menu_s10", "action": "open_more_menu", "refs": ["S10", "MACD04"]},
        {"id": "floating_detail_panel_b05", "action": "open_floating_detail", "refs": ["B05", "MACD05"]},
        {"id": "floating_notification_panel_b07", "action": "show_floating_notification", "refs": ["B07", "MACD05"]},
        {"id": "independent_workshop_window_b01", "action": "open_independent_workshop", "refs": ["B01", "MACD05", "MACD09"]},
        {"id": "inline_approval_b08_high_risk", "action": "show_inline_approval_and_high_risk", "refs": ["B08", "MACD05", "MACD10"]},
        {"id": "complex_genui_expand_f12", "action": "expand_complex_genui", "refs": ["F12", "MACD03"]},
        {"id": "dispatch_beam_6stage_b09", "action": "record_6stage_dispatch_beam", "refs": ["B04", "B09", "MACD08"]},
        {"id": "accessibility_modes", "action": "accessibility_audit", "refs": ["MACD07", "S08", "B10"]},
        {"id": "component_lab_unfrozen", "action": "component_lab", "refs": ["MACD11"]},
    ]


def _hash_all_artifacts(output_dir: Path, telemetry: Mapping[str, Any]) -> dict[str, str]:
    """Hash every artifact emitted in output_dir or referenced by native telemetry."""
    digests: dict[str, str] = {}
    out_resolved = output_dir.resolve()

    def _record_path(raw: str) -> None:
        if not raw:
            return
        p = Path(raw)
        if not p.is_absolute():
            p = out_resolved / raw
        p = p.resolve()
        if not p.is_file():
            return
        try:
            key = p.relative_to(out_resolved).as_posix()
        except ValueError:
            key = str(p)
        digests[key] = _sha256_file(p)

    for rel in ("native_acceptance_telemetry.json", "index.html", "unfrozen_candidates_review.html"):
        _record_path(rel)

    for item in telemetry.get("screenshots", []) if isinstance(telemetry.get("screenshots"), list) else []:
        if isinstance(item, Mapping):
            _record_path(str(item.get("path") or item.get("rel_path") or ""))
        elif isinstance(item, str):
            _record_path(item)

    for item in telemetry.get("recordings", []) if isinstance(telemetry.get("recordings"), list) else []:
        if isinstance(item, Mapping):
            _record_path(str(item.get("path") or item.get("rel_path") or ""))
            for kf in item.get("keyframes", []) if isinstance(item.get("keyframes"), list) else []:
                if isinstance(kf, Mapping):
                    _record_path(str(kf.get("path") or kf.get("rel_path") or ""))
                elif isinstance(kf, str):
                    _record_path(kf)
        elif isinstance(item, str):
            _record_path(item)

    for p in sorted(out_resolved.rglob("*")):
        if p.is_file() and p.suffix.lower() in {".png", ".webp", ".mov", ".mp4", ".html", ".json"}:
            rel = p.relative_to(out_resolved).as_posix()
            digests.setdefault(rel, _sha256_file(p))
    return digests


def generate_unfrozen_review_html(
    output_dir: Path,
    desktop_contract: Mapping[str, Any],
    telemetry: Mapping[str, Any],
    artifact_hashes: Mapping[str, str],
) -> Path:
    """Generate <output-dir>/unfrozen_candidates_review.html listing every null unfrozen key."""
    unfrozen_map = desktop_contract.get("unfrozen") or {}
    candidates = telemetry.get("unfrozen_candidates") or {}
    lab_shots = telemetry.get("component_lab_screenshots") or {}

    rows = []
    for key, val in unfrozen_map.items():
        if val is not None:
            continue
        cand_info = candidates.get(key)
        if isinstance(cand_info, Mapping):
            cand_val = json.dumps(cand_info.get("candidate_value", cand_info), ensure_ascii=False)
            shot_rel = str(cand_info.get("screenshot") or lab_shots.get(key) or "")
        else:
            cand_val = json.dumps(cand_info, ensure_ascii=False) if cand_info is not None else "NOT_PROVIDED_IN_TELEMETRY"
            shot_rel = str(lab_shots.get(key) or "")
        shot_sha = artifact_hashes.get(shot_rel, "")
        shot_cell = (
            f'<a href="{html_mod.escape(shot_rel)}" target="_blank">'
            f'<img src="{html_mod.escape(shot_rel)}" alt="{html_mod.escape(key)}" style="max-width:220px;border-radius:8px"/></a>'
            f'<br/><code>{html_mod.escape(shot_sha[:16])}</code>'
            if shot_rel
            else "<em>Pending Component Lab capture</em>"
        )
        rows.append(
            f"<tr>"
            f"<td><code>{html_mod.escape(key)}</code></td>"
            f"<td><code>null</code></td>"
            f"<td><code>{html_mod.escape(cand_val)}</code></td>"
            f"<td>{shot_cell}</td>"
            f'<td><span class="badge-unfrozen">UNFROZEN — 待用户视觉确认</span></td>'
            f"</tr>"
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>VNext18 macOS Desktop Unfrozen Candidates Review</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,sans-serif;margin:28px;background:#0b0c10;color:#eceef2;}}
table{{width:100%;border-collapse:collapse;margin-top:16px;font-size:13px;}}
th,td{{border:1px solid #2a2f3a;padding:10px;text-align:left;vertical-align:top;}}
th{{background:#151922;}}
code{{background:#1a202c;padding:2px 6px;border-radius:4px;font-size:12px;}}
.badge-unfrozen{{display:inline-block;padding:4px 8px;border-radius:999px;background:#7c4d00;color:#ffd584;font-weight:600;}}
a{{color:#8ab4f8;}}
</style>
</head>
<body>
<h1>VNext18 macOS 原生桌面 · 未冻结参数候选视觉评审包</h1>
<p>Contract: <code>{html_mod.escape(DESKTOP_CONTRACT_REL)}</code> · Unfrozen null count: <b>{len(rows)}</b> · <a href="index.html">Back to Acceptance Index</a></p>
<p><strong>Policy:</strong> Candidate values are reversible experiments tested in Mimi.app + Component Lab. None of these parameters are user-confirmed or frozen.</p>
<table>
<thead><tr><th>Unfrozen Key</th><th>Contract Value</th><th>Reversible Candidate Tested</th><th>Component Lab / Native Preview</th><th>Status</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
</body>
</html>
"""
    out_path = output_dir / "unfrozen_candidates_review.html"
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def generate_index_html(
    output_dir: Path,
    receipt: Mapping[str, Any],
    desktop_contract: Mapping[str, Any],
) -> Path:
    """Generate <output-dir>/index.html with MACD01-12 evidence, NSRect geometry, and 32 choices."""
    host = receipt.get("host") or {}
    app_info = receipt.get("app_bundle") or {}
    geom = receipt.get("geometry_measurements") or {}
    macd = receipt.get("macd_evidence") or {}
    hashes = receipt.get("artifact_sha256") or {}
    audit_32 = receipt.get("confirmed_32_audit") or {}

    geom_rows = []
    for sname, sdata in (geom.get("scenarios") or {}).items():
        geom_rows.append(
            f"<tr><td><code>{html_mod.escape(sname)}</code></td>"
            f"<td>{sdata.get('content_width_pt')}</td>"
            f"<td>{sdata.get('sidebar_width_pt')} ({round(sdata.get('sidebar_fraction', 0)*100, 1)}%)</td>"
            f"<td>{sdata.get('frontstage_width_pt')} ({round(sdata.get('frontstage_fraction', 0)*100, 1)}%)</td>"
            f"<td>{sdata.get('backstage_width_pt')} ({round(sdata.get('backstage_fraction', 0)*100, 1)}%)</td>"
            f"<td>{sdata.get('backstage_visible')}</td>"
            f"<td>{sdata.get('persistent_floating_main_panels')}</td></tr>"
        )

    sections = desktop_contract.get("sections") or {}
    choice_rows = []
    for sec_name in ("frontstage", "sidebar", "backstage"):
        for item in sections.get(sec_name, []):
            cid = str(item.get("id") or "")
            obs = audit_32.get(cid) or {}
            shot = str(obs.get("screenshot") or "")
            shot_cell = (
                f'<a href="{html_mod.escape(shot)}" target="_blank">{html_mod.escape(Path(shot).name)}</a>'
                if shot
                else "—"
            )
            choice_rows.append(
                f"<tr><td><code>{html_mod.escape(cid)}</code></td>"
                f"<td>{html_mod.escape(sec_name)}</td>"
                f"<td>{html_mod.escape(str(item.get('component')))}</td>"
                f"<td><code>{html_mod.escape(str(item.get('choice')))}</code></td>"
                f"<td><code>{html_mod.escape(json.dumps(item.get('confirmed_value'), ensure_ascii=False))}</code></td>"
                f"<td>{html_mod.escape(str(item.get('user_label')))}</td>"
                f"<td>{html_mod.escape(str(obs.get('status') or 'NOT_CAPTURED'))}</td>"
                f"<td>{shot_cell}</td></tr>"
            )

    media_cards = []
    for gid in [f"MACD{i:02d}" for i in range(1, 13)]:
        gdata = macd.get(gid) or {}
        shots_html = "".join(
            f'<figure><a href="{html_mod.escape(s)}" target="_blank"><img src="{html_mod.escape(s)}" alt="{gid}"/></a>'
            f'<figcaption>{html_mod.escape(Path(s).name)} <code>{html_mod.escape(hashes.get(s, "")[:14])}</code></figcaption></figure>'
            for s in gdata.get("screenshots", [])
        )
        recs_html = "".join(
            f'<div class="rec"><video controls muted loop src="{html_mod.escape(r)}" style="max-width:420px"></video>'
            f'<div><a href="{html_mod.escape(r)}" target="_blank">{html_mod.escape(Path(r).name)}</a> '
            f'<code>{html_mod.escape(hashes.get(r, "")[:14])}</code></div></div>'
            for r in gdata.get("recordings", [])
        )
        media_cards.append(
            f'<article class="card"><h3>{gid} · {html_mod.escape(str(gdata.get("status", "UNKNOWN")))}</h3>'
            f'<p>{html_mod.escape(str(gdata.get("summary", "")))}</p>'
            f'<div class="grid">{shots_html}</div>{recs_html}</article>'
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>VNext18 macOS Native Desktop Acceptance Index</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,sans-serif;margin:28px;background:#0b0c10;color:#eceef2;}}
.card{{border:1px solid #262b36;background:#12151d;border-radius:12px;padding:16px;margin:16px 0;}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px;}}
figure{{margin:0;background:#171b26;padding:8px;border-radius:8px;}}
figure img{{width:100%;border-radius:6px;display:block;}}
figcaption{{font-size:11px;margin-top:6px;color:#aeb6c4;}}
table{{width:100%;border-collapse:collapse;font-size:12px;margin-top:12px;}}
th,td{{border:1px solid #2a2f3a;padding:8px;text-align:left;vertical-align:top;}}
th{{background:#151922;}}
code{{background:#1a202c;padding:2px 5px;border-radius:4px;}}
a{{color:#8ab4f8;}}
</style>
</head>
<body>
<h1>VNext18 macOS 原生桌面验收证据索引 (MACD01–MACD12)</h1>
<p>
Candidate SHA: <code>{html_mod.escape(str(receipt.get('candidate_sha')))}</code> ·
OS: <code>{html_mod.escape(str(host.get('os_name')))} {html_mod.escape(str(host.get('os_version')))} ({html_mod.escape(str(host.get('build_version')))})</code> ·
SDK: <code>{html_mod.escape(str(host.get('sdk_version')))}</code> ·
Arch: <code>{html_mod.escape(str(host.get('arch')))}</code> ·
Codesign: <code>{app_info.get('codesign_verified')}</code> ·
Mobile Blob SHA-1: <code>{html_mod.escape(str(receipt.get('mobile_contract_blob_sha1')))}</code>
</p>
<p><a href="unfrozen_candidates_review.html"><strong>Open Unfrozen Candidates Review Pack (25 UNFROZEN items) →</strong></a></p>

<section class="card">
<h2>NSRect Geometry Comparison (Reference: <code>original-layout-preview.webp</code> ~16% / 64% / 20%, defaults 232pt / 290pt)</h2>
<table>
<thead><tr><th>Scenario</th><th>Content Width (pt)</th><th>Sidebar</th><th>Frontstage</th><th>Backstage</th><th>Backstage Visible</th><th>Floating Panels</th></tr></thead>
<tbody>{''.join(geom_rows)}</tbody>
</table>
</section>

<section class="card">
<h2>32 Confirmed-Choice Audit (F01–F12, S01–S10, B01–B10)</h2>
<table>
<thead><tr><th>ID</th><th>Layer</th><th>Component</th><th>Choice</th><th>Confirmed Value</th><th>User Label</th><th>Status</th><th>Artifact</th></tr></thead>
<tbody>{''.join(choice_rows)}</tbody>
</table>
</section>

<h2>MACD01–MACD12 Evidence</h2>
{''.join(media_cards)}
</body>
</html>
"""
    out_path = output_dir / "index.html"
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _start_real_backend(
    repo_root: Path,
    state_root: Path,
    mimi_home: Path,
) -> dict[str, Any]:
    """Start real CoreStore + WorkshopStore + approvals + connections + server.app on ephemeral loopback ports."""
    state_root = Path(state_root).resolve()
    mimi_home = Path(mimi_home).resolve()
    base = state_root / "backend_runtime"
    base.mkdir(parents=True, exist_ok=True)
    idp = _EphemeralOIDCIdP()
    tuf_repo = base / "tuf_repo"
    pub_auth = AdminAuthRegistry()
    pub_auth.register("release-bot", "pub-token-1", ("repo:init", "release:publish", "channel:promote"))
    publisher = OtaPublisher(
        repo_dir=tuf_repo,
        state_dir=base / "pub_state",
        offline_keys_dir=base / "offline_keys",
        online_keys_dir=base / "online_keys",
        auth_registry=pub_auth,
    )
    publisher.initialize_repo(actor="release-bot", token="pub-token-1", idempotency_key="init-1")
    rel_180_dir, _ = _build_ota_release(base / "ota_build", version="1.8.0", healthy=True)
    ota_client = OtaClient(
        install_root=state_root / "ota",
        repo_urls=[f"http://127.0.0.1:0"],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        instance_id="inst-v18-mac-accept",
    )
    ota_client.bootstrap_installation(
        version="1.8.0",
        release_dir=rel_180_dir,
        trusted_root_bytes=(tuf_repo / "metadata" / "root.json").read_bytes(),
    )

    lab_handler = partial(_QuietStaticHandler, directory=str(repo_root))
    lab_server = ThreadingHTTPServer(("127.0.0.1", 0), lab_handler)
    lab_server.socket.listen(64)
    threading.Thread(target=lab_server.serve_forever, daemon=True).start()
    lab_url = f"http://127.0.0.1:{lab_server.server_port}/design-system/fixtures/component-lab.html"

    core_store = CoreStore(state_root / "core.sqlite3", state_root / "core_blobs")
    seats_path = state_root / "seats.json"
    _build_seats_registry(seats_path)

    qq_sandbox = OAuthProviderConfig(
        provider_id="qq",
        display_name="QQ (Sandbox OIDC)",
        region_group="domestic",
        protocol="oidc",
        issuer=idp.issuer,
        authorization_endpoint=f"{idp.base_url}/authorize",
        token_endpoint=f"{idp.base_url}/token",
        userinfo_endpoint=f"{idp.base_url}/userinfo",
        jwks_uri=f"{idp.base_url}/.well-known/jwks",
        client_id="mimi-qq-client",
        client_secret="mimi-qq-secret",
        allowed_redirect_uris=("http://127.0.0.1/callback",),
        default_scopes=("openid", "profile"),
        pkce_required=True,
        use_oidc_id_token=True,
        environment="sandbox",
        capabilities=ProviderCapabilities(supported_surfaces=("macos_native", "desktop_web")),
    )
    auth_registry = build_default_registry(overrides={"qq": qq_sandbox})
    authority = AccountAuthAuthority(db_path=state_root / "account_auth.sqlite3", registry=auth_registry)

    hermes_proto = _HermesLoopbackProtocol()
    hermes_client = HermesClient(hermes_proto.url)
    core_host = CoreServiceHost(core_store, scopes={})
    staging_dir = state_root / "staging"
    staging_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    core_host.material_staging_dir = str(staging_dir)
    memory_guard = bind_host_memory(core_store, provision=True)
    memory_backend = MemoryBackend(MemoryPort(core_host), [])

    connections_sources: dict[tuple[str, str], dict[str, Any]] = {}
    connections_grants: dict[tuple[str, str], dict[str, tuple[str, ...]]] = {}
    connections_svc = compose_connections(core_store, sources=connections_sources, grants=connections_grants)
    outbox_dir = state_root / "outbox"
    outbox_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    notifications_svc = NotificationService(
        core_store,
        ReservedOutbox(outbox_dir, source="ui26"),
        NotificationSources(lambda p: hermes_client.open("GET", p), ScopedFeed(connections_svc, {})),
        TrustedChannels(connections_svc, {}),
    )
    approval_svc = create_core_approval_service(core_store, NativeTransport(hermes_client), {})
    groups_core = GroupsService(core_store)
    gu_renderer_svc = CoreBlockRepository(
        core_store,
        NativeRenderer(repo_root / "frontend/web/shared/genui/validate.mjs"),
        message_authorizer=lambda ident, sid, mids: HermesMessageAuthorizer(NativeTransport(hermes_client))(ident, sid, mids),
    )
    plugin_gateway = UnifiedPluginGateway(state_root=state_root / "plugins")
    personal_migration_mgr = PersonalMigrationManager(gateway=plugin_gateway)
    materials_dir = state_root / "materials"
    materials_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    materials_dir.chmod(0o700)
    attachments_svc = AttachmentMaterials(
        core_host,
        registry_root=materials_dir,
        allowed_mimes=["application/pdf", "image/png", "text/plain"],
        message_reader=HermesMessageReader(lambda m, p: hermes_client.open(m, p)),
    )
    routines_svc = RoutineService(
        core_store,
        {"hermes": HermesJobs(lambda path, method="GET", body=None: hermes_client.open(method, path, body))},
        [],
        lambda: datetime.now(timezone.utc),
    )
    browser_loop = asyncio.new_event_loop()
    loop_ready = threading.Event()
    threading.Thread(
        target=lambda: (asyncio.set_event_loop(browser_loop), browser_loop.call_soon(loop_ready.set), browser_loop.run_forever()),
        daemon=True,
    ).start()
    loop_ready.wait(timeout=5.0)
    browser_runtime_svc = BrowserHostService(browser_loop, lambda **_kw: True, timeout=15)

    owned_chat_sessions: dict[str, set[str]] = {}
    app_holder: dict[str, Any] = {}
    gu_actions_svc = CoreActionService(
        core_store,
        gu_renderer_svc,
        NativeSessionSender(
            lambda method, path, body=None, *, identity: app_holder["app"].services["u01_authenticated_request"](
                method, path, body, identity=identity
            )
        ),
    )
    verify_sess, raw_identity_for = authority.host_session_adapter(
        default_profile="default",
        allowed_seats_for=lambda _acct: ["mimi", "c0", "a1", "a2", "a3"],
    )

    def dynamic_identity_for(selector: Any) -> dict[str, Any] | None:
        facts = raw_identity_for(selector)
        if not facts or facts.get("authenticated") is not True:
            return facts
        p = facts["principal"]
        extra_sids = list(owned_chat_sessions.get(p, set()))
        facts = {
            **facts,
            "allowed_sessions": list(dict.fromkeys([*(facts.get("allowed_sessions") or []), *extra_sids])),
        }
        gu_renderer_svc.retain_identity(p, facts["profile"], facts)
        return facts

    target_role_cfg: dict[str, Any] = {
        "hermes": hermes_client,
        "hermes_for": lambda _auth: hermes_client,
        "registry": lambda: RegistryReader(seats_path, source_kind="registry", source_id="v18-mac-accept").read(),
        "roles": lambda: [],
        "observe_session_event": lambda ev, *, identity: gu_renderer_svc.observe(ev, identity=identity),
        "seat_bindings": {},
    }
    app = App(
        services={
            "v18_state_root": state_root,
            "core_host": core_host,
            "account_auth": authority,
            "ota_client": ota_client,
            "core_store": core_store,
            "preferences": _PreferencesProfileAdapter(core_store),
            "groups": {"core": groups_core},
            "org_formal": {
                "registry_path": str(seats_path),
                "source_kind": "registry",
                "source_id": "v18-mac-accept",
                "registry_readers": [],
            },
            "target_role": target_role_cfg,
            "connections": connections_svc,
            "notifications": notifications_svc,
            "approval": approval_svc,
            "gu_renderer": gu_renderer_svc,
            "gu_actions": gu_actions_svc,
            "genui_capability_provider": lambda _auth, _sid: {"channel": "ui26", "supports_ui": True, "supports_app": True},
            "genui_control_capabilities": {"absoluteChecklist": True},
            "mimi_memory": memory_backend,
            "plugin_gateway": plugin_gateway,
            "personal_migration": personal_migration_mgr,
            "migration_allowed_roots": [str(base)],
            "attachments": attachments_svc,
            "routines_guard": routines_svc,
            "browser_runtime": browser_runtime_svc,
        }
    )
    app_holder["app"] = app
    app.set_auth_provider(HostSessions(verify_sess, dynamic_identity_for))
    app.register_features()

    class _Scope:
        def scope(self, identity: dict[str, Any] | None) -> tuple[str, str]:
            if not identity or identity.get("authenticated") is not True:
                raise PermissionError("auth_required")
            return (identity["principal"], identity.get("profile") or "default")

    app.services["mimi_profiles"] = _Scope()
    app.services["groups"]["sessions"] = NativeSessions(NativeClientTransport(lambda: HermesClient(hermes_proto.url)))
    target_role_cfg["authorize_session"] = lambda auth, sid: authorize_session(app, auth, sid)
    gu_renderer_svc.message_source = NativeMessageSource(app.services["target_role_adapter"])

    app_server = create_server(app, port=0)
    app_server.socket.listen(128)
    threading.Thread(target=app_server.serve_forever, daemon=True).start()
    app_url = f"http://127.0.0.1:{app_server.server_port}"

    # Create authenticated session cookie via real OIDC sandbox login flow
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    st_start, start_resp = _http_json(
        app_url,
        "POST",
        "/api/features/auth/start",
        {"provider_id": "qq", "redirect_uri": "http://127.0.0.1/callback", "client_surface": "macos_native"},
    )
    assert st_start == 200 and start_resp.get("state"), (st_start, start_resp)
    oidc_code = idp.issue_code(
        auth_url=start_resp["authorization_url"],
        sub="mac-accept-owner-sub",
        name="润",
        email="owner@mimi.local",
    )
    cb_req = urllib.request.Request(
        f"{app_url}/api/features/auth/callback",
        data=json.dumps(
            {
                "state": start_resp["state"],
                "redirect_uri": "http://127.0.0.1/callback",
                "code": oidc_code,
                "provider_id": "qq",
                "device_label": "Mimi-MacBook-Accept",
                "platform": "macos",
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(cb_req, timeout=15) as cb_fh:
        cb_resp = json.loads(cb_fh.read().decode("utf-8"))
    principal = str((cb_resp.get("account") or {}).get("account_id") or "local-owner")
    session_cookie = ""
    cookie_name = "mimi_session"
    for ck in jar:
        if ck.name in ("mimi_session", "ui26_session"):
            cookie_name = ck.name
            session_cookie = ck.value
            break

    local_pw = secrets.token_urlsafe(24)
    pw_file = mimi_home / "state" / "authority" / "local-password"
    pw_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pw_file.write_text(local_pw, encoding="utf-8")
    pw_file.chmod(0o600)

    # Seed empty session (F10/B03), ordinary two-column session, and main active session (user + prose + GenUI + approval)
    empty_sid = hermes_proto.ensure_session("accept-desktop-empty", title="新对话")
    owned_chat_sessions.setdefault(principal, set()).add(empty_sid)

    ordinary_sid = hermes_proto.ensure_session("accept-desktop-ordinary", title="日常对话")
    owned_chat_sessions.setdefault(principal, set()).add(ordinary_sid)
    with hermes_proto.lock:
        ord_rid = f"run-{secrets.token_hex(5)}"
        ord_mid = f"user-{ord_rid}"
        hermes_proto.messages.setdefault(ordinary_sid, []).append(
            {
                "id": ord_mid,
                "session_id": ordinary_sid,
                "role": "user",
                "content": "请把今天要核对的两份文档要点先理清楚。",
                "native_message_identity": {
                    "origin_session_id": ordinary_sid,
                    "session_id": ordinary_sid,
                    "run_id": ord_rid,
                    "stream_message_id": ord_mid,
                    "message_id": ord_mid,
                    "role": "user",
                    "native_identity": "verified",
                    "run_status": "completed",
                },
            }
        )
    hermes_proto.seed_verified_assistant_message(
        ordinary_sid,
        "好的，已经按重点整理好了：\n1. 先确认左栏导航与置顶/最近从顶部自然排列。\n2. 中央阅读列与输入框左右边界对齐在 700pt 以内，助手回复保持无外框连续排版。",
    )

    live_sid = hermes_proto.ensure_session("accept-desktop-main", title="Mimi Desktop Session")
    owned_chat_sessions.setdefault(principal, set()).add(live_sid)
    with hermes_proto.lock:
        u_rid = f"run-{secrets.token_hex(5)}"
        u_mid = f"user-{u_rid}"
        hermes_proto.messages.setdefault(live_sid, []).append(
            {
                "id": u_mid,
                "session_id": live_sid,
                "role": "user",
                "content": "帮我规划今天 4 小时的深度专注计划，并确认发布前的审批项。",
                "native_message_identity": {
                    "origin_session_id": live_sid,
                    "session_id": live_sid,
                    "run_id": u_rid,
                    "stream_message_id": u_mid,
                    "message_id": u_mid,
                    "role": "user",
                    "native_identity": "verified",
                    "run_status": "completed",
                },
            }
        )
    hermes_proto.seed_verified_assistant_message(
        live_sid,
        "好的，已为你生成下方专注计划与发布前高风险审批确认，直接调整滑块或审批即可。",
    )
    target_role_cfg["seat_bindings"] = {
        "mimi": {"session_id": live_sid},
        "c0": {"session_id": live_sid},
    }
    ws_host = _AcceptanceWorkshopHost(state_root.parent / "ws", principal=principal, session_id=live_sid, repo_id="mimi-workspace")
    app.services["workshop_control"] = ws_host.control
    app.services["workshop_collaboration"] = ws_host.collaboration
    app.services["workshop_setup"] = {"configured": True, "repo_id": ws_host.repo_id}
    app.services["workshop_redo_repo_id"] = ws_host.repo_id
    app.services["workshop_accept_repo_id"] = ws_host.repo_id
    app.services["workshop_deliver_repo_id"] = ws_host.repo_id
    app.services["workshop_flags_repo_id"] = ws_host.repo_id
    ws_host.dispatch(
        "register_task",
        RegisterTask(
            task=TaskSpec(
                task_id="ws-task-1",
                repo_id=ws_host.repo_id,
                goal="VNext18 桌面运行态与扩展包巡检",
                acceptance_refs=("unit", "smoke"),
                base_sha=ws_host.run.combined_sha,
                write_set=("src",),
            )
        ),
    )
    ws_host.dispatch(
        "register_task",
        RegisterTask(
            task=TaskSpec(
                task_id="ws-task-2",
                repo_id=ws_host.repo_id,
                goal="VNext18 跨入口派工与进度同步核验",
                acceptance_refs=("unit", "smoke"),
                base_sha=ws_host.run.combined_sha,
                write_set=("src",),
            )
        ),
    )
    ws_host.dispatch("transition", Transition(entity_kind="task", entity_id="ws-task-2", state="READY"))

    ident = {"authenticated": True, "principal": principal, "profile": "default", "roles": ["owner"], "allowed_sessions": [live_sid]}
    connections_sources[(principal, "default")] = {
        "zotero": _OwnedConnectionSource(configured=True, authorized=True, target="accept-zotero")
    }
    connections_grants[(principal, "default")] = {"zotero": _OwnedConnectionSource.permissions}
    approval_svc.bind_action("accept-highrisk-op", lambda *_a, **_k: {"status": "executed"})
    approval_svc.register_pending(
        ident,
        approval_id="apr-mac-highrisk",
        request_id="req-mac-highrisk",
        session_id=live_sid,
        run_id="run-mac-apr-1",
        message_id="msg-mac-apr-1",
        summary="[High-Risk] Publish signed macOS desktop bundle (requires approval)",
        allowed_choices=["once", "session", "deny"],
        deadline=time.time() + 300,
        action_kind="accept-highrisk-op",
        action_args={"artifact": "Mimi.app"},
        tool_call_id="call-mac-hr-1",
        grant_id="grant-mac-hr-1",
    )

    genui_result = _collect_live_deepseek_genui(hermes_proto, gu_renderer_svc, live_sid)
    st_conn, conn_resp = _http_json(
        app_url,
        "GET",
        "/api/features/connections/sources",
        headers={"Cookie": f"{cookie_name}={session_cookie}"} if session_cookie else None,
    )

    return {
        "app_url": app_url,
        "lab_url": lab_url,
        "local_password": local_pw,
        "cookie_name": cookie_name,
        "session_cookie": session_cookie,
        "session_id": live_sid,
        "ordinary_session_id": ordinary_sid,
        "empty_session_id": empty_sid,
        "genui": genui_result,
        "connections_probe_status": st_conn,
        "connections_count": len(conn_resp.get("sources") or conn_resp.get("services") or []) if isinstance(conn_resp, Mapping) else 0,
        "workshop_task_id": "ws-task-1",
        "cleanup": lambda: (
            app_server.shutdown(),
            app_server.server_close(),
            lab_server.shutdown(),
            lab_server.server_close(),
            ws_host.close(),
            memory_guard.retire(),
            browser_loop.call_soon_threadsafe(browser_loop.stop),
            idp.close(),
            hermes_proto.close(),
            authority.close(),
            core_store.close(),
        ),
    }


def _launch_native_capture(
    app_bundle: Path,
    cfg_path: Path,
    mimi_home: Path,
    *,
    timeout_s: int = 180,
) -> dict[str, Any]:
    exe = app_bundle / "Contents" / "MacOS" / "Mimi"
    env = dict(os.environ)
    env["MIMI_HOME"] = str(mimi_home)
    env["MIMI_ACCEPTANCE_CONFIG"] = str(cfg_path)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [str(exe), "--acceptance-capture", str(cfg_path)],
            env=env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout_s,
            check=False,
        )
        return {
            "exit_code": proc.returncode,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
        }
    except Exception as exc:
        return {
            "exit_code": 1,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "stdout": "",
            "stderr": f"launch_error:{type(exc).__name__}:{exc}",
        }


def run_desktop_acceptance(
    *,
    repo_root: Path = REPO_ROOT,
    app_bundle: Path | None = None,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    receipt_path: Path = DEFAULT_RECEIPT_PATH,
) -> dict[str, Any]:
    """Run full native macOS desktop acceptance against real local backend and Mimi.app."""
    output_dir.mkdir(parents=True, exist_ok=True)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)

    candidate_sha = _resolve_repo_sha(repo_root)
    host_info = collect_host_metadata()
    desktop_contract_path = repo_root / DESKTOP_CONTRACT_REL
    mobile_contract_path = repo_root / MOBILE_CONTRACT_REL
    desktop_contract = json.loads(desktop_contract_path.read_text(encoding="utf-8"))
    mobile_blob_sha1 = _git_blob_sha1(mobile_contract_path)

    with tempfile.TemporaryDirectory(prefix="v18ma-", dir="/tmp") as tmp:
        tmp_path = Path(tmp).resolve()
        mimi_home = tmp_path / "mimi_home"
        mimi_home.mkdir(mode=0o700, parents=True, exist_ok=True)

        bundle_path = app_bundle.resolve() if app_bundle else build_signed_test_app(
            repo_root, tmp_path / "app_build", mimi_home
        )
        codesign_info = verify_app_bundle_codesign(bundle_path)

        backend = _start_real_backend(repo_root, tmp_path / "server_state", mimi_home)
        try:
            telemetry_path = output_dir / "native_acceptance_telemetry.json"
            cfg_path = output_dir / "acceptance_capture_config.json"
            cfg_payload = {
                "schema": "mimi-macos-desktop-acceptance-cfg/1",
                "url": backend["app_url"],
                "app_url": backend["app_url"],
                "lab_url": backend["lab_url"],
                "output_dir": str(output_dir),
                "telemetry_path": str(telemetry_path),
                "cookie_name": backend.get("cookie_name") or "mimi_session",
                "cookie_value": backend.get("session_cookie") or backend["local_password"],
                "local_password": backend["local_password"],
                "session_id": backend["session_id"],
                "empty_session_id": backend["empty_session_id"],
                "scenarios": _build_capture_scenarios(),
            }
            cfg_path.write_text(json.dumps(cfg_payload, indent=2, ensure_ascii=False), encoding="utf-8")
            launch_res = _launch_native_capture(bundle_path, cfg_path, mimi_home)
        finally:
            try:
                backend["cleanup"]()
            except Exception:
                pass

    telemetry: dict[str, Any] = {}
    if telemetry_path.is_file():
        try:
            telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
        except Exception:
            telemetry = {}

    geom_eval = evaluate_geometry_and_reference(telemetry, repo_root)
    artifact_hashes = _hash_all_artifacts(output_dir, telemetry)

    required_artifacts = [
        "shots/narrow_1024_768.png",
        "shots/narrow_1024_768_dark.png",
        "shots/compact_760_700.png",
        "shots/sidebar_toggle_mimi_collapsed.png",
        "shots/sidebar_toggle_workshop_collapsed.png",
        "recordings/resize_wide_to_narrow_1024.mov",
    ]
    missing_required_artifacts = [rel for rel in required_artifacts if rel not in artifact_hashes]
    if missing_required_artifacts:
        geom_eval["violations"].extend([f"MISSING_REQUIRED_ARTIFACT:{rel}" for rel in missing_required_artifacts])
        geom_eval["ok"] = False
    geom_eval["required_sidebar_acceptance_artifacts"] = {
        rel: (rel in artifact_hashes) for rel in required_artifacts
    }

    unfrozen_keys = [k for k, v in (desktop_contract.get("unfrozen") or {}).items() if v is None]
    unfrozen_candidates = {
        k: {
            "contract_value": None,
            "candidate_value": (telemetry.get("unfrozen_candidates") or {}).get(k),
            "status": "UNFROZEN — 待用户视觉确认",
        }
        for k in unfrozen_keys
    }

    receipt: dict[str, Any] = {
        "schema": "v18-macos-native-desktop-acceptance/1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "candidate_sha": candidate_sha,
        "repo_head": candidate_sha,
        "output_dir": str(output_dir),
        "runtime_kind": str(telemetry.get("runtime_kind") or "macos_native_app_bundle"),
        "mobile_contract_blob_sha1": mobile_blob_sha1,
        "mobile_contract_unchanged": mobile_blob_sha1 == EXPECTED_MOBILE_BLOB_SHA1,
        "desktop_contract_path": DESKTOP_CONTRACT_REL,
        "desktop_contract_sha256": _sha256_file(desktop_contract_path),
        "confirmed_choice_count": desktop_contract.get("confirmed_choice_count"),
        "host": host_info,
        "app_bundle": codesign_info,
        "launch_result": launch_res,
        "telemetry_present": telemetry_path.is_file() and bool(telemetry),
        "native_apis": telemetry.get("native_apis") or {},
        "geometry_measurements": geom_eval,
        "independent_collapse_check": telemetry.get("independent_collapse_check") or {},
        "r2_compliance": telemetry.get("r2_compliance") or {},
        "appearance_variants": telemetry.get("appearance_variants") or {},
        "accessibility": telemetry.get("accessibility") or {},
        "live_backend": {
            "app_url": backend["app_url"],
            "lab_url": backend["lab_url"],
            "workshop_task_id": backend["workshop_task_id"],
            "connections_probe_status": backend["connections_probe_status"],
            "connections_count": backend["connections_count"],
            "genui": backend["genui"],
        },
        "unfrozen_candidates": unfrozen_candidates,
        "confirmed_32_audit": telemetry.get("confirmed_32_audit") or {},
        "macd_evidence": telemetry.get("macd_evidence") or {},
        "workshop_entry_parity": telemetry.get("workshop_entry_parity") or {},
        "sidebar_header_resize_audit": telemetry.get("sidebar_header_resize_audit") or {},
        "sidebar_toggle_mimi_and_workshop": telemetry.get("sidebar_toggle_mimi_and_workshop") or {},
        "recordings": telemetry.get("recordings") or [],
        "artifact_sha256": artifact_hashes,
    }

    unfrozen_html = generate_unfrozen_review_html(output_dir, desktop_contract, telemetry, artifact_hashes)
    index_html = generate_index_html(output_dir, receipt, desktop_contract)
    receipt["artifact_sha256"][unfrozen_html.name] = _sha256_file(unfrozen_html)
    receipt["artifact_sha256"][index_html.name] = _sha256_file(index_html)
    receipt["review_artifacts"] = {
        "index_html": str(index_html),
        "index_html_sha256": receipt["artifact_sha256"][index_html.name],
        "unfrozen_candidates_review_html": str(unfrozen_html),
        "unfrozen_candidates_review_html_sha256": receipt["artifact_sha256"][unfrozen_html.name],
    }

    receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return receipt


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run VNext18 macOS native desktop acceptance.")
    parser.add_argument("--app-bundle", type=Path, default=None, help="Path to signed Mimi.app (builds fresh if omitted).")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--receipt-path", type=Path, default=DEFAULT_RECEIPT_PATH)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(list(argv) if argv is not None else None)

    receipt = run_desktop_acceptance(
        repo_root=args.repo_root.resolve(),
        app_bundle=args.app_bundle,
        output_dir=args.output_dir.resolve(),
        receipt_path=args.receipt_path.resolve(),
    )
    ok = (
        receipt.get("telemetry_present") is True
        and receipt.get("launch_result", {}).get("exit_code") == 0
        and receipt.get("app_bundle", {}).get("codesign_verified") is True
        and receipt.get("geometry_measurements", {}).get("ok") is True
        and receipt.get("workshop_entry_parity", {}).get("ok") is True
    )
    print(
        json.dumps(
            {
                "ok": ok,
                "candidate_sha": receipt.get("candidate_sha"),
                "receipt_path": str(args.receipt_path),
                "index_html": receipt.get("review_artifacts", {}).get("index_html"),
                "unfrozen_html": receipt.get("review_artifacts", {}).get("unfrozen_candidates_review_html"),
                "telemetry_present": receipt.get("telemetry_present"),
                "launch_exit_code": receipt.get("launch_result", {}).get("exit_code"),
                "geometry_ok": receipt.get("geometry_measurements", {}).get("ok"),
                "workshop_entry_parity_ok": receipt.get("workshop_entry_parity", {}).get("ok"),
                "live_genui_status": receipt.get("live_backend", {}).get("genui", {}).get("live_genui_status"),
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

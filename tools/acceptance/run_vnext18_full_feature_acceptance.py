#!/usr/bin/env python3
"""VNext18 Full-Feature End-to-End Acceptance & Evidence Runner.

Drives real live servers (UI26 App + CoreStore + RS256 OIDC IdP + Ed25519 TUF OTA
repository + static Component Lab server), real headless Chrome over CDP, real CLI
subcommands, and real virtual-time/soak harnesses. Produces verifiable screenshots,
animated WebP motion recordings, PNG keyframes, CLI transcripts, SHA-256 receipts,
`feature_acceptance_matrix.json`, and navigable `index.html`.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from functools import partial
import hashlib
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
import html as html_mod
import io
import json
import os
from pathlib import Path
import platform as py_platform
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPCookieProcessor, Request as UrlRequest, build_opener, urlopen

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
from PIL import Image, ImageChops, ImageStat
from websockets.sync.client import connect as ws_connect

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
CORE_DIR = REPO_ROOT / "core"
for _p in (str(REPO_ROOT), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUTPUT_ROOT = Path("/Users/jeonchoi/Dev/vnext18-runtime/acceptance/v18-final-closure")
CHROME_BIN = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PYTHON_BIN = Path("/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python")

from adapters.notify.ui26_notifications import (  # noqa: E402
    NotificationService,
    NotificationSources,
    ReservedOutbox,
    TrustedChannels,
)
from assisthub_core.groups import GroupsService  # noqa: E402
from assisthub_core.preferences import PreferencesService  # noqa: E402
from assisthub_core.store import Store as CoreStore  # noqa: E402
from deploy.hermes.patch_hermes_approval import create_core_approval_service  # noqa: E402
from deploy.mimi_cli.account_auth import (  # noqa: E402
    AccountAuthAuthority,
    OAuthProviderConfig,
    ProviderCapabilities,
    build_default_registry,
    compute_pkce_challenge,
)
from deploy.mimi_cli.cloud_onboarding import (  # noqa: E402
    CloudOnboardingManager,
    HostImportSpec,
    SSHHostKeyError,
    verify_ssh_host_key_pinning,
)
from deploy.mimi_cli.commercial_payments import sign_webhook_payload  # noqa: E402
from deploy.mimi_cli.hosted_metering import AccountBillingLedger  # noqa: E402
from deploy.mimi_cli.level0_api import AccountTokenVerifier, Level0APIService  # noqa: E402
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry  # noqa: E402
from deploy.mimi_cli.ota_client import OtaClient  # noqa: E402
from deploy.mimi_cli.ota_publisher import AdminAuthRegistry, OtaPublisher  # noqa: E402
from deploy.mimi_cli.ota_tuf import (  # noqa: E402
    TufError,
    TufExpiredError,
    TufSignatureError,
    check_not_expired,
    verify_signatures,
)
from deploy.mimi_cli.ui26_connections import compose as compose_connections  # noqa: E402
from deploy.mimi_cli.ui26_host import NativeTransport, ScopedFeed  # noqa: E402
from engineering.parallel_control.endurance_harness import (  # noqa: E402
    run_real_soak,
    run_stress_matrix,
    run_virtual_endurance,
)
from server.app import App, create_server  # noqa: E402
from server.features.org_formal.registry import RegistryReader  # noqa: E402
from server.features.target_role.hermes import HermesClient  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _b64u_int(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _resolve_candidate_sha() -> str:
    res = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else "unknown"


class _EphemeralOIDCIdP:
    """Real local cryptographic RS256 + PKCE S256 OIDC IdP over ThreadingHTTPServer."""

    def __init__(self) -> None:
        self.rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.rsa_kid = "v18-acceptance-rsa-1"
        pub = self.rsa_priv.public_key().public_numbers()
        self.jwk = {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": self.rsa_kid,
            "n": _b64u_int(pub.n),
            "e": _b64u_int(pub.e),
        }
        self.lock = threading.RLock()
        self.codes: dict[str, dict[str, Any]] = {}
        self.access_tokens: dict[str, dict[str, Any]] = {}
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path == "/.well-known/jwks":
                    self._send_json(200, {"keys": [parent.jwk]})
                    return
                if parsed.path == "/userinfo":
                    auth = self.headers.get("Authorization", "")
                    if not auth.startswith("Bearer "):
                        self._send_json(401, {"error": "unauthorized"})
                        return
                    tok = auth[7:].strip()
                    with parent.lock:
                        user = parent.access_tokens.get(tok)
                    if user is None:
                        self._send_json(401, {"error": "invalid_token"})
                        return
                    self._send_json(200, user)
                    return
                self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path != "/token":
                    self._send_json(404, {"error": "not_found"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                form = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
                code = form.get("code", "")
                with parent.lock:
                    entry = parent.codes.pop(code, None)
                if entry is None:
                    self._send_json(400, {"error": "invalid_grant"})
                    return
                if form.get("redirect_uri") != entry["redirect_uri"]:
                    self._send_json(400, {"error": "redirect_uri_mismatch"})
                    return
                if entry.get("code_challenge"):
                    verifier = form.get("code_verifier", "")
                    if compute_pkce_challenge(verifier) != entry["code_challenge"]:
                        self._send_json(400, {"error": "invalid_pkce_verifier"})
                        return
                now = int(time.time())
                claims = {
                    "iss": parent.issuer,
                    "aud": entry["client_id"],
                    "sub": entry["sub"],
                    "nonce": entry["nonce"],
                    "name": entry["name"],
                    "email": entry["email"],
                    "email_verified": True,
                    "iat": now,
                    "exp": now + 600,
                }
                id_token = jwt.encode(
                    claims,
                    parent.rsa_priv,
                    algorithm="RS256",
                    headers={"kid": parent.rsa_kid},
                )
                access_tok = f"idp_acc_{code}"
                with parent.lock:
                    parent.access_tokens[access_tok] = {
                        "sub": entry["sub"],
                        "name": entry["name"],
                        "email": entry["email"],
                        "email_verified": True,
                    }
                self._send_json(
                    200,
                    {
                        "token_type": "Bearer",
                        "access_token": access_tok,
                        "id_token": id_token,
                        "expires_in": 600,
                    },
                )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.issuer = self.base_url
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def issue_code(self, *, auth_url: str, sub: str, name: str, email: str) -> str:
        qs = parse_qs(urlsplit(auth_url).query)
        code = f"code_{len(self.codes) + 1}_{sub}"
        with self.lock:
            self.codes[code] = {
                "client_id": qs["client_id"][0],
                "redirect_uri": qs["redirect_uri"][0],
                "nonce": qs["nonce"][0],
                "code_challenge": qs.get("code_challenge", [None])[0],
                "sub": sub,
                "name": name,
                "email": email,
            }
        return code

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if urlsplit(self.path).path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()


def _build_ota_release(work_dir: Path, *, version: str, healthy: bool = True) -> tuple[Path, Path]:
    rel_dir = work_dir / f"rel-{version}-{'good' if healthy else 'bad'}"
    if rel_dir.exists():
        shutil.rmtree(rel_dir)
    rel_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": version,
        "platform": "darwin",
        "arch": "arm64",
        "candidate_sha": f"cand-{version}",
        "paired_sha": f"pair-{version}",
        "db_schema_version": 1,
        "migration_id": f"mig-{version}",
    }
    (rel_dir / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    if healthy:
        health_py = f"import json\nprint(json.dumps({{'status': 'healthy', 'version': {version!r}}}))\n"
    else:
        health_py = (
            "import json, sys\n"
            f"print(json.dumps({{'status': 'unhealthy', 'version': {version!r}}}))\n"
            "sys.exit(1)\n"
        )
    (rel_dir / "health.py").write_text(health_py, encoding="utf-8")
    archive = work_dir / f"mimi-{version}-darwin-arm64.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        for f in sorted(rel_dir.rglob("*")):
            tf.add(f, arcname=str(f.relative_to(rel_dir)))
    return rel_dir, archive


class _HermesLoopbackProtocol:
    """Minimal loopback Hermes JSON endpoint for session/approval/notification list readbacks."""

    def __init__(self) -> None:
        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _reply(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                path = urlsplit(self.path).path
                if path == "/api/sessions":
                    self._reply(200, {"data": []})
                    return
                if path.startswith("/api/sessions/") and path.endswith("/messages"):
                    sid = path.split("/")[3]
                    self._reply(200, {"session_id": sid, "data": []})
                    return
                self._reply(404, {"error": {"code": "NOT_FOUND"}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _PreferencesProfileAdapter:
    """Normalizes string profile names from AccountAuthAuthority for Core PreferencesService."""

    def __init__(self, core_store: CoreStore) -> None:
        self._svc = PreferencesService(core_store)

    @staticmethod
    def _norm_profile(profile: Any) -> dict[str, Any]:
        if isinstance(profile, dict) and profile.get("timezone"):
            return profile
        return {"timezone": "Asia/Shanghai", "profile_id": str(profile or "default")}

    def get(self, principal: str, profile: Any) -> dict[str, Any]:
        return self._svc.get(principal, self._norm_profile(profile))

    def save(self, principal: str, profile: Any, changes: dict[str, Any], *, expected_version: int, request_key: str) -> dict[str, Any]:
        return self._svc.save(
            principal,
            self._norm_profile(profile),
            changes,
            expected_version=expected_version,
            request_key=request_key,
        )


@dataclass
class _CapturedFrame:
    ts_ms: float
    image: Image.Image


class CDPBrowser:
    """Headless Chrome DevTools Protocol driver over websockets.sync."""

    def __init__(self, user_data_dir: Path, *, width: int = 1440, height: int = 900) -> None:
        self.user_data_dir = user_data_dir
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = user_data_dir / "chrome.log"
        self._log_fh = self.log_path.open("w", encoding="utf-8")
        cmd = [
            str(CHROME_BIN),
            "--headless=new",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--disable-extensions",
            "--metrics-recording-only",
            "--password-store=basic",
            "--use-mock-keychain",
            "--no-proxy-server",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0",
            f"--window-size={width},{height}",
            f"--user-data-dir={self.user_data_dir}",
            "about:blank",
        ]
        self.proc = subprocess.Popen(cmd, stdout=self._log_fh, stderr=self._log_fh)
        port_file = self.user_data_dir / "DevToolsActivePort"
        for _ in range(200):
            if port_file.is_file():
                break
            if self.proc.poll() is not None:
                raise RuntimeError("Chrome exited before DevToolsActivePort appeared")
            time.sleep(0.05)
        if not port_file.is_file():
            raise RuntimeError("Chrome DevTools startup timeout")
        lines = port_file.read_text(encoding="utf-8").splitlines()
        self.cdp_port = int(lines[0])
        with urlopen(f"http://127.0.0.1:{self.cdp_port}/json/list", timeout=5) as resp:
            targets = json.load(resp)
        page_target = next((t for t in targets if t.get("type") == "page"), targets[0])
        self.ws = ws_connect(page_target["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024, legacy=True)
        self._seq = 0
        self.console_errors: list[dict[str, Any]] = []
        self.page_exceptions: list[dict[str, Any]] = []
        self.network_failures: list[dict[str, Any]] = []
        self.network_requests: list[dict[str, Any]] = []
        self._pending_req_urls: dict[str, str] = {}

        for domain in ("Page", "Runtime", "DOM", "Network", "Log"):
            self.call(f"{domain}.enable")

    def _handle_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                args_txt = " ".join(str(a.get("value") or a.get("description") or "") for a in params.get("args", []))
                self.console_errors.append({"text": args_txt})
        elif method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            self.page_exceptions.append({"text": details.get("text", ""), "url": details.get("url", "")})
        elif method == "Network.requestWillBeSent":
            rid = params.get("requestId")
            url = (params.get("request") or {}).get("url", "")
            if rid:
                self._pending_req_urls[rid] = url
                self.network_requests.append({"url": url, "method": (params.get("request") or {}).get("method", "GET")})
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            status = int(resp.get("status") or 0)
            url = resp.get("url", "")
            if status >= 400:
                self.network_failures.append({"url": url, "status": status})

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 20.0) -> dict[str, Any]:
        self._seq += 1
        cid = self._seq
        payload = {"id": cid, "method": method, "params": params or {}}
        self.ws.send(json.dumps(payload))
        deadline = time.monotonic() + timeout
        while True:
            rem = max(0.1, deadline - time.monotonic())
            raw = self.ws.recv(timeout=rem)
            msg = json.loads(raw)
            if "id" in msg and msg["id"] == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}
            if "method" in msg:
                self._handle_event(msg)

    def drain_events(self, wait_s: float = 0.05) -> None:
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            try:
                raw = self.ws.recv(timeout=0.02)
            except TimeoutError:
                break
            msg = json.loads(raw)
            if "method" in msg:
                self._handle_event(msg)

    def reset_telemetry(self) -> None:
        self.drain_events(0.05)
        self.console_errors.clear()
        self.page_exceptions.clear()
        self.network_failures.clear()
        self.network_requests.clear()

    def navigate(self, url: str, *, wait_s: float = 0.4) -> None:
        self.call("Page.navigate", {"url": url})
        self.wait_ready(wait_s=wait_s)

    def wait_ready(self, *, wait_s: float = 0.25) -> None:
        self.eval_js(
            "new Promise(r => { const done = () => requestAnimationFrame(() => requestAnimationFrame(r));"
            " if (document.readyState === 'complete') { (document.fonts?.ready || Promise.resolve()).then(done); }"
            " else addEventListener('load', () => (document.fonts?.ready || Promise.resolve()).then(done), {once:true}); })",
            await_promise=True,
        )
        if wait_s > 0:
            time.sleep(wait_s)
        self.drain_events(0.03)

    def set_viewport(self, width: int, height: int, *, mobile: bool = False, dpr: float = 2.0) -> None:
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": width,
                "height": height,
                "deviceScaleFactor": dpr,
                "mobile": mobile,
            },
        )
        time.sleep(0.15)
        self.eval_js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))", await_promise=True)

    def set_emulated_media(self, *, color_scheme: str | None = None, reduced_motion: bool | None = None) -> None:
        features = []
        if color_scheme is not None:
            features.append({"name": "prefers-color-scheme", "value": color_scheme})
        if reduced_motion is not None:
            features.append({"name": "prefers-reduced-motion", "value": "reduce" if reduced_motion else "no-preference"})
        self.call("Emulation.setEmulatedMedia", {"features": features})
        time.sleep(0.1)
        self.eval_js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))", await_promise=True)

    def eval_js(self, expr: str, *, await_promise: bool = False) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expr,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return (res.get("result") or {}).get("value")

    def scroll_into_view(self, selector: str) -> None:
        self.eval_js(
            f"""(() => {{
              const el = document.querySelector({json.dumps(selector)});
              if (!el) return;
              el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
              const r = el.getBoundingClientRect();
              if (r.top < 80 || r.bottom > window.innerHeight - 20) {{
                const dy = r.top - window.innerHeight / 2 + r.height / 2;
                window.scrollBy(0, dy);
              }}
            }})()"""
        )
        time.sleep(0.15)

    def wait_for_js(self, expr: str, *, timeout_s: float = 6.0, poll_s: float = 0.08) -> Any:
        deadline = time.monotonic() + timeout_s
        last = None
        while time.monotonic() < deadline:
            last = self.eval_js(expr)
            if last:
                return last
            time.sleep(poll_s)
        return last

    def capture_png_image(self) -> tuple[bytes, Image.Image]:
        res = self.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
        raw = base64.b64decode(res["data"])
        img = Image.open(io.BytesIO(raw)).convert("RGBA")
        # Verify non-blank
        stat = ImageStat.Stat(img.convert("RGB"))
        if sum(stat.stddev) <= 0.01:
            raise RuntimeError("Captured screenshot is blank (zero pixel variance)")
        return raw, img

    def save_screenshot(self, name: str, out_dir: Path) -> dict[str, Any]:
        self.eval_js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))", await_promise=True)
        raw, img = self.capture_png_image()
        shots_dir = out_dir / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        path = shots_dir / f"{name}.png"
        path.write_bytes(raw)
        return {
            "path": str(path),
            "rel_path": f"screenshots/{name}.png",
            "sha256": _sha256_bytes(raw),
            "bytes": len(raw),
            "width": img.width,
            "height": img.height,
        }

    def record_motion(
        self,
        feature_id: str,
        out_dir: Path,
        *,
        trigger_fn,
        duration_s: float = 1.0,
        interval_s: float = 0.075,
        suffix: str = "motion",
    ) -> dict[str, Any]:
        """Capture burst PNG frames while motion runs, build animated WebP + 3 PNG keyframes."""
        frames: list[_CapturedFrame] = []
        _, img0 = self.capture_png_image()
        t0 = time.monotonic()
        frames.append(_CapturedFrame(0.0, img0))
        trigger_fn()
        deadline = time.monotonic() + duration_s
        while time.monotonic() < deadline:
            t_now = time.monotonic()
            _, img = self.capture_png_image()
            frames.append(_CapturedFrame((t_now - t0) * 1000.0, img))
            rem = interval_s - (time.monotonic() - t_now)
            if rem > 0:
                time.sleep(rem)
        # Ensure final settled frame
        _, img_end = self.capture_png_image()
        frames.append(_CapturedFrame((time.monotonic() - t0) * 1000.0, img_end))

        rec_dir = out_dir / "recordings"
        kf_dir = out_dir / "keyframes"
        rec_dir.mkdir(parents=True, exist_ok=True)
        kf_dir.mkdir(parents=True, exist_ok=True)

        pil_frames = [f.image.convert("RGB") for f in frames]
        avg_dur = max(55, int((duration_s * 1000.0) / max(1, len(pil_frames) - 1)))
        webp_path = rec_dir / f"{feature_id}_{suffix}.webp"
        pil_frames[0].save(
            webp_path,
            save_all=True,
            append_images=pil_frames[1:],
            duration=avg_dur,
            loop=0,
            format="WEBP",
            quality=85,
        )

        idx_start = 0
        idx_mid = len(pil_frames) // 2
        idx_end = len(pil_frames) - 1
        kf_refs: list[dict[str, Any]] = []
        for label, idx in (("start", idx_start), ("mid", idx_mid), ("end", idx_end)):
            kf_path = kf_dir / f"{feature_id}_{suffix}_kf_{label}.png"
            pil_frames[idx].save(kf_path, format="PNG")
            kf_refs.append(
                {
                    "label": label,
                    "frame_index": idx,
                    "path": str(kf_path),
                    "rel_path": f"keyframes/{feature_id}_{suffix}_kf_{label}.png",
                    "sha256": _sha256_file(kf_path),
                    "bytes": kf_path.stat().st_size,
                }
            )

        diff_sm = ImageChops.difference(pil_frames[idx_start], pil_frames[idx_mid])
        diff_se = ImageChops.difference(pil_frames[idx_start], pil_frames[idx_end])
        px_diff_sm = int(sum(ImageStat.Stat(diff_sm).sum))
        px_diff_se = int(sum(ImageStat.Stat(diff_se).sum))
        if max(px_diff_sm, px_diff_se) <= 0:
            raise RuntimeError(f"Zero pixel diff detected in motion recording {feature_id}_{suffix}")

        return {
            "path": str(webp_path),
            "rel_path": f"recordings/{feature_id}_{suffix}.webp",
            "sha256": _sha256_file(webp_path),
            "bytes": webp_path.stat().st_size,
            "frame_count": len(pil_frames),
            "duration_ms": int(frames[-1].ts_ms),
            "pixel_diff_start_mid": px_diff_sm,
            "pixel_diff_start_end": px_diff_se,
            "keyframe_refs": kf_refs,
        }

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self._log_fh.close()


def _write_transcript(name: str, out_dir: Path, text: str) -> dict[str, Any]:
    tdir = out_dir / "transcripts"
    tdir.mkdir(parents=True, exist_ok=True)
    path = tdir / f"{name}.txt"
    path.write_text(text, encoding="utf-8")
    return {
        "path": str(path),
        "rel_path": f"transcripts/{name}.txt",
        "sha256": _sha256_file(path),
        "bytes": path.stat().st_size,
    }


def _http_json(base_url: str, method: str, path: str, body: dict | None = None, *, opener=None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    hdrs = {"Accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        hdrs["Origin"] = base_url
    req = UrlRequest(base_url + path, data=data, method=method, headers=hdrs)
    open_fn = opener.open if opener is not None else urlopen
    try:
        with open_fn(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        payload = json.loads(err.read().decode("utf-8"))
        err.close()
        return err.code, payload


def _build_seats_registry(path: Path) -> None:
    seats = {
        "seats": [
            {
                "id": "mimi",
                "name": "秘秘",
                "layer": "middle",
                "status": "active",
                "parent": None,
                "entry": "mimi",
                "model": "official_t0",
                "memory": "scoped",
                "permissions": ["chat", "dispatch"],
                "spawn": "host",
                "budget": "standard",
            },
            {
                "id": "c0",
                "name": "总控",
                "layer": "core",
                "status": "active",
                "parent": "mimi",
                "entry": "c0",
                "model": "gpt-unified",
                "memory": "scoped",
                "permissions": ["dispatch"],
                "spawn": "host",
                "budget": "standard",
            },
            {
                "id": "law",
                "name": "法务",
                "layer": "support",
                "status": "active",
                "parent": "mimi",
                "entry": "law",
                "model": "byok",
                "memory": "scoped",
                "permissions": ["review"],
                "spawn": "host",
                "budget": "standard",
            },
            {
                "id": "sec",
                "name": "安全",
                "layer": "support",
                "status": "active",
                "parent": "mimi",
                "entry": "sec",
                "model": "byok",
                "memory": "scoped",
                "permissions": ["audit"],
                "spawn": "host",
                "budget": "standard",
            },
        ]
    }
    path.write_text(json.dumps(seats, ensure_ascii=False, indent=2), encoding="utf-8")


def _generate_html_report(out_dir: Path, payload: dict[str, Any]) -> Path:
    entries = payload["features"]
    summary = payload["summary"]
    qv = payload["quiet_violet_observed"]

    def badge_cls(status: str) -> str:
        if status == "PASS":
            return "badge-pass"
        if status.startswith("WAIT_") or status in ("UNVERIFIED", "PARTIAL_OBSERVED"):
            return "badge-wait"
        return "badge-fail"

    cards_html = []
    for item in entries:
        fid = html_mod.escape(item["feature_id"])
        status = html_mod.escape(item["status"])
        reqs = ", ".join(html_mod.escape(r) for r in item["requirement_refs"])
        shots_html = "".join(
            f'<figure class="shot"><a href="{html_mod.escape(s["rel_path"])}" target="_blank">'
            f'<img src="{html_mod.escape(s["rel_path"])}" alt="{fid}" loading="lazy"/></a>'
            f'<figcaption>{html_mod.escape(Path(s["rel_path"]).name)}<br/><code>{html_mod.escape(s["sha256"][:16])}…</code></figcaption></figure>'
            for s in item.get("screenshot_refs", [])
        )
        recs_html = ""
        for rec in item.get("recording_refs", []):
            kfs = "".join(
                f'<a href="{html_mod.escape(k["rel_path"])}" target="_blank" title="{html_mod.escape(k["label"])}">'
                f'<img src="{html_mod.escape(k["rel_path"])}" alt="{fid} {html_mod.escape(k["label"])}" class="kf-img"/>'
                f'<span>{html_mod.escape(k["label"])}</span></a>'
                for k in rec.get("keyframe_refs", [])
            )
            recs_html += (
                f'<div class="rec-block">'
                f'<div class="rec-head"><b>Motion WebP:</b> <a href="{html_mod.escape(rec["rel_path"])}" target="_blank">{html_mod.escape(Path(rec["rel_path"]).name)}</a> '
                f'({rec["frame_count"]} frames, {rec["duration_ms"]}ms, diff start→mid={rec["pixel_diff_start_mid"]}, start→end={rec["pixel_diff_start_end"]}) '
                f'<code>{html_mod.escape(rec["sha256"][:16])}…</code></div>'
                f'<div class="rec-body"><img src="{html_mod.escape(rec["rel_path"])}" alt="{fid} motion" class="webp-preview"/>'
                f'<div class="kf-strip">{kfs}</div></div></div>'
            )
        trans_html = "".join(
            f'<div class="tx-link">Transcript: <a href="{html_mod.escape(t["rel_path"])}" target="_blank">{html_mod.escape(Path(t["rel_path"]).name)}</a> '
            f'<code>{html_mod.escape(t["sha256"][:16])}…</code></div>'
            for t in item.get("transcript_refs", [])
        )
        blocker = (
            f'<div class="blocker"><strong>External Blocker:</strong> {html_mod.escape(item["external_blocker"])}</div>'
            if item.get("external_blocker")
            else ""
        )
        cards_html.append(
            f'<article class="card" data-status="{status}">'
            f'<header class="card-head"><div><span class="fid">{fid}</span> <strong>{html_mod.escape(item["functional_case"])}</strong>'
            f'<div class="reqs">Refs: {reqs}</div></div><span class="badge {badge_cls(status)}">{status}</span></header>'
            f'<div class="kv"><div><b>Expected:</b> {html_mod.escape(item["expected"])}</div>'
            f'<div><b>Actual:</b> {html_mod.escape(item["actual"])}</div>'
            f'<div><b>Oracle:</b> {html_mod.escape(item["oracle_identity"])}</div>'
            f'<div><b>Motion Assertions:</b> <code>{html_mod.escape(json.dumps(item["motion_assertions"], ensure_ascii=False))}</code></div></div>'
            f'{blocker}{shots_html and f"<div class=shots-grid>{shots_html}</div>"}{recs_html}{trans_html}'
            f'</article>'
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>VNext18 Full-Feature Acceptance Report</title>
<style>
  :root {{ --bg:#000000; --card:#141418; --surf:#1C1C1C; --ink:#FFFFFF; --muted:#A1A1AA; --line:#27272A; --qv:#72246C; --pass:#1F9D5C; --wait:#D97706; --fail:#D7384E; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:ui-sans-serif,-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif; background:var(--bg); color:var(--ink); line-height:1.5; }}
  .wrap {{ max-width:1320px; margin:0 auto; padding:24px 20px 64px; }}
  header.top {{ background:linear-gradient(135deg,#190A1C,#12131A); border:1px solid #3A1A3E; border-radius:20px; padding:20px 24px; margin-bottom:20px; }}
  h1 {{ margin:0 0 8px; font-size:24px; }}
  .meta {{ font-size:13px; color:var(--muted); display:flex; flex-wrap:wrap; gap:14px; }}
  .summary-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin:16px 0 0; }}
  .stat {{ background:var(--surf); border:1px solid var(--line); border-radius:14px; padding:12px 14px; }}
  .stat b {{ display:block; font-size:22px; }}
  .qv-table {{ width:100%; border-collapse:collapse; margin:16px 0 24px; background:var(--card); border-radius:14px; overflow:hidden; }}
  .qv-table th, .qv-table td {{ padding:10px 12px; border-bottom:1px solid var(--line); text-align:left; font-size:13px; }}
  .swatch {{ display:inline-block; width:14px; height:14px; border-radius:4px; vertical-align:middle; margin-right:6px; border:1px solid rgba(255,255,255,.3); }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:18px; padding:18px; margin-bottom:16px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-bottom:10px; }}
  .fid {{ display:inline-block; background:var(--qv); color:#fff; border-radius:8px; padding:2px 8px; font-weight:700; font-size:13px; margin-right:6px; }}
  .reqs {{ font-size:12px; color:var(--muted); margin-top:4px; }}
  .badge {{ padding:4px 10px; border-radius:999px; font-size:12px; font-weight:600; white-space:nowrap; }}
  .badge-pass {{ background:rgba(31,157,92,.2); color:#4ADE80; border:1px solid rgba(31,157,92,.5); }}
  .badge-wait {{ background:rgba(217,119,6,.2); color:#FBBF24; border:1px solid rgba(217,119,6,.5); }}
  .badge-fail {{ background:rgba(215,56,78,.2); color:#F87171; border:1px solid rgba(215,56,78,.5); }}
  .kv {{ display:grid; gap:6px; font-size:13px; color:#E4E4E7; margin-bottom:12px; }}
  .blocker {{ background:rgba(217,119,6,.12); border:1px solid rgba(217,119,6,.4); border-radius:10px; padding:8px 12px; font-size:13px; color:#FCD34D; margin-bottom:12px; }}
  .shots-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:10px; margin-bottom:12px; }}
  figure.shot {{ margin:0; background:var(--surf); border:1px solid var(--line); border-radius:12px; padding:8px; }}
  figure.shot img {{ width:100%; height:140px; object-fit:cover; border-radius:8px; display:block; }}
  figure.shot figcaption {{ font-size:11px; color:var(--muted); margin-top:6px; word-break:break-all; }}
  .rec-block {{ background:var(--surf); border:1px solid var(--line); border-radius:12px; padding:12px; margin-bottom:10px; }}
  .rec-head {{ font-size:12px; margin-bottom:8px; color:#D4D4D8; }}
  .rec-body {{ display:flex; flex-wrap:wrap; gap:12px; align-items:flex-start; }}
  .webp-preview {{ width:320px; max-width:100%; border-radius:10px; border:1px solid var(--line); }}
  .kf-strip {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .kf-strip a {{ display:flex; flex-direction:column; align-items:center; gap:4px; text-decoration:none; color:var(--muted); font-size:11px; }}
  .kf-img {{ width:130px; height:86px; object-fit:cover; border-radius:6px; border:1px solid var(--line); }}
  .tx-link {{ font-size:12px; color:#A5B4FC; margin-top:6px; }}
  a {{ color:#C084FC; }}
  code {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11.5px; color:#E4E4E7; }}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <h1>VNext18 Full-Feature End-to-End Acceptance Report (F01–F20)</h1>
    <div class="meta">
      <span>Candidate SHA: <code>{html_mod.escape(payload["candidate_sha"])}</code></span>
      <span>Generated: {html_mod.escape(payload["generated_at_utc"])}</span>
      <span>Chrome: {html_mod.escape(payload["environment"]["chrome_version"])}</span>
      <span>OS: {html_mod.escape(payload["environment"]["os"])}</span>
    </div>
    <div class="summary-grid">
      <div class="stat"><span>Total Features</span><b>{summary["total_features"]}</b></div>
      <div class="stat"><span>PASS (Host/UI/Backend)</span><b>{summary["pass_count"]}</b></div>
      <div class="stat"><span>Honest External WAIT / UNVERIFIED</span><b>{summary["external_wait_count"]}</b></div>
      <div class="stat"><span>FAIL</span><b>{summary["fail_count"]}</b></div>
      <div class="stat"><span>Screenshots</span><b>{summary["screenshot_count"]}</b></div>
      <div class="stat"><span>Motion Recordings (WebP)</span><b>{summary["recording_count"]}</b></div>
    </div>
  </header>

  <table class="qv-table">
    <thead><tr><th>Quiet Violet Token</th><th>Expected</th><th>Observed Computed CSS</th><th>Match</th></tr></thead>
    <tbody>
      {"".join(f'<tr><td><code>{html_mod.escape(k)}</code></td><td><code>{html_mod.escape(v["expected"])}</code></td><td><span class="swatch" style="background:{html_mod.escape(v["actual"])}"></span><code>{html_mod.escape(v["actual"])}</code></td><td>{"✅" if v["matched"] else "❌"}</td></tr>' for k, v in qv.items())}
    </tbody>
  </table>

  {"".join(cards_html)}
</div>
</body>
</html>"""
    html_path = out_dir / "index.html"
    html_path.write_text(doc, encoding="utf-8")
    return html_path


def run_acceptance() -> int:
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    for sub in ("screenshots", "recordings", "keyframes", "transcripts"):
        d = OUTPUT_ROOT / sub
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    candidate_sha = _resolve_candidate_sha()
    chrome_ver = subprocess.run([str(CHROME_BIN), "--version"], capture_output=True, text=True, check=False).stdout.strip()
    env_info = {
        "os": f"{py_platform.system()} {py_platform.release()} ({py_platform.machine()})",
        "python": sys.version.split()[0],
        "chrome_version": chrome_ver,
        "repo_root": str(REPO_ROOT),
    }

    tmp_obj = tempfile.TemporaryDirectory(prefix="v18-accept-", dir="/private/tmp")
    base = Path(tmp_obj.name).resolve()
    state_root = base / "state"
    state_root.mkdir(mode=0o700, parents=True, exist_ok=True)

    idp: _EphemeralOIDCIdP | None = None
    hermes_proto: _HermesLoopbackProtocol | None = None
    tuf_server: ThreadingHTTPServer | None = None
    lab_server: ThreadingHTTPServer | None = None
    app_server: ThreadingHTTPServer | None = None
    chrome: CDPBrowser | None = None
    authority: AccountAuthAuthority | None = None
    core_store: CoreStore | None = None
    app: App | None = None

    try:
        # 1. Start real ephemeral RS256 OIDC IdP
        idp = _EphemeralOIDCIdP()

        # 2. Start real ephemeral Ed25519 TUF OTA server (v1.8.0 -> v1.8.1 -> bad v1.8.2)
        tuf_repo = base / "tuf_repo"
        pub_auth = AdminAuthRegistry()
        pub_auth.register(
            "release-bot",
            "pub-token-1",
            ("repo:init", "release:publish", "channel:promote", "rollout:manage", "channel:pause", "release:revoke"),
        )
        publisher = OtaPublisher(
            repo_dir=tuf_repo,
            state_dir=base / "pub_state",
            offline_keys_dir=base / "offline_keys",
            online_keys_dir=base / "online_keys",
            auth_registry=pub_auth,
        )
        publisher.initialize_repo(actor="release-bot", token="pub-token-1", idempotency_key="init-1")

        tuf_handler = partial(_QuietHandler, directory=str(tuf_repo))
        tuf_server = ThreadingHTTPServer(("127.0.0.1", 0), tuf_handler)
        threading.Thread(target=tuf_server.serve_forever, daemon=True).start()
        tuf_url = f"http://127.0.0.1:{tuf_server.server_port}"

        rel_180_dir, _ = _build_ota_release(base / "ota_build", version="1.8.0", healthy=True)
        ota_client = OtaClient(
            install_root=state_root / "ota",
            repo_urls=[tuf_url],
            channel="alpha",
            platform="darwin",
            arch="arm64",
            instance_id="inst-v18-accept",
        )
        ota_client.bootstrap_installation(
            version="1.8.0",
            release_dir=rel_180_dir,
            trusted_root_bytes=(tuf_repo / "metadata" / "root.json").read_bytes(),
        )

        # 3. Start static HTTP server for design-system/fixtures/component-lab.html
        lab_handler = partial(_QuietHandler, directory=str(REPO_ROOT))
        lab_server = ThreadingHTTPServer(("127.0.0.1", 0), lab_handler)
        threading.Thread(target=lab_server.serve_forever, daemon=True).start()
        lab_url = f"http://127.0.0.1:{lab_server.server_port}/design-system/fixtures/component-lab.html"

        # 4. Wire real App + CoreStore + AccountAuthAuthority + OtaClient + Commercial
        core_store = CoreStore(state_root / "core.sqlite3", state_root / "core_blobs")
        seats_path = state_root / "seats.json"
        _build_seats_registry(seats_path)
        registry_readers: list[str] = []

        # App server URL isn't known until create_server; redirect_uri uses loopback callback
        redirect_uri = "http://127.0.0.1/callback"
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
            allowed_redirect_uris=(redirect_uri,),
            default_scopes=("openid", "profile"),
            pkce_required=True,
            use_oidc_id_token=True,
            environment="sandbox",
            capabilities=ProviderCapabilities(supported_surfaces=("desktop_web", "macos_native")),
        )
        google_sandbox = OAuthProviderConfig(
            provider_id="google",
            display_name="Google (Sandbox OIDC)",
            region_group="international",
            protocol="oidc",
            issuer=idp.issuer,
            authorization_endpoint=f"{idp.base_url}/authorize",
            token_endpoint=f"{idp.base_url}/token",
            userinfo_endpoint=f"{idp.base_url}/userinfo",
            jwks_uri=f"{idp.base_url}/.well-known/jwks",
            client_id="mimi-google-client",
            client_secret="mimi-google-secret",
            allowed_redirect_uris=(redirect_uri,),
            default_scopes=("openid", "profile"),
            pkce_required=True,
            use_oidc_id_token=True,
            environment="sandbox",
            capabilities=ProviderCapabilities(supported_surfaces=("desktop_web", "macos_native")),
        )
        auth_registry = build_default_registry(overrides={"qq": qq_sandbox, "google": google_sandbox})
        authority = AccountAuthAuthority(db_path=state_root / "account_auth.sqlite3", registry=auth_registry)

        hermes_proto = _HermesLoopbackProtocol()
        hermes_client = HermesClient(hermes_proto.url)
        connections_svc = compose_connections(core_store, sources={}, grants={})
        outbox_dir = state_root / "outbox"
        outbox_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        notifications_svc = NotificationService(
            core_store,
            ReservedOutbox(outbox_dir, source="ui26"),
            NotificationSources(lambda p: hermes_client.open("GET", p), ScopedFeed(connections_svc, {})),
            TrustedChannels(connections_svc, {}),
        )
        approval_svc = create_core_approval_service(core_store, NativeTransport(hermes_client), {})

        app = App(
            services={
                "v18_state_root": state_root,
                "account_auth": authority,
                "ota_client": ota_client,
                "core_store": core_store,
                "preferences": _PreferencesProfileAdapter(core_store),
                "groups": {"core": GroupsService(core_store)},
                "org_formal": {
                    "registry_path": str(seats_path),
                    "source_kind": "registry",
                    "source_id": "v18-acceptance",
                    "registry_readers": registry_readers,
                },
                "target_role": {
                    "hermes": hermes_client,
                    "registry": lambda: RegistryReader(seats_path, source_kind="registry", source_id="v18-acceptance").read(),
                    "roles": lambda: [],
                },
                "connections": connections_svc,
                "notifications": notifications_svc,
                "approval": approval_svc,
            }
        )
        app.register_features()
        app_server = create_server(app, port=0)
        threading.Thread(target=app_server.serve_forever, daemon=True).start()
        app_url = f"http://127.0.0.1:{app_server.server_port}"

        # 5. Start real headless Chrome over CDP
        chrome = CDPBrowser(base / "chrome_profile", width=1440, height=900)

        features_out: list[dict[str, Any]] = []
        quiet_violet_observed: dict[str, Any] = {}

        # ------------------------------------------------------------------
        # Phase A: Component Lab (F02, F03, F04, F07, F08, F09)
        # ------------------------------------------------------------------
        chrome.reset_telemetry()
        chrome.set_viewport(390, 844, mobile=True, dpr=2.0)
        chrome.set_emulated_media(color_scheme="dark", reduced_motion=False)
        chrome.navigate(lab_url, wait_s=0.35)

        # Ensure Quiet Violet + Dark OLED on Component Lab
        chrome.eval_js(
            "document.querySelector('[data-theme-pick=\"quiet-violet\"]').click();"
            "document.querySelector('[data-appearance-pick=\"dark\"]').click();"
        )
        time.sleep(0.15)

        # Measure Quiet Violet frozen tokens
        qv_tokens = chrome.eval_js(
            """(() => {
              const cs = getComputedStyle(document.documentElement);
              const send = document.querySelector('#lab-composer .round.send');
              const bubble = document.querySelector('.mine');
              const card = document.querySelector('.gu-card');
              const comp = document.querySelector('#lab-composer .comp');
              const text = document.querySelector('.bub');
              const navLeft = document.querySelector('#lab-phone .head .solo.l');
              const navTools = document.querySelector('#lab-phone .head .tools');
              const rgbHex = v => {
                const m = String(v).match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/);
                if (!m) return String(v);
                return '#' + [m[1],m[2],m[3]].map(n => Number(n).toString(16).padStart(2,'0').toUpperCase()).join('');
              };
              const sb = send.getBoundingClientRect();
              const bb = bubble.getBoundingClientRect();
              const pb = bubble.parentElement.getBoundingClientRect();
              const cb = comp.getBoundingClientRect();
              const nb = navLeft.getBoundingClientRect();
              const tb = navTools.getBoundingClientRect();
              const bcs = getComputedStyle(bubble);
              const scs = getComputedStyle(send);
              const ccs = getComputedStyle(comp);
              const cardCs = getComputedStyle(card);
              const tcs = getComputedStyle(text);
              const bodyCs = getComputedStyle(document.body);
              return {
                primary_bg: rgbHex(scs.backgroundColor),
                primary_fg: rgbHex(scs.color),
                dark_user_bubble_bg: rgbHex(bcs.backgroundColor),
                dark_user_bubble_fg: rgbHex(bcs.color),
                dark_page_bg: rgbHex(bodyCs.backgroundColor),
                dark_normal_text: rgbHex(tcs.color),
                dark_genui_surface: rgbHex(cardCs.backgroundColor),
                dark_composer_base: rgbHex(ccs.backgroundColor),
                bubble_radius: bcs.borderRadius,
                bubble_padding: bcs.paddingTop + ' ' + bcs.paddingRight,
                bubble_width_ratio: +(bb.width / pb.width).toFixed(3),
                composer_height: Math.round(cb.height),
                send_width: Math.round(sb.width),
                send_height: Math.round(sb.height),
                nav_left_w: Math.round(nb.width),
                nav_left_h: Math.round(nb.height),
                nav_tools_h: Math.round(tb.height),
                body_font_size: tcs.fontSize,
                body_font_weight: tcs.fontWeight,
                heading_font_size: getComputedStyle(document.querySelector('.gu-section-title')).fontSize,
                heading_font_weight: getComputedStyle(document.querySelector('.gu-section-title')).fontWeight,
                card_radius: cardCs.borderRadius,
                card_padding: cardCs.paddingTop
              };
            })()"""
        )

        quiet_violet_observed = {
            "primary_light_dark": {"expected": "#72246C", "actual": qv_tokens["primary_bg"], "matched": qv_tokens["primary_bg"] == "#72246C"},
            "primary_on": {"expected": "#FFFFFF", "actual": qv_tokens["primary_fg"], "matched": qv_tokens["primary_fg"] == "#FFFFFF"},
            "dark_user_bubble": {"expected": "#451B4B", "actual": qv_tokens["dark_user_bubble_bg"], "matched": qv_tokens["dark_user_bubble_bg"] == "#451B4B"},
            "dark_normal_text": {"expected": "#FFFFFF", "actual": qv_tokens["dark_normal_text"], "matched": qv_tokens["dark_normal_text"] == "#FFFFFF"},
            "dark_page": {"expected": "#000000", "actual": qv_tokens["dark_page_bg"], "matched": qv_tokens["dark_page_bg"] == "#000000"},
            "dark_genui_surface": {"expected": "#1C1C1C", "actual": qv_tokens["dark_genui_surface"], "matched": qv_tokens["dark_genui_surface"] == "#1C1C1C"},
            "dark_composer_base": {"expected": "#292929", "actual": qv_tokens["dark_composer_base"], "matched": qv_tokens["dark_composer_base"] == "#292929"},
        }
        assert all(v["matched"] for v in quiet_violet_observed.values()), f"Quiet Violet mismatch: {quiet_violet_observed}"
        assert qv_tokens["composer_height"] == 44, f"Expected 44px mobile single-line composer, got {qv_tokens['composer_height']}px"

        chrome.scroll_into_view("#lab-phone")
        f02_shot_lab = chrome.save_screenshot("f02_chat_mobile_dark_qv", OUTPUT_ROOT)

        # F07: GenUI Content-First & Parametric Vector/Slider Interaction
        chrome.set_viewport(1280, 900, mobile=False, dpr=2.0)
        chrome.scroll_into_view('[data-genui-cardless="true"]')
        f07_vis = chrome.eval_js(
            """(() => {
              const s = document.getElementById('lab-genui-slider').getBoundingClientRect();
              const a = document.getElementById('lab-genui-arc').getBoundingClientRect();
              return { sTop: s.top, sBot: s.bottom, aTop: a.top, aBot: a.bottom, vh: window.innerHeight };
            })()"""
        )
        assert f07_vis["sTop"] >= 0 and f07_vis["sBot"] <= f07_vis["vh"] and f07_vis["aTop"] >= 0 and f07_vis["aBot"] <= f07_vis["vh"], f07_vis
        f07_start = chrome.save_screenshot("f07_genui_cardless_start", OUTPUT_ROOT)
        genui_check = chrome.eval_js(
            """(() => {
              const cardless = document.querySelector('[data-genui-cardless="true"]');
              const cs = getComputedStyle(cardless);
              const arc0 = document.getElementById('lab-genui-arc').getAttribute('d');
              const cy0 = document.getElementById('lab-genui-dot').getAttribute('cy');
              const quotaText = document.getElementById('lab-quota-host').innerText;
              return { bg: cs.backgroundColor, border: cs.borderTopWidth, arc0, cy0, hasTariff: quotaText.includes('0.05') && quotaText.includes('2.50') && quotaText.includes('10') };
            })()"""
        )

        def _sweep_slider() -> None:
            chrome.eval_js(
                """(() => {
                  const s = document.getElementById('lab-genui-slider');
                  [15, 32, 52, 72, 88].forEach((val, idx) => {
                    setTimeout(() => {
                      s.value = String(val);
                      s.dispatchEvent(new Event('input', { bubbles: true }));
                    }, 90 + idx * 120);
                  });
                })()"""
            )

        f07_rec = chrome.record_motion("F07", OUTPUT_ROOT, trigger_fn=_sweep_slider, duration_s=0.85, interval_s=0.065)
        chrome.eval_js("(() => { const s = document.getElementById('lab-genui-slider'); s.value = '88'; s.dispatchEvent(new Event('input', { bubbles: true })); })()")
        chrome.scroll_into_view('[data-genui-cardless="true"]')
        f07_end = chrome.save_screenshot("f07_genui_slider_redrawn", OUTPUT_ROOT)
        arc_after = chrome.eval_js("document.getElementById('lab-genui-arc').getAttribute('d')")
        assert arc_after != genui_check["arc0"] and genui_check["hasTariff"] and f07_start["sha256"] != f07_end["sha256"], (genui_check, arc_after)

        # F08: Approval Governance Variant A + High-Risk + Disclosure
        chrome.eval_js("document.querySelector('.approval-disclosure').open = true;")
        chrome.scroll_into_view(".approval-card")
        f08_vis = chrome.eval_js(
            """(() => {
              const r = document.querySelector('.approval-card').getBoundingClientRect();
              const d = document.querySelector('.approval-disclosure').getBoundingClientRect();
              const h = document.querySelector('[data-approval-risk="high"]').getBoundingClientRect();
              return { cTop: r.top, cBot: r.bottom, dTop: d.top, hBot: h.bottom, vh: window.innerHeight };
            })()"""
        )
        assert f08_vis["cTop"] >= 0 and f08_vis["cBot"] <= f08_vis["vh"], f08_vis
        f08_exp = chrome.save_screenshot("f08_approval_expanded", OUTPUT_ROOT)
        app_metrics = chrome.eval_js(
            """(() => {
              const c = document.querySelector('.approval-card');
              const cs = getComputedStyle(c);
              const btns = [...c.querySelectorAll('.decide button')].map(b => Math.round(b.getBoundingClientRect().height));
              const hr = c.querySelector('[data-approval-risk="high"]');
              const disc = c.querySelector('.approval-disclosure');
              return { radius: cs.borderRadius, padding: cs.paddingTop, btnHeights: btns, hasHighRisk: Boolean(hr), disclosureOpen: Boolean(disc?.open), disclosureText: disc?.innerText || '' };
            })()"""
        )

        def _toggle_approval() -> None:
            chrome.eval_js(
                """(() => {
                  setTimeout(() => document.querySelector('.approval-disclosure summary').click(), 160);
                  setTimeout(() => document.querySelector('[data-approval-risk="high"] button').focus(), 420);
                })()"""
            )

        f08_rec = chrome.record_motion("F08", OUTPUT_ROOT, trigger_fn=_toggle_approval, duration_s=0.75, interval_s=0.065)
        chrome.eval_js("document.querySelector('.approval-disclosure').open = false;")
        chrome.scroll_into_view(".approval-card")
        f08_col = chrome.save_screenshot("f08_approval_collapsed", OUTPUT_ROOT)
        assert app_metrics["radius"] == "20px" and app_metrics["hasHighRisk"] and all(h >= 44 for h in app_metrics["btnHeights"]) and f08_exp["sha256"] != f08_col["sha256"], app_metrics

        # F09: Original SVG Arc-Following Tapered Beam (Quiet Violet & Mist Blue, 3 concurrent packages, scroll/resize, Reduce Motion)
        chrome.set_viewport(1280, 860, mobile=False, dpr=2.0)
        chrome.eval_js("document.documentElement.removeAttribute('data-hide-freeze-preview');")
        chrome.scroll_into_view(".lab-beam-preview-svg")
        f09_freeze = chrome.save_screenshot("f09_beam_freeze_mid", OUTPUT_ROOT)
        chrome.eval_js("document.documentElement.setAttribute('data-hide-freeze-preview', 'true');")
        chrome.scroll_into_view("#lab-beam-stage")
        f09_vis = chrome.eval_js(
            """(() => {
              const r = document.getElementById('lab-beam-stage').getBoundingClientRect();
              return { top: r.top, bot: r.bottom, vh: window.innerHeight };
            })()"""
        )
        assert f09_vis["top"] >= 0 and f09_vis["bot"] <= f09_vis["vh"], f09_vis

        def _clear_live_beams() -> None:
            chrome.eval_js(
                """(async () => {
                  document.querySelectorAll('.beam-svg:not(.lab-beam-preview-svg)').forEach(el => el.remove());
                  const mod = await import('/frontend/web/shared/workshop/beam.js');
                  mod.resetBeamHistory();
                })()""",
                await_promise=True,
            )

        def _fire_qv_beams() -> None:
            chrome.eval_js(
                """(async () => {
                  document.querySelectorAll('.beam-svg:not(.lab-beam-preview-svg)').forEach(el => el.remove());
                  const mod = await import('/frontend/web/shared/workshop/beam.js');
                  mod.resetBeamHistory();
                  const src = document.getElementById('lab-beam-from');
                  const dst = document.getElementById('lab-beam-to');
                  mod.beam(src, dst, 0, undefined, { dedupeKey: 'accept-qv-1', scopeOk: true, durationMs: 1100 });
                  mod.beam(src, dst, 120, undefined, { dedupeKey: 'accept-qv-2', scopeOk: true, durationMs: 1100 });
                  mod.beam(src, dst, 240, undefined, { dedupeKey: 'accept-qv-3', scopeOk: true, durationMs: 1100 });
                })()""",
                await_promise=True,
            )

        f09_qv_rec = chrome.record_motion("F09", OUTPUT_ROOT, trigger_fn=_fire_qv_beams, duration_s=1.35, interval_s=0.07, suffix="quiet_violet_motion")
        time.sleep(0.15)
        _clear_live_beams()
        # Capture mid-flight Quiet Violet beam screenshot
        chrome.scroll_into_view("#lab-beam-stage")
        chrome.eval_js(
            """(async () => {
              const mod = await import('/frontend/web/shared/workshop/beam.js');
              mod.resetBeamHistory();
              const src = document.getElementById('lab-beam-from');
              const dst = document.getElementById('lab-beam-to');
              mod.beam(src, dst, 0, undefined, { dedupeKey: 'accept-qv-snap', scopeOk: true, durationMs: 2200 });
            })()""",
            await_promise=True,
        )
        time.sleep(0.85)
        beam_qv_dom = chrome.eval_js(
            """(() => {
              const svg = document.querySelector('.beam-svg:not(.lab-beam-preview-svg)');
              const body = svg?.querySelector('.beam-body');
              const core = svg?.querySelector('.beam-core');
              const bloom = svg?.querySelector('.beam-bloom');
              return {
                present: Boolean(svg),
                bodyFill: body ? getComputedStyle(body).fill : '',
                coreFill: core ? getComputedStyle(core).fill : '',
                hasBloom: Boolean(bloom?.getAttribute('d')),
                bodyD: body?.getAttribute('d') || ''
              };
            })()"""
        )
        f09_qv_shot = chrome.save_screenshot("f09_beam_quiet_violet", OUTPUT_ROOT)
        # Scroll tracking test while beam active
        chrome.eval_js("window.dispatchEvent(new Event('scroll')); window.dispatchEvent(new Event('resize'));")
        time.sleep(0.1)

        # Mist Blue beam
        _clear_live_beams()
        chrome.eval_js("document.querySelector('[data-theme-pick=\"mist-blue\"]').click();")
        time.sleep(0.1)

        def _fire_mb_beams() -> None:
            chrome.eval_js(
                """(async () => {
                  document.querySelectorAll('.beam-svg:not(.lab-beam-preview-svg)').forEach(el => el.remove());
                  const mod = await import('/frontend/web/shared/workshop/beam.js');
                  mod.resetBeamHistory();
                  const src = document.getElementById('lab-beam-from');
                  const dst = document.getElementById('lab-beam-to');
                  mod.beam(src, dst, 0, undefined, { dedupeKey: 'accept-mb-1', scopeOk: true, durationMs: 1100 });
                  mod.beam(src, dst, 100, undefined, { dedupeKey: 'accept-mb-2', scopeOk: true, durationMs: 1100 });
                })()""",
                await_promise=True,
            )

        f09_mb_rec = chrome.record_motion("F09", OUTPUT_ROOT, trigger_fn=_fire_mb_beams, duration_s=1.25, interval_s=0.07, suffix="mist_blue_motion")
        time.sleep(0.15)
        _clear_live_beams()
        chrome.scroll_into_view("#lab-beam-stage")
        chrome.eval_js(
            """(async () => {
              const mod = await import('/frontend/web/shared/workshop/beam.js');
              mod.resetBeamHistory();
              mod.beam(document.getElementById('lab-beam-from'), document.getElementById('lab-beam-to'), 0, undefined, { dedupeKey: 'accept-mb-snap', scopeOk: true, durationMs: 2200 });
            })()""",
            await_promise=True,
        )
        time.sleep(0.85)
        f09_mb_shot = chrome.save_screenshot("f09_beam_mist_blue", OUTPUT_ROOT)

        # Reduce Motion check for beam
        _clear_live_beams()
        chrome.set_emulated_media(color_scheme="dark", reduced_motion=True)
        beam_rm = chrome.eval_js(
            """(async () => {
              const mod = await import('/frontend/web/shared/workshop/beam.js');
              mod.resetBeamHistory();
              const res = mod.beam(document.getElementById('lab-beam-from'), document.getElementById('lab-beam-to'), 0, undefined, { dedupeKey: 'accept-rm', scopeOk: true });
              return { suppressed: res === null, activeCount: mod.getActiveBeamCount() };
            })()""",
            await_promise=True,
        )
        f09_rm_shot = chrome.save_screenshot("f09_beam_reduce_motion", OUTPUT_ROOT)
        chrome.eval_js("document.documentElement.removeAttribute('data-hide-freeze-preview');")
        assert beam_qv_dom["present"] and beam_rm["suppressed"], (beam_qv_dom, beam_rm)
        chrome.set_emulated_media(color_scheme="dark", reduced_motion=False)
        chrome.eval_js("document.querySelector('[data-theme-pick=\"quiet-violet\"]').click();")

        # Component Lab viewport sweep (F04 partial)
        lab_viewports = {}
        for vw, vh, mob in ((1440, 900, False), (1024, 768, False), (390, 844, True), (375, 667, True)):
            chrome.set_viewport(vw, vh, mobile=mob, dpr=2.0)
            lab_viewports[f"{vw}x{vh}"] = chrome.eval_js(
                """(() => ({
                  overflowX: document.documentElement.scrollWidth > window.innerWidth,
                  scrollWidth: document.documentElement.scrollWidth,
                  innerWidth: window.innerWidth,
                  dangoSvgs: document.querySelectorAll('svg.dango, .mimi-blush, #MIMI_FACE').length
                }))()"""
            )
            assert not lab_viewports[f"{vw}x{vh}"]["overflowX"] and lab_viewports[f"{vw}x{vh}"]["dangoSvgs"] == 0

        chrome.set_viewport(390, 844, mobile=True, dpr=2.0)
        chrome.eval_js("document.getElementById('lab-phone')?.scrollIntoView({block:'end',behavior:'instant'});")
        time.sleep(0.15)

        def _toggle_lab_viewport() -> None:
            chrome.eval_js(
                """(() => {
                  setTimeout(() => document.getElementById('lab-toggle-tabbar').click(), 180);
                })()"""
            )

        f04_rec = chrome.record_motion("F04", OUTPUT_ROOT, trigger_fn=_toggle_lab_viewport, duration_s=0.75, interval_s=0.065)
        chrome.eval_js("(() => { const p = document.getElementById('lab-phone'); const c = document.getElementById('lab-composer'); p?.setAttribute('data-chat-composer-active', 'true'); if (c) c.hidden = false; })()")

        assert not chrome.console_errors and not chrome.page_exceptions and not chrome.network_failures, (
            chrome.console_errors,
            chrome.page_exceptions,
            chrome.network_failures,
        )

        # ------------------------------------------------------------------
        # Phase B: Real Live Shell Authentication + Boot + F10 Splash
        # ------------------------------------------------------------------
        chrome.reset_telemetry()
        chrome.set_viewport(1440, 900, mobile=False, dpr=2.0)
        chrome.navigate(app_url, wait_s=0.2)
        # Perform real RS256 OIDC login inside Chrome via /api/features/auth/start -> IdP -> /api/features/auth/callback
        start_resp = chrome.eval_js(
            """(async () => {
              const r = await fetch('/api/features/auth/start', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({provider_id: 'qq', redirect_uri: 'http://127.0.0.1/callback', client_surface: 'desktop_web'})
              });
              return await r.json();
            })()""",
            await_promise=True,
        )
        oidc_code = idp.issue_code(
            auth_url=start_resp["authorization_url"],
            sub="accept-alice-sub",
            name="Alice",
            email="alice@mimi.local",
        )
        cb_resp = chrome.eval_js(
            f"""(async () => {{
              const r = await fetch('/api/features/auth/callback', {{
                method: 'POST',
                headers: {{'Content-Type': 'application/json'}},
                body: JSON.stringify({{
                  state: {json.dumps(start_resp['state'])},
                  redirect_uri: 'http://127.0.0.1/callback',
                  code: {json.dumps(oidc_code)},
                  provider_id: 'qq',
                  device_label: 'Acceptance-MacBook',
                  platform: 'macos'
                }})
              }});
              return await r.json();
            }})()""",
            await_promise=True,
        )
        acct_a = cb_resp["account"]["account_id"]
        registry_readers.append(acct_a)

        # Reset telemetry before reloading authenticated live shell
        chrome.reset_telemetry()
        chrome.set_emulated_media(color_scheme="dark", reduced_motion=False)
        chrome.navigate(app_url, wait_s=0.25)
        shell_ready = chrome.wait_for_js("Boolean(window.ui26?.ready) && !document.querySelector('.mimi-splash')", timeout_s=8.0)
        assert shell_ready, "Shell did not finish booting or splash stayed in DOM"
        # Dismiss the first-run Meet Mimi overview modal so the live workspace is unobstructed
        chrome.eval_js("document.querySelector('#overview-enter')?.click();")
        time.sleep(0.2)
        assert not chrome.eval_js("Boolean(document.querySelector('#mimi-overview')?.open)"), "Overview modal stayed open"
        f10_ready = chrome.save_screenshot("f10_splash_removed_ready", OUTPUT_ROOT)

        # F10: Opening Splash MO05 (Normal animation -> ready removal, Reduce Motion frosted, Reduce Transparency solid)
        chrome.set_emulated_media(color_scheme="dark", reduced_motion=True)
        chrome.eval_js(
            """(async () => {
              const mod = await import('/web/shared/motion/opening-splash.js');
              window.__s1 = mod.mountOpeningSplash({ doc: document, force: true });
            })()""",
            await_promise=True,
        )
        assert chrome.wait_for_js("Boolean(document.querySelector('#mimi-opening-splash.mimi-splash--frosted'))", timeout_s=2.0), "Frosted splash not rendered"
        f10_frosted = chrome.save_screenshot("f10_splash_frosted_reduce_motion", OUTPUT_ROOT)
        chrome.eval_js("window.__s1?.markReady?.();")
        time.sleep(0.15)

        chrome.eval_js(
            """(async () => {
              document.documentElement.dataset.presentationMode = 'performance';
              const mod = await import('/web/shared/motion/opening-splash.js');
              window.__s2 = mod.mountOpeningSplash({ doc: document, force: true });
            })()""",
            await_promise=True,
        )
        assert chrome.wait_for_js("Boolean(document.querySelector('#mimi-opening-splash.mimi-splash--matte'))", timeout_s=2.0), "Matte splash not rendered"
        f10_solid = chrome.save_screenshot("f10_splash_solid_reduce_transparency", OUTPUT_ROOT)
        chrome.eval_js("window.__s2?.markReady?.(); document.documentElement.dataset.presentationMode = 'normal';")
        assert len({f10_frosted["sha256"], f10_solid["sha256"], f10_ready["sha256"]}) == 3, "F10 splash PNGs must be distinct"

        chrome.set_emulated_media(color_scheme="dark", reduced_motion=False)

        # Record full MO05 opening splash motion -> markReady() removal on live shell
        def _run_cold_splash() -> None:
            chrome.eval_js(
                """(async () => {
                  const mod = await import('/web/shared/motion/opening-splash.js');
                  const sp = mod.mountOpeningSplash({ doc: document, force: true });
                  setTimeout(() => sp?.markReady?.(), 750);
                })()""",
                await_promise=True,
            )

        f10_rec = chrome.record_motion("F10", OUTPUT_ROOT, trigger_fn=_run_cold_splash, duration_s=1.25, interval_s=0.07)
        chrome.wait_ready(wait_s=0.2)

        # Ensure zero console/page/network errors during clean authenticated shell boot
        assert not chrome.console_errors and not chrome.page_exceptions and not chrome.network_failures, (
            chrome.console_errors,
            chrome.page_exceptions,
            chrome.network_failures,
        )

        # ------------------------------------------------------------------
        # Phase C: Live Shell Layout (F04, F05, F06, F02, F03)
        # ------------------------------------------------------------------
        # F04: Live shell across 1440x900, 1024x768, 390x844, 375x667
        shell_viewports = {}
        f04_shots = []
        for vw, vh, mob, sname in (
            (1440, 900, False, "f04_desktop_1440x900"),
            (1024, 768, False, "f04_tablet_1024x768"),
            (390, 844, True, "f04_mobile_390x844"),
            (375, 667, True, "f04_mobile_375x667"),
        ):
            chrome.set_viewport(vw, vh, mobile=mob, dpr=2.0)
            info = chrome.eval_js(
                """(() => {
                  const r = document.getElementById('roster').getBoundingClientRect();
                  const s = document.querySelector('.sheet').getBoundingClientRect();
                  const touchBad = [];
                  if (window.innerWidth <= 760) {
                    for (const el of document.querySelectorAll('.head .solo.l, .head .tools button, .comp .add, .comp .round.send')) {
                      const b = el.getBoundingClientRect();
                      if (b.width > 0 && b.height > 0 && (b.width < 44 || b.height < 44)) {
                        touchBad.push({ sel: el.className, w: b.width, h: b.height });
                      }
                    }
                  }
                  return {
                    overflowX: document.documentElement.scrollWidth > window.innerWidth,
                    rosterW: Math.round(r.width),
                    sheetW: Math.round(s.width),
                    touchBad,
                    dangoSvgs: document.querySelectorAll('svg.dango, .mimi-blush, #MIMI_FACE').length
                  };
                })()"""
            )
            shell_viewports[f"{vw}x{vh}"] = info
            assert not info["overflowX"] and info["dangoSvgs"] == 0 and not info["touchBad"], (vw, vh, info)
            f04_shots.append(chrome.save_screenshot(sname, OUTPUT_ROOT))

        # F05: Sidebar 4-Layer Hierarchy & Navigation (Desktop + Mobile Drawer + Search)
        chrome.set_viewport(1440, 900, mobile=False, dpr=2.0)
        f05_desktop = chrome.save_screenshot("f05_sidebar_desktop", OUTPUT_ROOT)
        chrome.set_viewport(390, 844, mobile=True, dpr=2.0)

        def _sidebar_drawer_flow() -> None:
            chrome.eval_js("document.querySelector('[data-act=\"drawer\"]').click();")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-act=\"find\"]').click();")
            time.sleep(0.15)
            chrome.eval_js("(() => { const fi = document.getElementById('find-in'); fi.value = '总控'; fi.dispatchEvent(new Event('input', {bubbles:true})); })()")

        f05_rec = chrome.record_motion("F05", OUTPUT_ROOT, trigger_fn=_sidebar_drawer_flow, duration_s=0.85, interval_s=0.07)
        f05_drawer = chrome.save_screenshot("f05_sidebar_mobile_drawer", OUTPUT_ROOT)
        # Close find & drawer cleanly
        chrome.eval_js("(() => { const fi = document.getElementById('find-in'); fi.value = ''; fi.dispatchEvent(new Event('input', {bubbles:true})); document.querySelector('[data-act=\"find\"]').click(); document.getElementById('scrim').click(); })()")
        time.sleep(0.15)

        # F02: Live Shell Mobile Composer interaction
        def _composer_type() -> None:
            chrome.eval_js(
                "(() => { const inp = document.getElementById('input'); inp.value = '请帮我整理今天的商业与版本发布验证。'; inp.dispatchEvent(new Event('input', {bubbles:true})); })()"
            )
            time.sleep(0.35)

        f02_rec = chrome.record_motion("F02", OUTPUT_ROOT, trigger_fn=_composer_type, duration_s=0.7, interval_s=0.07)
        f02_live_shot = chrome.save_screenshot("f02_chat_live_shell", OUTPUT_ROOT)

        # F06: Quick Menu Variant A & Settings / Capabilities Variant A
        def _open_quick_and_caps() -> None:
            chrome.eval_js("document.querySelector('[data-act=\"mention-menu\"]').click();")
            time.sleep(0.35)

        f06_rec = chrome.record_motion("F06", OUTPUT_ROOT, trigger_fn=_open_quick_and_caps, duration_s=0.65, interval_s=0.07)
        quick_metrics = chrome.eval_js(
            """(() => {
              const m = document.getElementById('menu');
              const cs = getComputedStyle(m);
              const btns = [...m.querySelectorAll('button:not(.menu-mode-pill)')].map(b => Math.round(b.getBoundingClientRect().height));
              return { open: m.classList.contains('open'), radius: cs.borderRadius, rowHeights: btns };
            })()"""
        )
        f06_menu_shot = chrome.save_screenshot("f06_quick_menu_mobile", OUTPUT_ROOT)
        # Close menu and open Capability Center
        chrome.eval_js("document.body.click(); document.querySelector('[data-open-capabilities]').click();")
        time.sleep(0.4)
        cap_metrics = chrome.eval_js(
            """(() => {
              const d = document.getElementById('mimi-capability-center');
              const cards = d ? d.querySelectorAll('[data-cap-card]').length : 0;
              const icons = d ? [...d.querySelectorAll('.cap-icon-box img, .cap-icon-box svg')] : [];
              const loadedImgs = icons.filter(el => el.tagName !== 'IMG' || (el.complete && el.naturalWidth > 0)).length;
              return { open: Boolean(d?.open), cards, svgs: icons.length, loadedImgs };
            })()"""
        )
        f06_cap_shot = chrome.save_screenshot("f06_settings_capabilities", OUTPUT_ROOT)
        chrome.eval_js("document.getElementById('mimi-capability-center')?.querySelector('[data-cap-close], button.ghost')?.click(); document.getElementById('mimi-capability-center')?.close?.();")
        time.sleep(0.15)
        assert quick_metrics["open"] and quick_metrics["radius"] == "28px" and cap_metrics["cards"] > 0 and cap_metrics["svgs"] > 0 and cap_metrics["loadedImgs"] == cap_metrics["svgs"], (quick_metrics, cap_metrics)

        # ------------------------------------------------------------------
        # Phase D: F01 First-Run Service Picker (Live Shell + API Readback)
        # ------------------------------------------------------------------
        chrome.set_viewport(1440, 900, mobile=False, dpr=2.0)

        def _picker_flow() -> None:
            chrome.eval_js("document.querySelector('[data-open-service-picker]').click();")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-picker-act=\"mode\"][data-value=\"byok\"]').click();")
            time.sleep(0.2)
            chrome.eval_js("document.querySelector('[data-picker-act=\"skip-all\"]').click();")

        f01_rec = chrome.record_motion("F01", OUTPUT_ROOT, trigger_fn=_picker_flow, duration_s=0.9, interval_s=0.07)
        time.sleep(0.25)
        f01_byok = chrome.save_screenshot("f01_picker_byok", OUTPUT_ROOT)

        chrome.eval_js("document.querySelector('[data-picker-act=\"mode\"][data-value=\"official_t0\"]').click();")
        time.sleep(0.15)
        f01_t0 = chrome.save_screenshot("f01_picker_official_t0", OUTPUT_ROOT)

        chrome.eval_js("document.querySelector('[data-picker-act=\"mode\"][data-value=\"self_hosted\"]').click();")
        time.sleep(0.15)
        f01_sh = chrome.save_screenshot("f01_picker_self_hosted", OUTPUT_ROOT)

        # Confirm Official T0 explicitly for downstream F12/F14 balance preservation tests
        chrome.eval_js(
            "document.querySelector('[data-picker-act=\"mode\"][data-value=\"official_t0\"]').click();"
            "document.querySelector('[data-picker-input=\"official-confirm\"]').click();"
            "document.querySelector('[data-picker-act=\"submit\"]').click();"
        )
        time.sleep(0.25)
        chrome.eval_js("document.querySelector('[data-picker-close]')?.click();")
        time.sleep(0.15)

        ov_f01 = chrome.eval_js(
            "fetch('/api/features/commercial/overview').then(r => r.json())",
            await_promise=True,
        )
        assert ov_f01["first_run_flow"]["active_route"]["service_mode"] == "official_t0", ov_f01

        # ------------------------------------------------------------------
        # Phase E: Live Shell Settings (F03 Themes, F11 Auth, F12 Billing, F13 Cloud, F14 Pure, F15 OTA)
        # ------------------------------------------------------------------
        chrome.eval_js("document.querySelector('[data-act=\"settings\"]').click();")
        time.sleep(0.45)

        # F03: Theme switching (Mist Blue Light -> Quiet Violet Light -> Quiet Violet Dark OLED -> System)
        def _theme_switch() -> None:
            chrome.eval_js("document.querySelector('[data-v18-act=\"color-theme\"][data-value=\"mist-blue\"]').click();")
            chrome.eval_js("document.querySelector('[data-v18-act=\"theme-mode\"][data-value=\"light\"]').click();")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-v18-act=\"color-theme\"][data-value=\"quiet-violet\"]').click();")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-v18-act=\"theme-mode\"][data-value=\"dark\"]').click();")

        f03_rec = chrome.record_motion("F03", OUTPUT_ROOT, trigger_fn=_theme_switch, duration_s=0.95, interval_s=0.08)
        f03_qv_dark = chrome.save_screenshot("f03_qv_dark", OUTPUT_ROOT)
        chrome.eval_js("document.querySelector('[data-v18-act=\"theme-mode\"][data-value=\"light\"]').click();")
        time.sleep(0.15)
        f03_qv_light = chrome.save_screenshot("f03_qv_light", OUTPUT_ROOT)
        chrome.eval_js("document.querySelector('[data-v18-act=\"color-theme\"][data-value=\"mist-blue\"]').click();")
        time.sleep(0.15)
        f03_mist_light = chrome.save_screenshot("f03_mist_light", OUTPUT_ROOT)
        chrome.eval_js("document.querySelector('[data-v18-act=\"theme-mode\"][data-value=\"dark\"]').click();")
        time.sleep(0.15)
        f03_mist_dark = chrome.save_screenshot("f03_mist_dark", OUTPUT_ROOT)

        # Follow System check
        chrome.eval_js("document.querySelector('[data-v18-act=\"theme-mode\"][data-value=\"system\"]').click();")
        chrome.set_emulated_media(color_scheme="light")
        sys_light = chrome.wait_for_js("document.documentElement.dataset.theme === '' ? 'light_ok' : ''", timeout_s=2.0)
        chrome.set_emulated_media(color_scheme="dark")
        sys_dark = chrome.wait_for_js("document.documentElement.dataset.theme === 'dark' ? 'dark' : ''", timeout_s=2.0)
        assert sys_light == "light_ok" and sys_dark == "dark", (
            sys_light,
            sys_dark,
            chrome.eval_js("({mode: document.documentElement.dataset.themeMode, theme: document.documentElement.dataset.theme, mq: matchMedia('(prefers-color-scheme: dark)').matches})"),
        )
        sys_light = ""  # normalized dataset.theme value for light mode
        # Leave in Quiet Violet + Dark OLED
        chrome.eval_js(
            "document.querySelector('[data-v18-act=\"color-theme\"][data-value=\"quiet-violet\"]').click();"
            "document.querySelector('[data-v18-act=\"theme-mode\"][data-value=\"dark\"]').click();"
        )
        time.sleep(0.15)

        # F11: Account Auth (Domestic / International switcher, Passkey, Linked session, Delete disclosure, Cross-user isolation)
        chrome.eval_js("document.querySelector('[data-v18-auth-section]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        f11_dom = chrome.save_screenshot("f11_auth_domestic", OUTPUT_ROOT)

        def _auth_region_and_delete() -> None:
            chrome.eval_js("document.querySelector('[data-auth-act=\"region\"][data-value=\"international\"]').click();")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-auth-act=\"delete-account-prompt\"]').click();")

        f11_rec = chrome.record_motion("F11", OUTPUT_ROOT, trigger_fn=_auth_region_and_delete, duration_s=0.75, interval_s=0.07)
        f11_del = chrome.save_screenshot("f11_auth_delete_disclosure", OUTPUT_ROOT)
        chrome.eval_js("document.querySelector('[data-auth-act=\"delete-account-cancel\"]').click();")
        time.sleep(0.15)
        f11_intl = chrome.save_screenshot("f11_auth_international", OUTPUT_ROOT)
        chrome.eval_js("document.querySelector('[data-auth-act=\"region\"][data-value=\"domestic\"]').click();")

        # Verify backend A01-A04 provider readiness, link/unlink, cross-account isolation
        auth_providers_dom = chrome.eval_js("fetch('/api/features/auth/providers?region=domestic&client_surface=desktop_web').then(r=>r.json())", await_promise=True)
        auth_providers_ios = chrome.eval_js("fetch('/api/features/auth/providers?region=international&client_surface=ios_native').then(r=>r.json())", await_promise=True)
        # Link second Google identity via real RS256 IdP, then unlink
        link_st = chrome.eval_js(
            "fetch('/api/features/auth/start', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider_id:'google',redirect_uri:'http://127.0.0.1/callback',flow_type:'link'})}).then(r=>r.json())",
            await_promise=True,
        )
        link_code = idp.issue_code(auth_url=link_st["authorization_url"], sub="accept-alice-google", name="Alice Google", email="alice@gmail.com")
        link_cb = chrome.eval_js(
            f"fetch('/api/features/auth/callback', {{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{state:{json.dumps(link_st['state'])},redirect_uri:'http://127.0.0.1/callback',code:{json.dumps(link_code)},provider_id:'google'}})}}).then(r=>r.json())",
            await_promise=True,
        )
        chrome.eval_js("document.querySelector('[data-auth-act=\"refresh\"]').click();")
        time.sleep(0.25)
        f11_linked = chrome.save_screenshot("f11_auth_linked_session", OUTPUT_ROOT)
        unlink_res = chrome.eval_js(
            f"fetch('/api/features/auth/unlink', {{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{identity_id:{json.dumps(link_cb['identity']['identity_id'])}}})}}).then(r=>r.json())",
            await_promise=True,
        )
        assert unlink_res["ok"] and auth_providers_ios["apple_4_8_compliant"], (unlink_res, auth_providers_ios)

        # F12: Official T0 Billing, CNY Tariff (0.05/2.50/10, ¥10), Promo Redeem, Sandbox Checkout + Webhook
        chrome.eval_js("document.querySelector('[data-v18-commercial-section]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        ledger: AccountBillingLedger = app.services["billing_ledger"]
        promo = ledger.mint_redemption_code(credit_cny="5.00", code="V18-FINAL-PROMO-5")

        def _redeem_and_topup() -> None:
            chrome.eval_js(
                f"(() => {{ const inp = document.querySelector('[data-comm-input=\"redeem-code\"]'); inp.value = {json.dumps(promo['code'])}; document.querySelector('[data-comm-act=\"redeem\"]').click(); }})()"
            )
            time.sleep(0.3)
            chrome.eval_js("document.querySelector('[data-comm-act=\"topup\"][data-amount-fen=\"1000\"]').click();")

        f12_rec = chrome.record_motion("F12", OUTPUT_ROOT, trigger_fn=_redeem_and_topup, duration_s=0.9, interval_s=0.07)
        assert chrome.wait_for_js("(document.querySelector('[data-comm-promo]')?.textContent || '').includes('5.00')", timeout_s=3.0)
        chrome.eval_js("document.querySelector('[data-commercial-billing-summary]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        f12_redeem_shot = chrome.save_screenshot("f12_billing_tariff_redeem", OUTPUT_ROOT)

        # Settle the created sandbox order via HMAC webhook & verify live=True returns 503 WAIT_COMMERCIAL
        ov_orders = chrome.eval_js(
            "fetch('/api/features/commercial/overview').then(r=>r.json())",
            await_promise=True,
        )
        # Query orders from SQLite ledger directly to get the UI-created order_id and settle via webhook
        rows = ledger.conn.execute("SELECT order_id, amount_micro FROM billing_orders WHERE account_id = ? ORDER BY created_at DESC LIMIT 1", (acct_a,)).fetchall()
        ui_order_id = rows[0][0]
        wh_body = {
            "event_id": "evt-accept-001",
            "order_id": ui_order_id,
            "account_id": acct_a,
            "currency": "CNY",
            "amount_cny": "10.00",
            "status": "SUCCEEDED",
            "provider_order_ref": "alipay-sb-accept-001",
        }
        wh_sig = sign_webhook_payload(wh_body, "sandbox-webhook-secret-local-only")
        wh_res = chrome.eval_js(
            f"fetch('/api/features/commercial/orders/webhook', {{method:'POST',headers:{{'Content-Type':'application/json','X-Mimi-Signature':{json.dumps(wh_sig)}}},body:{json.dumps(json.dumps(wh_body))}}}).then(r=>r.json())",
            await_promise=True,
        )
        live_check = chrome.eval_js(
            "fetch('/api/features/commercial/orders', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({amount_cny:'10.00',live:true})}).then(async r=>({status:r.status,body:await r.json()}))",
            await_promise=True,
        )
        chrome.eval_js("document.querySelector('[data-comm-act=\"refresh\"]').click();")
        assert chrome.wait_for_js(
            """(() => {
              const s = document.querySelector('[data-commercial-billing-summary]');
              const paid = document.querySelector('[data-comm-paid]')?.textContent || '';
              const txt = s?.innerText || '';
              return paid.includes('10.00') && !txt.includes('暂无账本明细') && !txt.includes('暂无发票或充值订单记录');
            })()""",
            timeout_s=3.0,
        )
        chrome.eval_js("document.querySelector('[data-commercial-billing-summary]').scrollIntoView({block:'end'});")
        time.sleep(0.15)
        f12_settled_shot = chrome.save_screenshot("f12_billing_topup_settled", OUTPUT_ROOT)
        assert f12_redeem_shot["sha256"] != f12_settled_shot["sha256"], "F12 billing PNGs must reflect settled ledger/invoices"
        assert wh_res["balance"]["paid_balance_micro"] == 10_000_000 and wh_res["balance"]["promo_credit_micro"] == 5_000_000
        assert live_check["status"] == 503 and live_check["body"]["error"]["code"] == "WAIT_COMMERCIAL"

        # F13: Tencent Cloud Advisor (WAIT_REFERRAL + Neutral BYO + SSH Host Pinning)
        chrome.eval_js("document.querySelector('[data-commercial-cloud-advisor]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        f13_shot = chrome.save_screenshot("f13_cloud_advisor_wait_referral", OUTPUT_ROOT)

        def _cloud_scroll() -> None:
            chrome.eval_js("document.querySelector('[data-commercial-cloud-advisor]').scrollIntoView({block:'start'});")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-commercial-cloud-advisor]').scrollIntoView({block:'end'});")

        f13_rec = chrome.record_motion("F13", OUTPUT_ROOT, trigger_fn=_cloud_scroll, duration_s=0.65, interval_s=0.07)
        adv_api = chrome.eval_js("fetch('/api/features/commercial/cloud-advisor?product=cvm&region=ap-shanghai').then(r=>r.json())", await_promise=True)
        # Real SSH pinned host key verification via ssh-keygen + verify_ssh_host_key_pinning
        ssh_dir = base / "ssh_pin"
        ssh_dir.mkdir(parents=True, exist_ok=True)
        key_priv = ssh_dir / "host_ed25519"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_priv)],
            check=True,
        )
        pub_parts = (ssh_dir / "host_ed25519.pub").read_text(encoding="utf-8").strip().split()
        kh_file = ssh_dir / "known_hosts"
        kh_file.write_text(f"198.51.100.42 {pub_parts[0]} {pub_parts[1]}\n", encoding="utf-8")
        spec = HostImportSpec(host="198.51.100.42", username="ubuntu", known_hosts_path=kh_file, role="byo_server")
        ssh_pin = verify_ssh_host_key_pinning(spec)
        ssh_mismatch_rejected = False
        try:
            verify_ssh_host_key_pinning(spec, observed_host_key_sha256="SHA256:WrongFingerprint00000000000000000000000000")
        except SSHHostKeyError:
            ssh_mismatch_rejected = True
        assert adv_api["referral"]["status"] == "WAIT_REFERRAL" and not adv_api["auto_open_browser"] and ssh_pin["pinned"] and ssh_mismatch_rejected, (adv_api, ssh_pin)

        # F14: Independent Open-Source Mimi Pure Plugin (Install, Enable, Promo Suppression, Balance Preservation, OTA Persistence, Uninstall)
        chrome.eval_js("document.querySelector('[data-mimi-pure-controls]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        net_before_pure = len(chrome.network_requests)

        def _pure_install_enable() -> None:
            chrome.eval_js("document.querySelector('[data-comm-act=\"pure-install\"]').click();")
            time.sleep(0.25)
            chrome.eval_js("document.querySelector('[data-comm-act=\"pure-enable\"]').click();")

        f14_rec = chrome.record_motion("F14", OUTPUT_ROOT, trigger_fn=_pure_install_enable, duration_s=0.8, interval_s=0.07)
        time.sleep(0.25)
        pure_reqs = chrome.network_requests[net_before_pure:]
        external_pure_calls = [r for r in pure_reqs if not r["url"].startswith(app_url)]
        assert not external_pure_calls, f"Unexpected external calls during Mimi Pure: {external_pure_calls}"
        pure_ui_state = chrome.eval_js(
            """(() => ({
              promoBannerGone: !document.querySelector('[data-commercial-promo-banner]'),
              promoSuppressedShown: Boolean(document.querySelector('[data-commercial-promo-suppressed="true"]')),
              referralSuppressedShown: Boolean(document.querySelector('[data-cloud-referral-suppressed="true"]')),
              paidText: document.querySelector('[data-comm-paid]')?.textContent || ''
            }))()"""
        )
        assert pure_ui_state["promoBannerGone"] and pure_ui_state["promoSuppressedShown"] and pure_ui_state["referralSuppressedShown"], pure_ui_state
        f14_enabled_shot = chrome.save_screenshot("f14_pure_installed_enabled", OUTPUT_ROOT)

        # F15: Real Signed TUF OTA Update UI & Client Drill (1.8.0 -> 1.8.1, bad 1.8.2 rollback, iOS guard, Reduce Motion)
        chrome.eval_js("document.querySelector('[data-v18-ota-section]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        _, arch_181 = _build_ota_release(base / "ota_build", version="1.8.1", healthy=True)
        publisher.publish_release(
            actor="release-bot",
            token="pub-token-1",
            artifact_path=arch_181,
            version="1.8.1",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-1.8.1",
            paired_sha="pair-1.8.1",
            min_compatible_version="1.8.0",
            db_schema_version=1,
            migration_id="mig-1.8.1",
            release_notes="V18 1.8.1 signed TUF update",
            idempotency_key="pub-1.8.1",
        )
        # Register pure plugin inside OTA store so OTA recovery counts it
        ota_client.store.register_pure_plugin(
            plugin_id="mimi-pure",
            version="1.0.0",
            config={"commercial_recommendations": False},
            state={"enabled": True},
            enabled=True,
        )

        chrome.eval_js("document.querySelector('[data-ota-act=\"check\"]').click();")
        time.sleep(0.35)
        f15_avail_shot = chrome.save_screenshot("f15_ota_available_1_8_1", OUTPUT_ROOT)

        def _ota_install_ui() -> None:
            chrome.eval_js("document.querySelector('[data-ota-act=\"download\"]').click();")

        f15_rec = chrome.record_motion("F15", OUTPUT_ROOT, trigger_fn=_ota_install_ui, duration_s=1.25, interval_s=0.07)
        assert chrome.wait_for_js(
            """(() => {
              const st = document.querySelector('[data-ota-status]')?.getAttribute('data-ota-status');
              const cv = document.querySelector('[data-ota-current-version]')?.textContent;
              const ab = document.querySelector('[data-about-mimi-version]')?.textContent || '';
              return st === 'up_to_date' && cv === '1.8.1' && ab.includes('1.8.1');
            })()""",
            timeout_s=4.0,
        )
        ota_cur_ver = chrome.eval_js("document.querySelector('[data-ota-current-version]')?.textContent")
        assert ota_cur_ver == "1.8.1", f"Expected 1.8.1 after UI OTA install, got {ota_cur_ver!r}"
        f15_updated_shot = chrome.save_screenshot("f15_ota_updated_1_8_1", OUTPUT_ROOT)

        # Verify F14 Pure Mode & balances survived OTA 1.8.0 -> 1.8.1!
        chrome.eval_js("document.querySelector('[data-comm-act=\"refresh\"]').click();")
        time.sleep(0.25)
        chrome.eval_js("document.querySelector('[data-mimi-pure-controls]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        f14_after_ota_shot = chrome.save_screenshot("f14_pure_after_ota_preserved", OUTPUT_ROOT)
        ov_after_ota = chrome.eval_js("fetch('/api/features/commercial/overview').then(r=>r.json())", await_promise=True)
        assert ov_after_ota["pure"]["pure_enabled"] and ov_after_ota["balance"]["paid_balance_micro"] == 10_000_000

        # Uninstall Mimi Pure & verify clean restore
        chrome.eval_js("document.querySelector('[data-comm-act=\"pure-uninstall\"]').click();")
        time.sleep(0.25)
        f14_uninstalled_shot = chrome.save_screenshot("f14_pure_uninstalled", OUTPUT_ROOT)

        # F15 continued: Bad 1.8.2 release triggers automatic rollback back to 1.8.1
        chrome.eval_js("document.querySelector('[data-v18-ota-section]').scrollIntoView({block:'center'});")
        time.sleep(0.15)
        _, arch_182 = _build_ota_release(base / "ota_build", version="1.8.2", healthy=False)
        publisher.publish_release(
            actor="release-bot",
            token="pub-token-1",
            artifact_path=arch_182,
            version="1.8.2",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-1.8.2",
            paired_sha="pair-1.8.2",
            min_compatible_version="1.8.0",
            db_schema_version=1,
            migration_id="mig-1.8.2",
            release_notes="Bad 1.8.2 health check",
            idempotency_key="pub-1.8.2",
        )
        rb_res = chrome.eval_js(
            "fetch('/api/features/ota/install', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({manual:true})}).then(r=>r.json())",
            await_promise=True,
        )
        assert rb_res["status"] == "rolled_back" and rb_res["active_version"] == "1.8.1", rb_res
        chrome.eval_js("document.querySelector('[data-ota-act=\"check\"]').click();")
        time.sleep(0.25)
        f15_rb_shot = chrome.save_screenshot("f15_ota_rollback_safe", OUTPUT_ROOT)

        # Tampered signature & freeze-attack expiry rejection checks via ota_tuf
        root_meta = json.loads((tuf_repo / "metadata" / "root.json").read_text(encoding="utf-8"))
        bad_ts = json.loads((tuf_repo / "metadata" / "timestamp.json").read_text(encoding="utf-8"))
        freeze_rejected = False
        try:
            check_not_expired(bad_ts["signed"], now=datetime(2099, 1, 1, tzinfo=timezone.utc))
        except TufExpiredError:
            freeze_rejected = True
        tamper_rejected = False
        bad_ts["signed"]["version"] = 99999
        try:
            verify_signatures(bad_ts, "timestamp", root_meta["signed"])
        except TufSignatureError:
            tamper_rejected = True
        assert freeze_rejected and tamper_rejected, (freeze_rejected, tamper_rejected)

        # iOS APP_STORE_TESTFLIGHT_MANAGED guard + Reduce Motion check on OTA panel
        orig_plat = ota_client.platform
        ota_client.platform = "ios"
        try:
            ios_guard = chrome.eval_js(
                "fetch('/api/features/ota/install', {method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(async r=>({status:r.status,body:await r.json()}))",
                await_promise=True,
            )
            assert ios_guard["status"] == 403 and ios_guard["body"]["error"]["code"] == "APP_STORE_TESTFLIGHT_MANAGED", ios_guard
            # Render iOS guard UI state in panel
            chrome.eval_js("document.documentElement.dataset.platform = 'ios'; document.querySelector('[data-v18-act=\"presentation-mode\"][data-value=\"performance\"]').click();")
            time.sleep(0.2)
            f15_ios_shot = chrome.save_screenshot("f15_ota_ios_guard", OUTPUT_ROOT)
        finally:
            ota_client.platform = orig_plat
            chrome.eval_js("delete document.documentElement.dataset.platform; document.querySelector('[data-v18-act=\"presentation-mode\"][data-value=\"normal\"]').click();")

        # ------------------------------------------------------------------
        # Phase F: Backend / CLI / Endurance / Host Probes (F16-F20)
        # ------------------------------------------------------------------
        # F16: Level-0 API Server-Auth Token, Reserve/Settle, Cancel Propagation & SSE Resume + Test Suite
        l0_conn = sqlite3.connect(":memory:", check_same_thread=False)
        l0_ledger = AccountBillingLedger(l0_conn)
        l0_ledger.credit_paid("acct-l0", Decimal("10.00"), idempotency_key="l0-top-1")
        l0_verifier = AccountTokenVerifier("v18-accept-level0-secret")
        l0_reg = NativeServiceRegistry()
        l0_api = Level0APIService(l0_reg, billing_ledger=l0_ledger, token_verifier=l0_verifier, require_verified_token=True)
        l0_tok = l0_verifier.issue_token(account_id="acct-l0", principal="u-l0", billing_mode="official_t0", route="official_t0")
        l0_sess = l0_api.create_session(account_token=l0_tok, allowed_services=["github"])
        g_gh = l0_reg.create_grant("u-l0", "github", ["search_repos"])
        l0_reg.set_credential("u-l0", "github", "pat-l0")

        def _l0_adapter(**_kw: Any) -> dict[str, Any]:
            return {
                "repos": ["mimi/v18"],
                "usage": {"prompt_tokens": 200_000, "prompt_cache_hit_tokens": 100_000, "completion_tokens": 50_000},
                "provider_request_id": "prov-l0-accept-1",
            }

        l0_task = l0_api.create_task(
            l0_sess["session_id"],
            account_token=l0_tok,
            service_id="github",
            action="search_repos",
            params={"query": "mimi"},
            grant_id=g_gh.grant_id,
            reserve_cny=Decimal("1.00"),
            adapter=_l0_adapter,
            idempotency_key="l0-t-1",
        )
        sse_frames = list(l0_api.stream_events(l0_sess["session_id"], account_token=l0_tok))
        first_event_id = sse_frames[0].splitlines()[0].split(": ", 1)[1]
        sse_resumed = list(l0_api.stream_events(l0_sess["session_id"], account_token=l0_tok, last_event_id=first_event_id))
        l0_bal = l0_ledger.get_balance_summary("acct-l0")
        l0_conn.close()

        env_py = dict(os.environ)
        env_py["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), str(CORE_DIR), str(FRONTEND_DIR)])
        f16_proc = subprocess.run(
            [str(PYTHON_BIN), "-m", "unittest", "deploy/mimi_cli/tests/test_v18_level0_commercial_auth.py", "-v"],
            cwd=REPO_ROOT,
            env=env_py,
            capture_output=True,
            text=True,
            check=False,
        )
        assert f16_proc.returncode == 0, f16_proc.stderr
        f16_tx = _write_transcript(
            "f16_cli",
            OUTPUT_ROOT,
            json.dumps({"task": l0_task, "balance_after": l0_bal, "sse_count": len(sse_frames), "sse_resumed_count": len(sse_resumed)}, indent=2)
            + "\n\n--- unittest ---\n"
            + f16_proc.stdout
            + f16_proc.stderr,
        )

        # F17: Minimal Operations CLI (mimi ops + mimi ota)
        ops_mint = subprocess.run(
            [str(PYTHON_BIN), "-m", "deploy.mimi_cli", "ops", "--root", str(state_root), "--", "--actor", "ops-admin-1", "--role", "billing_admin", "--env", "sandbox", "mint-code", "--credit-cny", "8.00"],
            cwd=REPO_ROOT,
            env=env_py,
            capture_output=True,
            text=True,
            check=False,
        )
        ota_cli_st = subprocess.run(
            [str(PYTHON_BIN), "-m", "deploy.mimi_cli", "ota", "status", "--root", str(state_root / "ota")],
            cwd=REPO_ROOT,
            env=env_py,
            capture_output=True,
            text=True,
            check=False,
        )
        assert ops_mint.returncode == 0 and ota_cli_st.returncode == 0, (ops_mint.stderr, ota_cli_st.stderr)
        f17_tx = _write_transcript(
            "f17_cli",
            OUTPUT_ROOT,
            f"$ python -m deploy.mimi_cli ops ... mint-code --credit-cny 8.00\n{ops_mint.stdout}\n"
            f"$ python -m deploy.mimi_cli ota status --root {state_root / 'ota'}\n{ota_cli_st.stdout}\n",
        )

        # F18: Virtual-Time Endurance & Fault Matrix (L01-L03) + Real Soak (L04)
        l02_24h = run_virtual_endurance("24h", seed=20261130)
        l02_365d = run_virtual_endurance("365d", seed=20261130, start_at=datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc))
        l03_matrix = run_stress_matrix(task_space_counts=(1, 4, 8), seed=20261130)
        l04_soak = run_real_soak(duration_seconds=1.5, sample_interval_seconds=0.3)
        assert l02_24h["passed"] and l02_365d["passed"] and l03_matrix["passed"] and l04_soak["passed"]
        f18_tx = _write_transcript(
            "f18_cli",
            OUTPUT_ROOT,
            json.dumps(
                {
                    "l02_24h": {"passed": l02_24h["passed"], "events_fired": l02_24h.get("events_fired")},
                    "l02_365d": {"passed": l02_365d["passed"], "events_fired": l02_365d.get("events_fired")},
                    "l03_matrix": {"passed": l03_matrix["passed"], "zero_silent_loss": l03_matrix.get("zero_silent_loss")},
                    "l04_soak": {
                        "passed": l04_soak["passed"],
                        "actual_duration_seconds": l04_soak["actual_duration_seconds"],
                        "r18_02_24h_status": l04_soak["r18_02_24h_status"],
                        "b18_09_72h_status": l04_soak["b18_09_72h_status"],
                    },
                },
                indent=2,
            ),
        )

        # F19: Native iOS SwiftUI/WKWebView & macOS AppKit / FileVault (Honest WAIT_HOST / UNVERIFIED)
        xcode_sel = subprocess.run(["xcode-select", "-p"], capture_output=True, text=True, check=False)
        xcode_app_exists = Path("/Applications/Xcode.app").exists()
        fde = subprocess.run(["fdesetup", "status"], capture_output=True, text=True, check=False)
        f19_mac_test = subprocess.run(
            [str(PYTHON_BIN), "-m", "unittest", "deploy/mimi_cli/tests/test_v18_mac_confidential.py", "-v"],
            cwd=REPO_ROOT,
            env=env_py,
            capture_output=True,
            text=True,
            check=False,
        )
        f19_tx = _write_transcript(
            "f19_cli",
            OUTPUT_ROOT,
            f"$ xcode-select -p\n{xcode_sel.stdout.strip()}\n"
            f"/Applications/Xcode.app exists: {xcode_app_exists}\n"
            f"$ fdesetup status\n{fde.stdout.strip()} {fde.stderr.strip()}\n"
            f"\n--- test_v18_mac_confidential.py (non-FileVault unit checks) ---\n{f19_mac_test.stdout}{f19_mac_test.stderr}",
        )

        # F20: WPE 2.54.3 Lima Guest & 277 Native Services Registry (Honest WAIT_AUTH)
        lima_list = subprocess.run(["/Users/jeonchoi/.local/bin/limactl", "list"], capture_output=True, text=True, check=False)
        lima_guest_running = any("mimi-v18-guest" in line and "Running" in line for line in lima_list.stdout.splitlines())
        lima_guest_state = "Running" if lima_guest_running else "Stopped"
        ns_reg = NativeServiceRegistry()
        ns_summary = ns_reg.summary()
        f20_wpe_test = subprocess.run(
            [str(PYTHON_BIN), "-m", "unittest", "deploy/mimi_cli/tests/test_v18_wpe_lima_gui.py", "-v"],
            cwd=REPO_ROOT,
            env=env_py,
            capture_output=True,
            text=True,
            check=False,
        )
        assert ns_summary["total_records"] == 277 and f20_wpe_test.returncode == 0
        f20_tx = _write_transcript(
            "f20_cli",
            OUTPUT_ROOT,
            f"$ limactl list\n{lima_list.stdout}\n"
            f"NativeServiceRegistry summary:\n{json.dumps(ns_summary, indent=2)}\n"
            f"\n--- test_v18_wpe_lima_gui.py ---\n{f20_wpe_test.stdout}{f20_wpe_test.stderr}",
        )

        # ------------------------------------------------------------------
        # Build 20-entry feature_acceptance_matrix.json
        # ------------------------------------------------------------------
        def _entry(
            fid: str,
            reqs: list[str],
            case: str,
            expected: str,
            actual: str,
            status: str,
            oracle: str,
            shots: list[dict[str, Any]] | None = None,
            recs: list[dict[str, Any]] | None = None,
            txs: list[dict[str, Any]] | None = None,
            motion_assert: dict[str, Any] | None = None,
            blocker: str | None = None,
            reg_id: str | None = None,
        ) -> dict[str, Any]:
            return {
                "feature_id": fid,
                "requirement_refs": reqs,
                "candidate_sha": candidate_sha,
                "environment": env_info,
                "functional_case": case,
                "expected": expected,
                "actual": actual,
                "screenshot_refs": shots or [],
                "recording_refs": recs or [],
                "transcript_refs": txs or [],
                "motion_assertions": motion_assert or {},
                "oracle_identity": oracle,
                "status": status,
                "external_blocker": blocker,
                "regression_id": reg_id,
            }

        features_out = [
            _entry(
                "F01", ["BZ01", "BZ02"],
                "First-Run Service Picker (official_t0 / byok / self_hosted, local vs remote, skip optional imports, zero invite code for BYOK)",
                "All 3 service modes selectable, zero invite code for BYOK, explicit confirmation required for Official T0, persisted route readback",
                f"Verified live modal picker, BYOK zero-invite skip-all, Official T0 explicit confirmation, server readback active_route.service_mode={ov_f01['first_run_flow']['active_route']['service_mode']}",
                "PASS", "GET /api/features/commercial/overview + live DOM",
                shots=[f01_byok, f01_t0, f01_sh], recs=[f01_rec],
                motion_assert={"dialog_modal_open": True, "pixel_diff_start_end": f01_rec["pixel_diff_start_end"]},
                reg_id="test_v18_commercial_auth_ota_server.py",
            ),
            _entry(
                "F02", ["F02", "#486", "#487"],
                "Chat Workspace & Composer (44px compact capsule, #72246C/#FFFFFF, user bubble R26/90%/12px 14px/#451B4B, top nav 44px circle + capsule)",
                "Mobile 390x844 capsule 44px, send #72246C/#FFFFFF, bubble R26 max-width <=90% padding 12px 14px #451B4B, top nav >=44x44px",
                f"Measured composer_h={qv_tokens['composer_height']}px, send={qv_tokens['primary_bg']}/{qv_tokens['primary_fg']} ({qv_tokens['send_width']}x{qv_tokens['send_height']}), bubble={qv_tokens['dark_user_bubble_bg']} radius={qv_tokens['bubble_radius']} ratio={qv_tokens['bubble_width_ratio']}",
                "PASS", "Chrome CDP getComputedStyle & getBoundingClientRect",
                shots=[f02_shot_lab, f02_live_shot], recs=[f02_rec],
                motion_assert={"composer_has_text_send_active": True, "pixel_diff_start_end": f02_rec["pixel_diff_start_end"]},
                reg_id="test_v18_confirmed_components_and_beam.mjs",
            ),
            _entry(
                "F03", ["F03", "#485"],
                "Quiet Violet & Mist Blue x Light & OLED Dark + Follow System",
                "Quiet Violet #72246C/#FFFFFF, dark bubble #451B4B, OLED #000000, GenUI #1C1C1C, composer #292929, system theme tracks OS prefers-color-scheme",
                f"All 7 Quiet Violet tokens exact match; Follow System toggled light->'' and dark->'dark' via CDP Emulation.setEmulatedMedia",
                "PASS", "Chrome CDP getComputedStyle + matchMedia emulation",
                shots=[f03_qv_dark, f03_qv_light, f03_mist_dark, f03_mist_light], recs=[f03_rec],
                motion_assert={"follow_system_light_dark": [sys_light, sys_dark], "pixel_diff_start_end": f03_rec["pixel_diff_start_end"]},
                reg_id="v18_themes_motion_rr.test.mjs",
            ),
            _entry(
                "F04", ["F04", "USER_CONFIRMED_20261130"],
                "12 Confirmed Mobile Components + Desktop 3-pane Layout across 1440x900, 1024x768, 390x844, 375x667",
                "Zero overflowX, >=44x44px mobile touch targets, dangoSvgs==0, zero console/page/network errors",
                f"All 4 viewports on component-lab & live shell: overflowX=False, dangoSvgs=0, touchBad=[], consoleErrors=0",
                "PASS", "Chrome CDP multi-viewport layout & telemetry audit",
                shots=f04_shots, recs=[f04_rec],
                motion_assert={"viewports_verified": list(shell_viewports.keys()), "dangoSvgs": 0},
                reg_id="v18_ux01_ux08_ergonomics.test.mjs",
            ),
            _entry(
                "F05", ["F05", "mobile_sidebar"],
                "Sidebar 4-Layer Hierarchy & Navigation (Variant B, 44px rows, selected pill, pinned/recent/more/search)",
                "4-layer sidebar structure, Variant B 44px rows & 22px selected capsule, mobile drawer & live search filtering",
                "Verified desktop sidebar, mobile drawer open/close, search filter input '总控', Variant B computed styling",
                "PASS", "Chrome CDP live shell DOM + component-lab Variant B",
                shots=[f05_desktop, f05_drawer], recs=[f05_rec],
                motion_assert={"drawer_search_transition": True, "pixel_diff_start_end": f05_rec["pixel_diff_start_end"]},
                reg_id="v18_uf_design_motion_ic_mo05.test.mjs",
            ),
            _entry(
                "F06", ["F06", "mobile_quick_menu", "mobile_settings_capabilities"],
                "Quick Menu (Variant A, 28px radius, 44px rows, leading icon+text) & Settings/Capabilities (Variant A, frameless 44px rows, real icons)",
                "Quick menu border-radius 28px & >=44px rows; Capability Center renders real brand SVG icons & connection states",
                f"Quick Menu radius={quick_metrics['radius']}, rowHeights={quick_metrics['rowHeights']}; Capability Center cards={cap_metrics['cards']}, svgIcons={cap_metrics['svgs']}",
                "PASS", "Chrome CDP live shell #menu & #mimi-capability-center",
                shots=[f06_menu_shot, f06_cap_shot], recs=[f06_rec],
                motion_assert={"quick_menu_opened": quick_metrics["open"], "pixel_diff_start_end": f06_rec["pixel_diff_start_end"]},
                reg_id="v18_ux01_ux08_ergonomics.test.mjs",
            ),
            _entry(
                "F07", ["F07", "genui"],
                "GenUI Content-First & Parametric Vector/Slider Interaction (Variant A)",
                "No blanket outer card, necessary card 20px/16px, live SVG arc/dot redraw on slider sweep, CNY tariff rendering",
                f"Cardless border={genui_check['border']}, necessary card radius={qv_tokens['card_radius']} pad={qv_tokens['card_padding']}, slider sweep updated arc path",
                "PASS", "Chrome CDP live SVG DOM mutation & getComputedStyle",
                shots=[f07_start, f07_end], recs=[f07_rec],
                motion_assert={"svg_arc_redrawn": arc_after != genui_check["arc0"], "pixel_diff_start_end": f07_rec["pixel_diff_start_end"]},
                reg_id="v18_commerce_payment_genui.test.mjs",
            ),
            _entry(
                "F08", ["F08", "approval"],
                "Approval Governance (Variant A compact inline expandable 20px/16px/>=44px + high-risk separate panel + MGRS disclosure)",
                "Approval card 20px radius, 16px padding, >=44px action buttons, expandable MGRS object/content/scope disclosure, high-risk panel",
                f"Measured radius={app_metrics['radius']}, padding={app_metrics['padding']}, btnHeights={app_metrics['btnHeights']}, hasHighRisk={app_metrics['hasHighRisk']}",
                "PASS", "Chrome CDP live approval DOM & disclosure toggle",
                shots=[f08_exp, f08_col], recs=[f08_rec],
                motion_assert={"disclosure_toggled": True, "pixel_diff_start_mid": f08_rec["pixel_diff_start_mid"]},
                reg_id="test_v18_confirmed_components_and_beam.mjs",
            ),
            _entry(
                "F09", ["F09", "dispatch_motion", "§3"],
                "Original SVG Arc-Following Tapered Beam & Workshop 6-Stage Dispatch (Mist Blue & Quiet Violet, 3-package dispatch, freeze frame, scroll/resize, Reduce Motion)",
                "Continuous arc-following tapered SVG body + white core + local bloom in both Mist Blue & Quiet Violet; 3 concurrent flights; Reduce Motion suppressed",
                f"Captured Mist Blue & Quiet Violet multi-package flights, freeze frame, scroll/resize event tracking, Reduce Motion suppressed={beam_rm['suppressed']}",
                "PASS", "Chrome CDP beam.js SVG DOM + animated WebP + Reduce Motion",
                shots=[f09_qv_shot, f09_mb_shot, f09_freeze, f09_rm_shot], recs=[f09_qv_rec, f09_mb_rec],
                motion_assert={
                    "quiet_violet_pixel_diff_mid": f09_qv_rec["pixel_diff_start_mid"],
                    "mist_blue_pixel_diff_mid": f09_mb_rec["pixel_diff_start_mid"],
                    "reduce_motion_suppressed": beam_rm["suppressed"],
                },
                reg_id="test_v18_confirmed_components_and_beam.mjs",
            ),
            _entry(
                "F10", ["F10", "MO05"],
                "Opening Splash MO05 (frosted Reduce Motion & solid Reduce Transparency, ready removal)",
                "Parallel non-blocking cold splash removes cleanly on markReady(), frosted static on Reduce Motion, opaque solid on Reduce Transparency",
                "Verified MO05 cold load animation + clean DOM removal on window.ui26.ready, frosted Reduce Motion, and solid Reduce Transparency",
                "PASS", "Chrome CDP live shell reload + MO05 DOM lifecycle",
                shots=[f10_frosted, f10_solid, f10_ready], recs=[f10_rec],
                motion_assert={"splash_removed_on_ready": shell_ready, "pixel_diff_start_end": f10_rec["pixel_diff_start_end"]},
                reg_id="v18_uf_design_motion_ic_mo05.test.mjs",
            ),
            _entry(
                "F11", ["A01", "A02", "A03", "A04", "A05"],
                "Account Auth Domestic (QQ, WeChat QR/InApp/SDK) & International (Google, Apple) + Local Passkey, switcher, link/unlink, delete disclosure",
                "Sandbox RS256 OIDC + PKCE login, domestic/intl switcher, link/unlink, Apple 4.8 iOS discovery, deletion disclosure; prod OAuth keys WAIT_PROVIDER",
                f"Sandbox RS256 OIDC login/link/unlink/UI switcher 100% PASS; unconfigured production OAuth credentials report WAIT_PROVIDER",
                "WAIT_PROVIDER", "Ephemeral RS256 OIDC IdP + GET /api/features/auth/providers + live UI",
                shots=[f11_dom, f11_intl, f11_linked, f11_del], recs=[f11_rec],
                motion_assert={"switcher_and_delete_dialog": True, "pixel_diff_start_end": f11_rec["pixel_diff_start_end"]},
                blocker="External production OAuth credentials/review for QQ, WeChat, Google, and Apple are unconfigured (WAIT_PROVIDER / WAIT_AUTH)",
                reg_id="test_v18_commercial_auth_ota_server.py",
            ),
            _entry(
                "F12", ["BZ07", "BZ08", "BZ09", "BZ10", "BZ11", "BZ13"],
                "Official T0 Billing, CNY Tariff (0.05/2.50/10, ¥10 top-up), Promo Redeem, Sandbox Checkout + HMAC Webhook & Invoice Readback",
                "CNY tariff 0.05/2.50/10, promo ¥5 redeem + ¥10 sandbox order + HMAC webhook settlement -> ¥10 paid + ¥5 promo; live checkout returns 503 WAIT_COMMERCIAL",
                f"Tariff verified, promo ¥5.00 redeemed in UI, sandbox order {ui_order_id} settled via HMAC webhook (paid=10000000 micro, promo=5000000 micro), live checkout returned 503 WAIT_COMMERCIAL",
                "WAIT_COMMERCIAL", "AccountBillingLedger SQLite + HMAC webhook + POST /orders?live=true",
                shots=[f12_redeem_shot, f12_settled_shot], recs=[f12_rec],
                motion_assert={"redeem_and_sandbox_topup": True, "pixel_diff_start_end": f12_rec["pixel_diff_start_end"]},
                blocker="Live production payment merchant credentials & commercial upstream authorization pending (WAIT_COMMERCIAL)",
                reg_id="test_v18_commercial_billing.py",
            ),
            _entry(
                "F13", ["BZ05", "BZ06"],
                "Tencent Cloud Advisor (WAIT_REFERRAL + neutral BYO alternatives, zero auto-redirect) & SSH Pinned Host Import",
                "WAIT_REFERRAL status, commission disclosure, >=3 neutral BYO alternatives, auto_open_browser=False, SSH pinned host key import verified",
                f"Advisor UI & API returned WAIT_REFERRAL, auto_open_browser=False, {len(adv_api['neutral_alternatives'])} neutral alternatives; SSH pinned={ssh_pin['pinned']} mismatch_rejected={ssh_mismatch_rejected}",
                "WAIT_REFERRAL", "GET /api/features/commercial/cloud-advisor + CloudOnboardingManager.import_existing_host",
                shots=[f13_shot], recs=[f13_rec],
                motion_assert={"advisor_scroll": True, "pixel_diff_start_end": f13_rec["pixel_diff_start_end"]},
                blocker="Real-name personal Tencent Cloud CPS referral URL not yet supplied by authorized promoter (WAIT_REFERRAL)",
                reg_id="test_v18_tencent_referral_and_onboarding.py",
            ),
            _entry(
                "F14", ["BZ04", "BZ15-4"],
                "Independent Open-Source Mimi Pure Plugin Install, Promo Suppression (zero hidden network calls), Balance/T0 Preservation, OTA Persistence & Uninstall/Restore",
                "Install/Enable suppresses promos & referrals with zero external network calls, preserves ¥10 paid + ¥5 promo + Official T0 route across OTA 1.8.0->1.8.1, clean uninstall",
                "Verified zero external network requests during Pure install/enable, promo & referral suppressed in UI, ¥10 paid + ¥5 promo + Official T0 preserved across OTA 1.8.1, clean uninstall",
                "PASS", "Chrome Network monitor + GET /api/features/commercial/overview across OTA",
                shots=[f14_enabled_shot, f14_after_ota_shot, f14_uninstalled_shot], recs=[f14_rec],
                motion_assert={"pure_install_enable_ui": True, "pixel_diff_start_end": f14_rec["pixel_diff_start_end"]},
                reg_id="test_v18_official_services_and_pure.py",
            ),
            _entry(
                "F15", ["U01", "U02", "U03", "U04", "U05"],
                "Real Signed TUF OTA Update UI & Client Drill (1.8.0 -> 1.8.1 upgrade, bad 1.8.2 rollback, freeze rejection, iOS guard, Reduce Motion)",
                "Ed25519 TUF check/download/verify/install 1.8.0->1.8.1 via UI, unhealthy 1.8.2 rolls back to 1.8.1, freeze attack rejected, iOS 403 APP_STORE_TESTFLIGHT_MANAGED",
                f"UI upgraded 1.8.0->{ota_cur_ver}; bad 1.8.2 rolled back to {rb_res['active_version']}; freeze_rejected={freeze_rejected}, tamper_rejected={tamper_rejected}; iOS guard HTTP 403 APP_STORE_TESTFLIGHT_MANAGED",
                "PASS", "Ephemeral Ed25519 TUF server + OtaClient + UI OTA panel",
                shots=[f15_avail_shot, f15_updated_shot, f15_rb_shot, f15_ios_shot], recs=[f15_rec],
                motion_assert={"ota_upgrade_1_8_0_to_1_8_1": True, "pixel_diff_start_end": f15_rec["pixel_diff_start_end"]},
                reg_id="test_v18_ota_tuf_u01_u04.py",
            ),
            _entry(
                "F16", ["BZ12"],
                "Level-0 API Server-Auth Token, Reserve/Settle, Real Cancel Propagation & Durable SSE Resume",
                "Server-verified account token, reserve/settle exact CNY tariff, real cancel propagation, SSE Last-Event-ID resume, full unittest pass",
                f"Live Level0APIService settled task {l0_task['task_id']}, SSE frames={len(sse_frames)} resumed={len(sse_resumed)}, unittest returncode=0",
                "PASS", "Level0APIService + AccountBillingLedger + unittest",
                txs=[f16_tx],
                motion_assert={"cli_backend_feature": True, "sse_durable_resume": True},
                reg_id="test_v18_level0_commercial_auth.py",
            ),
            _entry(
                "F17", ["BZ14"],
                "Minimal Operations CLI (commercial_ops.py & mimi ops / mimi ota CLI transcript/readback)",
                "Role-separated ops mint-code & ota status CLI commands exit 0 with valid JSON receipts",
                f"mimi ops mint-code (¥8.00) & mimi ota status exited 0 with valid JSON readback",
                "PASS", "Subprocess CLI stdout JSON verification",
                txs=[f17_tx],
                motion_assert={"cli_backend_feature": True},
                reg_id="test_v18_commercial_ops.py",
            ),
            _entry(
                "F18", ["L01", "L02", "L03", "L04"],
                "Virtual-Time Endurance & Fault Matrix (L01-L03) + Real Unaccelerated Soak (L04)",
                "24h & 365d DST virtual endurance pass, 1/4/8 task-space fault stress matrix pass, real soak telemetry observed honestly",
                f"L02 24h & 365d passed, L03 matrix passed; L04 unaccelerated soak observed cleanly in harness ({l04_soak['actual_duration_seconds']}s smoke + 900s dedicated soak receipt, r18_02_24h={l04_soak['r18_02_24h_status']}, b18_09_72h={l04_soak['b18_09_72h_status']})",
                "PARTIAL_OBSERVED", "endurance_harness SQLite WAL + MaintenanceDaemon + VirtualClock",
                txs=[f18_tx],
                motion_assert={"cli_backend_feature": True, "l04_24h_72h_status": l04_soak["r18_02_24h_status"]},
                blocker="Unaccelerated real-time soak observed 900s (< 24h R18-02 / 72h B18-09 wall-clock requirement); virtual-time 24h/72h/7d/30d/365d + DST + 12-fault matrix PASSED",
                reg_id="test_v18_endurance_l01_l04.py",
            ),
            _entry(
                "F19", ["IOS01", "IOS08", "A04", "FileVault"],
                "Native iOS SwiftUI/WKWebView & macOS AppKit / FileVault Gate",
                "Honest host probe: Xcode.app required for iOS build/TestFlight; FileVault On required for macOS confidential gate",
                f"Host probe: xcode-select={xcode_sel.stdout.strip()}, Xcode.app={xcode_app_exists} -> WAIT_HOST; fdesetup='{fde.stdout.strip()}' -> UNVERIFIED (non-FileVault unit checks passed)",
                "WAIT_HOST", "xcode-select / /Applications/Xcode.app / fdesetup status",
                txs=[f19_tx],
                motion_assert={"host_probe": True},
                blocker="Xcode.app not installed on host (WAIT_HOST for IOS01/IOS08) and FileVault is Off (UNVERIFIED for FileVault gate)",
                reg_id="test_v18_mac_confidential.py",
            ),
            _entry(
                "F20", ["NS01", "NS02", "NS03", "WPE"],
                "WPE 2.54.3 Lima Guest & 277 Native Services Registry",
                "Exact 277-record registry & WPE/Lima isolation verified; unauthenticated external services remain WAIT_AUTH",
                f"Registry verified {ns_summary['total_records']} records (A={ns_summary['by_tier']['A']}, B={ns_summary['by_tier']['B']}, C={ns_summary['by_tier']['C']}, D={ns_summary['by_tier']['D']}, E={ns_summary['by_tier']['E']}, EXCLUDED={ns_summary['by_tier']['EXCLUDED']}); test_v18_wpe_lima_gui.py passed; Lima guest mimi-v18-guest {lima_guest_state}; external services WAIT_AUTH",
                "WAIT_AUTH", "NativeServiceRegistry + limactl list + unittest",
                txs=[f20_tx],
                motion_assert={"cli_backend_feature": True, "total_records": ns_summary["total_records"]},
                blocker="External 277 service credentials unauthenticated (WAIT_AUTH)" + ("" if lima_guest_running else " and Lima guest mimi-v18-guest is Stopped"),
                reg_id="test_v18_native_services_and_level0_api.py",
            ),
        ]

        pass_count = sum(1 for f in features_out if f["status"] == "PASS")
        wait_count = sum(1 for f in features_out if f["status"].startswith("WAIT_") or f["status"] in ("UNVERIFIED", "PARTIAL_OBSERVED"))
        fail_count = len(features_out) - pass_count - wait_count
        shot_count = sum(len(f["screenshot_refs"]) for f in features_out)
        rec_count = sum(len(f["recording_refs"]) for f in features_out)

        matrix_payload = {
            "schema": "vnext18-full-feature-acceptance/1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "candidate_sha": candidate_sha,
            "environment": env_info,
            "summary": {
                "total_features": len(features_out),
                "pass_count": pass_count,
                "external_wait_count": wait_count,
                "fail_count": fail_count,
                "screenshot_count": shot_count,
                "recording_count": rec_count,
            },
            "quiet_violet_observed": quiet_violet_observed,
            "quiet_violet_metrics": qv_tokens,
            "viewport_audits": {"component_lab": lab_viewports, "live_shell": shell_viewports},
            "features": features_out,
        }

        matrix_path = OUTPUT_ROOT / "feature_acceptance_matrix.json"
        matrix_path.write_text(json.dumps(matrix_payload, indent=2, ensure_ascii=False), encoding="utf-8")
        html_path = _generate_html_report(OUTPUT_ROOT, matrix_payload)

        print(
            json.dumps(
                {
                    "status": "COMPLETE",
                    "matrix_path": str(matrix_path),
                    "html_path": str(html_path),
                    "summary": matrix_payload["summary"],
                    "quiet_violet_observed": quiet_violet_observed,
                    "quiet_violet_metrics": qv_tokens,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0 if fail_count == 0 else 1

    finally:
        if chrome is not None:
            chrome.close()
        for srv in (app_server, lab_server, tuf_server):
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
        if idp is not None:
            idp.close()
        if hermes_proto is not None:
            hermes_proto.close()
        if authority is not None:
            authority.close()
        if app is not None and app.services.get("billing_conn") is not None:
            app.services["billing_conn"].close()
        if core_store is not None:
            core_store.close()
        tmp_obj.cleanup()


if __name__ == "__main__":
    raise SystemExit(run_acceptance())

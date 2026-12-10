"""P1-B Computer Use, 3-Tier On-Demand Web Runtime, noVNC Takeover Lock, and Profile Importer Tests."""
from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import struct
import sys
import tempfile
import threading
import unittest
import zlib

from runtime.mimi_harness.computer.cua_desktop import (
    CuaBrowserRuntimeBridge,
    CuaDesktopAdapter,
    HttpCuaDriverRpc,
    UserTakeoverActiveError,
    VncTakeoverSession,
    render_linux_desktop_dockerfile,
)
from runtime.mimi_harness.computer.profile_importer import BrowserStateBundle, ProfileImporter
from runtime.mimi_harness.computer.tools import mount_computer_tools
from runtime.mimi_harness.computer.web_runtime import LightpandaAdapter, PlaywrightChromiumManager, WebRuntime
from runtime.mimi_harness.contracts import AuthorityContext, ToolCall
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry
from runtime.mimi_harness.search.crawler import CrawledPage, MimiWebCrawler


class TestP1BComputerUse(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.auth = AuthorityContext(
            "owner", "default", "local", "s-comp", "session:s-comp",
            grants=frozenset({"read", "computer_input"}),
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_three_tier_web_runtime_lazy_chromium_and_idle_reap(self) -> None:
        def _http_fetch(url: str) -> tuple[int, str, str]:
            if "spa" in url:
                return (200, "text/html", '<html><body><div id="root"></div><noscript>Please enable JavaScript</noscript></body></html>')
            return (200, "text/html", "<html><head><title>Static Docs</title></head><body><p>" + ("Documentation content " * 10) + "</p></body></html>")

        chromium = PlaywrightChromiumManager(
            self.root / "chromium-profile",
            idle_ttl_seconds=10.0,
            render_fn=lambda url, pdir: CrawledPage(url=url, status_code=200, title="SPA Rendered", body="Dynamic app hydrated content"),
        )
        web = WebRuntime(crawler=MimiWebCrawler(http_fetch=_http_fetch), chromium=chromium)

        # Static page stays on Tier 1 -> Chromium is NOT started!
        r1 = web.browse("https://docs.example.org/guide")
        self.assertEqual(r1.tier_used, "http_scrapy")
        self.assertFalse(chromium.is_running)
        self.assertEqual(chromium.launch_count, 0)

        # SPA page needing JS escalates to Tier 3 Chromium on demand
        r2 = web.browse("https://spa.example.org/app")
        self.assertEqual(r2.tier_used, "chromium_playwright")
        self.assertTrue(chromium.is_running)
        self.assertEqual(chromium.launch_count, 1)

        # Idle reap stops Chromium while preserving persistent profile directory on disk
        reaped = chromium.reap_if_idle(now=chromium._last_used_at + 20.0)
        self.assertTrue(reaped)
        self.assertFalse(chromium.is_running)
        self.assertTrue((self.root / "chromium-profile").is_dir())

        # Optional Tier 2 Lightpanda intercepts JS pages before Chromium when enabled
        lp = LightpandaAdapter(
            enabled=True,
            fetch_fn=lambda url: CrawledPage(url=url, status_code=200, title="Lightpanda JS", body="Fast JS render"),
        )
        web_lp = WebRuntime(crawler=MimiWebCrawler(http_fetch=_http_fetch), lightpanda=lp, chromium=chromium)
        r3 = web_lp.browse("https://spa.example.org/light")
        self.assertEqual(r3.tier_used, "lightpanda")
        self.assertFalse(chromium.is_running)

    def test_cua_desktop_atspi2_and_human_novnc_takeover_lock(self) -> None:
        vnc = VncTakeoverSession(display=":1", vnc_port=5901, novnc_port=6080)
        calls: list[tuple[str, dict]] = []
        desktop = CuaDesktopAdapter(
            vnc_session=vnc,
            driver_rpc=lambda method, params: (calls.append((method, params)), {"ok": True, "method": method})[1],
        )

        reg = ToolRegistry()
        mount_computer_tools(reg, desktop=desktop)
        executor = ToolExecutor(reg)

        # Normal read & click succeed
        ss = executor.execute(ToolCall("c1", "desktop_screenshot", {}), self.auth)
        self.assertEqual(ss.status, "succeeded")
        click_ok = executor.execute(ToolCall("c2", "desktop_click", {"x": 100, "y": 200}), self.auth)
        self.assertEqual(click_ok.status, "succeeded")

        # User takes over noVNC -> agent clicks/typing are deterministically blocked!
        vnc.begin_user_takeover("jeon")
        self.assertFalse(vnc.frontend_novnc_descriptor()["read_only"])
        blocked = executor.execute(ToolCall("c3", "desktop_click", {"x": 10, "y": 20}), self.auth)
        self.assertEqual(blocked.status, "failed")
        self.assertIn("USER_TAKEOVER_ACTIVE", blocked.error or "")

        # Passive screenshot still allowed while human works
        ss2 = executor.execute(ToolCall("c4", "desktop_screenshot", {}), self.auth)
        self.assertEqual(ss2.status, "succeeded")

        # Release takeover -> agent resumes cleanly
        vnc.release_user_takeover("jeon")
        self.assertTrue(vnc.frontend_novnc_descriptor()["read_only"])
        df = render_linux_desktop_dockerfile()
        self.assertIn("tigervnc-standalone-server", df)
        self.assertIn("at-spi2-core", df)
        self.assertIn("127.0.0.1:6080", df)

    def test_profile_importer_per_site_auth_and_encrypted_transfer(self) -> None:
        importer = ProfileImporter(self.root / "vm-browser-profile")
        self.assertTrue(importer.needs_first_launch_prompt())

        raw_bundle = BrowserStateBundle(
            source_browser="chrome",
            profile_name="Default",
            allowed_domains=(),
            cookies=(
                {"name": "sid", "value": "gh-token-123", "domain": ".github.com", "path": "/"},
                {"name": "bank", "value": "should-be-stripped", "domain": ".mybank.com", "path": "/"},
            ),
            local_storage={
                "https://github.com": {"theme": "dark"},
                "https://mybank.com": {"acct": "secret"},
            },
            indexed_db={"https://github.com": {"db": [1, 2, 3]}},
        )

        # Authorize ONLY github.com
        filtered = importer.filter_for_authorized_sites(raw_bundle, ["github.com"])
        self.assertEqual(len(filtered.cookies), 1)
        self.assertEqual(filtered.cookies[0]["domain"], ".github.com")
        self.assertNotIn("https://mybank.com", filtered.local_storage)

        key = secrets.token_bytes(32)
        env = importer.encrypt_bundle(filtered, key)
        # Ciphertext does not leak plaintext cookie value
        self.assertNotIn("gh-token-123", env.ciphertext_b64)

        # Wrong key fails MAC authentication
        with self.assertRaises(ValueError):
            importer.decrypt_envelope(env, secrets.token_bytes(32))

        meta = importer.import_into_vm_context(env, key)
        self.assertFalse(importer.needs_first_launch_prompt())
        self.assertEqual(meta["cookie_count"], 1)
        self.assertFalse(meta["continuous_sync"])

        storage_state = json.loads((self.root / "vm-browser-profile" / "storage_state.json").read_text())
        self.assertEqual(len(storage_state["cookies"]), 1)
        self.assertEqual(storage_state["cookies"][0]["value"], "gh-token-123")

    def test_http_cua_rpc_loopback_guard_and_browser_runtime_pointer_contract(self) -> None:
        # Reject non-loopback plain HTTP URLs so RPC tokens cannot leak unencrypted.
        with self.assertRaises(ValueError):
            HttpCuaDriverRpc("http://198.51.100.10:18790", bearer_token="tok")

        def _make_png(width: int = 8, height: int = 6) -> bytes:
            raw_scanlines = b"".join(b"\x00" + (b"\x10\x20\x30" * width) for _ in range(height))
            def chunk(kind: bytes, data: bytes) -> bytes:
                return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
            ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
            return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_scanlines)) + chunk(b"IEND", b"")

        png_b64 = base64.b64encode(_make_png(8, 6)).decode("ascii")
        seen_rpc: list[tuple[str, dict]] = []

        class _MockVmHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                return

            def do_GET(self) -> None:
                if self.path != "/health":
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = json.dumps({"ok": True, "display": ":1", "vnc_live": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                if self.headers.get("Authorization") != "Bearer vm-test-token":
                    self.send_response(401)
                    self.end_headers()
                    return
                ln = int(self.headers.get("Content-Length") or "0")
                req = json.loads(self.rfile.read(ln).decode("utf-8"))
                seen_rpc.append((req["method"], req.get("params") or {}))
                if req["method"] == "screenshot":
                    data = {"mime": "image/png", "width": 8, "height": 6, "data_base64": png_b64}
                else:
                    data = {"ok": True, "method": req["method"]}
                raw = json.dumps({"ok": True, "data": data}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), _MockVmHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            rpc = HttpCuaDriverRpc(f"http://127.0.0.1:{srv.server_port}", bearer_token="vm-test-token")
            self.assertEqual(rpc.health()["display"], ":1")

            desktop = CuaDesktopAdapter(
                vnc_session=VncTakeoverSession(display=":1", vnc_port=5901, novnc_port=6080, session_id="s-vm"),
                driver_rpc=rpc,
            )
            bridge = CuaBrowserRuntimeBridge(cua_desktop=desktop, default_viewport=(8, 6))

            repo_root = Path(__file__).resolve().parents[3]
            frontend_dir = str(repo_root / "frontend")
            if frontend_dir not in sys.path:
                sys.path.insert(0, frontend_dir)
            from server.features.browser_runtime.feature import (
                frame as valid_browser_frame,
                state as valid_browser_state,
                valid_pointer,
                valid_pointer_batch,
            )

            auth = {"authenticated": True, "principal": "owner", "profile": "default"}
            st = bridge.call("open", {"session_id": "s-vm"}, auth)
            self.assertTrue(valid_browser_state(st))
            handle = st["handle"]

            desktop.move(3, 4)
            desktop.click(5, 2)

            fr = bridge.call("frame", {"handle": handle, "generation": st["generation"]}, auth)
            self.assertTrue(valid_browser_frame(fr))
            self.assertEqual(fr["frame"]["width"], 8)

            ptr = bridge.pointer_state({"handle": handle, "generation": st["generation"]}, auth)
            self.assertTrue(valid_pointer(ptr))
            self.assertEqual(ptr["owner"], "agent")
            self.assertTrue(ptr["guest_cursor_suppressed"])

            batch = bridge.get_pointer_events(handle=handle, generation=st["generation"], since_seq=0, identity=auth)
            self.assertTrue(valid_pointer_batch(batch, handle=handle, generation=st["generation"], since_seq=0))
            self.assertEqual([ev["source_kind"] for ev in batch["events"]], ["observed_execution", "observed_execution"])
            self.assertEqual((batch["pointer"]["x"], batch["pointer"]["y"], batch["pointer"]["state"]), (5.0, 2.0, "click"))

            taken = bridge.call("takeover", {"handle": handle, "generation": st["generation"]}, auth)
            self.assertEqual(taken["generation"], st["generation"] + 1)
            self.assertEqual(taken["control"], "self")
            with self.assertRaises(UserTakeoverActiveError):
                desktop.click(1, 1)
            ptr_taken = bridge.pointer_state({"handle": handle, "generation": taken["generation"]}, auth)
            self.assertTrue(valid_pointer(ptr_taken))
            self.assertEqual(ptr_taken["owner"], "human")
            self.assertFalse(ptr_taken["guest_cursor_suppressed"])

            released = bridge.call("release", {"handle": handle, "generation": taken["generation"]}, auth)
            self.assertEqual(released["generation"], taken["generation"] + 1)
            self.assertEqual(released["control"], "agent")

            # ProfileImporter remote sync hook reports remote_synced=True
            remote_synced_payloads: list[dict] = []
            imp = ProfileImporter(
                self.root / "vm-remote-sync",
                remote_sync_fn=lambda p: (remote_synced_payloads.append(p), {"ok": True})[1],
            )
            bundle = BrowserStateBundle(
                source_browser="chrome",
                profile_name="Default",
                allowed_domains=("example.com",),
                cookies=({"name": "mimi", "value": "v1", "domain": ".example.com", "path": "/"},),
            )
            env_key = secrets.token_bytes(32)
            env = imp.encrypt_bundle(bundle, env_key)
            meta = imp.import_into_vm_context(env, env_key)
            self.assertTrue(meta["remote_synced"])
            self.assertEqual(len(remote_synced_payloads), 1)
            self.assertTrue(any(m == "mouse_click" for m, _ in seen_rpc))
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()

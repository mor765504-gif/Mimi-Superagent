"""P1-B Computer Use, 3-Tier On-Demand Web Runtime, noVNC Takeover Lock, and Profile Importer Tests."""
from __future__ import annotations

import json
from pathlib import Path
import secrets
import tempfile
import unittest

from runtime.mimi_harness.computer.cua_desktop import (
    CuaDesktopAdapter,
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


if __name__ == "__main__":
    unittest.main()

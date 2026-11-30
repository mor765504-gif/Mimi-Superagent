"""Live verification for Official `@modelcontextprotocol/ext-apps` 15-App Bundle, Skills, On-Demand Launch & MGRS Gate."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.ext_apps_catalog import (
    EXT_APP_CATEGORIES,
    OFFICIAL_EXT_APPS,
    OFFICIAL_EXT_APPS_BUNDLE_VERSION,
    OFFICIAL_SKILLS,
)
from adapters.plugin_gateway.gateway import UnifiedPluginGateway

REPO_ROOT = Path(__file__).resolve().parents[3]


class OfficialExtApps15BundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = UnifiedPluginGateway(self.tmp.name)
        self.ident = {"authenticated": True, "principal": "user-1", "profile": "default"}

    def tearDown(self) -> None:
        self.gw.shutdown()
        self.tmp.cleanup()

    def test_pinned_manifest_5_categories_4_skills_and_on_demand_startup(self) -> None:
        self.assertEqual(len(OFFICIAL_EXT_APPS), 15)
        self.assertEqual(len(EXT_APP_CATEGORIES), 5)
        self.assertEqual(len(OFFICIAL_SKILLS), 4)

        for skill in OFFICIAL_SKILLS:
            self.assertTrue((REPO_ROOT / skill["path"]).is_file(), f"Missing installed skill: {skill['path']}")
            self.assertTrue((REPO_ROOT / skill["bundle_path"]).is_file(), f"Missing bundle skill: {skill['bundle_path']}")

        pkg = json.loads((REPO_ROOT / "plugins/mcp-apps-official/package.json").read_text("utf-8"))
        self.assertEqual(pkg["dependencies"]["@modelcontextprotocol/ext-apps"], OFFICIAL_EXT_APPS_BUNDLE_VERSION)
        node_servers = [s for s in OFFICIAL_EXT_APPS if s.runner_kind == "npm"]
        self.assertEqual(len(node_servers), 13)
        for s in node_servers:
            self.assertEqual(pkg["dependencies"][s.package_or_script], OFFICIAL_EXT_APPS_BUNDLE_VERSION)

        qr_src = (REPO_ROOT / "plugins/mcp-apps-official/python/qr-server/server.py").read_text("utf-8")
        say_src = (REPO_ROOT / "plugins/mcp-apps-official/python/say-server/server.py").read_text("utf-8")
        self.assertIn('"mcp==1.26.0"', qr_src)
        self.assertIn('"mcp==1.26.0"', say_src)
        self.assertIn('"pocket-tts==1.1.1"', say_src)

        # On-demand guarantee: catalog read spawns zero MCP server subprocesses
        cat = self.gw.list_ext_apps(self.ident)
        self.assertEqual(len(cat["items"]), 15)
        self.assertTrue(all(it["runtime_state"] == "stopped" for it in cat["items"]))
        self.assertEqual(len(self.gw._mcp_owner_keys), 0)

        # Demo-data honesty invariant
        by_id = {it["app_id"]: it for it in cat["items"]}
        for demo_id in ("budget-allocator", "cohort-heatmap", "customer-segmentation", "scenario-modeler", "video-resource", "transcript"):
            self.assertTrue(by_id[demo_id]["is_demo_dataset"])
            self.assertEqual(by_id[demo_id]["data_nature"], "demo_dataset")
            self.assertIn("演示数据", by_id[demo_id]["data_disclaimer_zh"])
        for live_id in ("qr", "system-monitor", "shadertoy", "threejs", "sheet-music", "say"):
            self.assertFalse(by_id[live_id]["is_demo_dataset"])
            self.assertEqual(by_id[live_id]["data_nature"], "live_local")

    def test_mgrs_denial_and_revocation_fences(self) -> None:
        # Unapproved launch fails closed with E_GRANT_DENIED and spawns ZERO subprocesses
        with self.assertRaises(PluginContractError) as ctx:
            self.gw.launch_ext_app(self.ident, app_id="system-monitor", grant_approved=False)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")
        self.assertEqual(len(self.gw._mcp_owner_keys), 0)

        # Approved launch -> secondary MGRS polling call -> revoke -> fails closed!
        launched = self.gw.launch_ext_app(self.ident, app_id="system-monitor", grant_approved=True)
        self.assertTrue(launched["ok"])
        poll_res = self.gw.invoke(
            self.ident,
            plugin_id="mcp.ext-system-monitor",
            raw_provider_id="mcp",
            raw_server_id="system-monitor",
            raw_tool_name="poll-system-stats",
            arguments={},
            raise_on_error=True,
        )
        self.assertEqual(poll_res["capability_result"]["status"], "ok")

        self.gw.revoke(self.ident, plugin_id="mcp.ext-system-monitor", reason="user_revoked")
        with self.assertRaises(PluginContractError) as revoked_inv:
            self.gw.invoke(
                self.ident,
                plugin_id="mcp.ext-system-monitor",
                raw_provider_id="mcp",
                raw_server_id="system-monitor",
                raw_tool_name="poll-system-stats",
                arguments={},
                raise_on_error=True,
            )
        self.assertEqual(revoked_inv.exception.code, "E_GRANT_REVOKED")

        with self.assertRaises(PluginContractError) as revoked_res:
            self.gw.read_ext_app_resource(
                self.ident,
                plugin_id="mcp.ext-system-monitor",
                uri="ui://system-monitor/mcp-app.html",
            )
        self.assertEqual(revoked_res.exception.code, "E_GRANT_REVOKED")

    def test_live_all_15_official_mcp_app_servers_stdio(self) -> None:
        """Real stdio launch & interaction verification across ALL 15 official ext-apps servers."""
        for spec in OFFICIAL_EXT_APPS:
            with self.subTest(app_id=spec.app_id):
                res = self.gw.launch_ext_app(
                    self.ident,
                    app_id=spec.app_id,
                    grant_approved=True,
                    deadline_ms=45_000,
                )
                self.assertTrue(res["ok"], f"{spec.app_id} failed launch")
                self.assertEqual(res["protocol"], "ext-apps/2.0")
                self.assertEqual(res["status"]["runtime_state"], "ready")
                resource = res["resource"]
                self.assertEqual(resource["uri"], spec.ui_resource_uri)
                self.assertEqual(resource["mimeType"], "text/html;profile=mcp-app")
                self.assertGreater(len(resource.get("text") or ""), 200)

                if spec.app_id == "qr":
                    imgs = [c for c in res["tool_result"].get("content", []) if c.get("type") == "image"]
                    self.assertTrue(imgs and len(imgs[0]["data"]) > 100)
                elif spec.app_id == "video-resource":
                    # Secondary MGRS resource read of binary video chunk
                    vid = self.gw.read_ext_app_resource(
                        self.ident,
                        plugin_id=spec.plugin_id,
                        uri="videos://bunny-1mb",
                    )
                    self.assertTrue(vid["ok"] and len(vid["contents"]) >= 1)

                # Dispose server immediately after verification to keep resource footprint bounded
                dis = self.gw.disable(self.ident, plugin_id=spec.plugin_id, explicit_user_approval=True)
                self.assertEqual(dis["status"]["runtime_state"], "stopped")


if __name__ == "__main__":
    unittest.main()

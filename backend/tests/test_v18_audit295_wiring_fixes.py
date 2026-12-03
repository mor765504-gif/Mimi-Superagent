"""Regression tests for VNext18 Audit295 P0/P1 backend & frontend wiring fixes."""
from __future__ import annotations

import json
import tempfile
import unittest

from frontend.server.app import App, Request


class TestV18Audit295WiringFixes(unittest.TestCase):
    def _build_app(self, state_root: str) -> App:
        app = App(fixture=True, services={"v18_state_root": state_root})
        app.set_auth_provider(
            lambda _req: {"authenticated": True, "principal": "u1", "profile": "default"}
        )
        app.register_features()
        return app

    def _call(self, app: App, method: str, path: str, body=None):
        status, resp = app.handle(Request(method, path, {}, {}, json=body))
        raw = resp.body if hasattr(resp, "body") else json.dumps(resp).encode("utf-8")
        data = json.loads(raw.decode("utf-8")) if raw else {}
        return status, data

    def test_local_vault_auto_wired_with_state_root_and_supports_card_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = self._build_app(tmp)
            st, status_data = self._call(app, "GET", "/api/features/vault/status")
            self.assertEqual(st, 200, status_data)
            self.assertTrue(status_data["entries_available"])
            self.assertTrue(status_data["cards_available"])

            st_e, entries = self._call(app, "GET", "/api/features/vault/entries")
            self.assertEqual(st_e, 200, entries)
            self.assertEqual(entries["entries"], [])

            card = {
                "card_ref": "card-visa-1",
                "network": "visa",
                "last4": "4242",
                "exp_month": 12,
                "exp_year": 2029,
                "token_ref": "tok_visa_abc123",
                "status": "active",
            }
            st_c, created = self._call(app, "POST", "/api/features/vault/cards", card)
            self.assertEqual(st_c, 200, created)
            st_l, listed = self._call(app, "GET", "/api/features/vault/cards")
            self.assertEqual(st_l, 200, listed)
            self.assertEqual(len(listed["cards"]), 1)
            self.assertEqual(listed["cards"][0]["card_ref"], "card-visa-1")

            st_d, deleted = self._call(app, "POST", "/api/features/vault/cards/card-visa-1/delete", {})
            self.assertEqual(st_d, 200, deleted)
            self.assertTrue(deleted["ok"])
            st_l2, listed2 = self._call(app, "GET", "/api/features/vault/cards")
            self.assertEqual(st_l2, 200)
            self.assertEqual(listed2["cards"], [])

    def test_personalization_persists_custom_instructions_and_interaction_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app1 = self._build_app(tmp)
            st0, d0 = self._call(app1, "GET", "/api/features/preferences/personalization")
            self.assertEqual(st0, 200, d0)
            self.assertEqual(d0["custom_instructions"], "")
            self.assertEqual(d0["interaction_mode"], "balanced")

            st1, d1 = self._call(
                app1,
                "PATCH",
                "/api/features/preferences/personalization",
                {"custom_instructions": "Be concise and cite file:line.", "interaction_mode": "concise"},
            )
            self.assertEqual(st1, 200, d1)
            self.assertEqual(d1["interaction_mode"], "concise")
            self.assertEqual(d1["version"], 1)

            # Fresh App instance against same v18_state_root proves real on-disk persistence!
            app2 = self._build_app(tmp)
            st2, d2 = self._call(app2, "GET", "/api/features/preferences/personalization")
            self.assertEqual(st2, 200, d2)
            self.assertEqual(d2["custom_instructions"], "Be concise and cite file:line.")
            self.assertEqual(d2["interaction_mode"], "concise")

            with self.assertRaises(Exception) as ctx:
                self._call(
                    app2,
                    "PATCH",
                    "/api/features/preferences/personalization",
                    {"interaction_mode": "invalid_mode"},
                )
            self.assertEqual(getattr(ctx.exception, "status", None), 400)


if __name__ == "__main__":
    unittest.main()

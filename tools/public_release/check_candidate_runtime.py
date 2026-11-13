#!/usr/bin/env python3
"""External, bounded smoke of a supplied paired tree; never source publication.

Product imports must originate in that tree. Every identity, request, database,
and HTTP listener is synthetic/local. No Hermes/provider/scheduler is started.
"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tree", type=Path)
    parser.add_argument("--label", required=True, choices=("CANDIDATE", "TRANSFORMED_DIAGNOSTIC"))
    args = parser.parse_args()
    tree = args.tree.resolve()
    backend, frontend = tree / "backend", tree / "frontend"
    sys.path[:0] = [str(frontend), str(backend / "core"), str(backend)]
    from assisthub_core.store import Store
    from assisthub_core.service_host import CoreServiceHost
    from assisthub_core.memory_service import preflight_host_memory, bind_host_memory
    from assisthub_core.contracts import SCHEMA_VERSION
    from assisthub_core.tools.authority import HostAuthority, HostIdentity
    from server.app import create_server
    from server.shared.ui26_host import create_application

    identity = dict(authenticated=True, principal="public-smoke-person", profile="public-smoke-profile",
                    allowed_sessions=[], allowed_seats=[])
    scope = identity["principal"], identity["profile"]
    selector, cookie = "public-smoke-selector", "public-smoke-session=synthetic"
    identities = {selector: identity}
    provider_calls = []

    def native_for(current):
        provider_calls.append("native_for")
        raise AssertionError("No native provider should be used by this smoke")

    @contextmanager
    def application(state):
        provision = preflight_host_memory(state / "core.db", state / "blobs")
        store = Store(state / "core.db", state / "blobs")
        guard = bind_host_memory(store, provision=provision)
        host = CoreServiceHost(store, scopes={}, memory_bindings={}, mail_bindings={}, memory_guard=guard)
        authority = HostAuthority()
        tool_identity = HostIdentity(scope[0], scope[1], "public-smoke-fixture", "shared", 1)
        reference = authority.register(
            current=lambda: tool_identity if identities.get(selector) == identity else None,
            permits=lambda *_: False, catalog=frozenset())
        server, thread = None, None
        try:
            app = create_application(host, root=frontend,
                identity_for=identities.get,
                verify_session=lambda req: selector if req.headers.get("Cookie", "") == cookie else None,
                native_for=native_for, selectors={scope: selector}, legacy_scopes=[scope],
                tool_bindings={scope: (authority, reference)},
                preference_profiles={selector: dict(principal=scope[0], profile=dict(timezone="UTC"))},
                target_role=dict(roles=lambda: []))
            assert app.services["mimi_goals"].store is store
            assert app.services["mimi_feed_state"].store is store
            assert int(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]) == SCHEMA_VERSION
            server = create_server(app, 0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            origin = "http://127.0.0.1:" + str(server.server_port)
            opener = build_opener(ProxyHandler({}))

            def request(path, body=None, *, authenticated=True, headers=None):
                raw = None if body is None else json.dumps(body).encode()
                all_headers = {"Cookie": cookie} if authenticated else {}
                if raw is not None:
                    all_headers["Content-Type"] = "application/json"
                all_headers.update(headers or {})
                req = Request(origin + path, data=raw, headers=all_headers)
                try:
                    response = opener.open(req, timeout=10)
                except HTTPError as error:
                    response = error
                with response:
                    data = response.read()
                    return response.status, json.loads(data) if "json" in response.headers.get("Content-Type", "") else data

            def ok(path, body=None):
                status, result = request(path, body)
                assert 200 <= status < 300, (path, status, result)
                return result

            yield app, store, request, ok
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            if thread is not None:
                thread.join(timeout=5)
                assert not thread.is_alive()
            authority.revoke(reference)
            guard.retire()
            host.material_authority.close()
            store.close()

    checks = []
    with tempfile.TemporaryDirectory(prefix="mimi-public-smoke-") as temporary:
        state = Path(temporary)
        with application(state) as (app, store, request, ok):
            health = ok("/api/health")
            assert health["fixture"] is False and health["host"] == "ready"
            assert {"preferences", "mimi_tasks", "mimi_goals", "enterprise_finance"}.issubset(health["features"])
            feature_count = len(health["features"])
            assert request("/")[0] == 200
            checks.append("real_unified_host_and_html")
            for path in ("/api/features/preferences", "/api/features/mimi_tasks/items", "/api/features/mimi_goals/items"):
                assert request(path, authenticated=False)[0] == 401
            assert request("/api/health", headers={"Host": "invalid.example"})[0] == 403
            assert request("/api/health", headers={"Origin": "https://invalid.example"})[0] == 403
            ok("/api/features/preferences")
            checks.append("authentication_host_origin_and_bound_preferences")
            task_body = dict(title="Synthetic smoke task", request_key="public-smoke-task")
            task = ok("/api/features/mimi_tasks/commands/record_task", task_body)["task"]
            replay = ok("/api/features/mimi_tasks/commands/record_task", task_body)["task"]
            assert replay["task_id"] == task["task_id"]
            task_id = task["task_id"]
            assert sum(item["original_id"] == task_id for item in ok("/api/features/mimi_tasks/items")["items"]) == 1
            ok("/api/features/mimi_tasks/commands/complete_task", dict(task_id=task_id, expected_version=task["version"], request_key="public-smoke-complete"))
            assert next(item for item in ok("/api/features/mimi_tasks/items")["items"] if item["original_id"] == task_id)["done"] is True
            checks.append("task_write_idempotency_complete_and_readback")
            goal_body = dict(operation="create_goal", args=dict(title="Synthetic smoke goal", first_step="Synthetic first step", request_key="public-smoke-goal"))
            goal = ok("/api/features/mimi_goals/command", goal_body)["goal"]
            assert ok("/api/features/mimi_goals/command", goal_body)["goal"]["goal_id"] == goal["goal_id"]
            goal_id = goal["goal_id"]
            assert ok("/api/features/mimi_goals/goal?goal_id=" + goal_id)["goal"]["title"] == "Synthetic smoke goal"
            assert store.conn.execute("SELECT COUNT(*) FROM mimi_goals").fetchone()[0] == 1
            checks.append("goal_write_idempotency_and_readback")
            identities.clear()
            assert request("/api/features/mimi_goals/items")[0] == 401
            assert request("/api/features/preferences")[0] == 401
            identities[selector] = identity
            checks.append("current_identity_revocation")
        with application(state) as (app, store, request, ok):
            assert next(item for item in ok("/api/features/mimi_tasks/items")["items"] if item["original_id"] == task_id)["done"] is True
            assert ok("/api/features/mimi_goals/goal?goal_id=" + goal_id)["goal"]["title"] == "Synthetic smoke goal"
            checks.append("database_close_reopen_and_http_readback")
        assert provider_calls == []
        imported = []
        for name, module in tuple(sys.modules.items()):
            if name.startswith(("assisthub_core.", "server.", "deploy.mimi_cli.", "deploy.hermes.", "adapters.")) and getattr(module, "__file__", None):
                path = Path(module.__file__).resolve()
                assert path.is_relative_to(tree), (name, str(path))
                imported.append(name)
        checks.append("all_product_imports_from_target_tree_no_native_provider")
    print(json.dumps(dict(status="PASS", object=args.label, tree=str(tree), checks=checks,
        schema=SCHEMA_VERSION, features=feature_count, verified_product_modules=len(imported),
        real_provider=False, deployed=False, browser_visual=False), ensure_ascii=False))


if __name__ == "__main__":
    main()

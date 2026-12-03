"""Capability Center routes on a real Gateway, store, Vault and MCP transport."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from adapters.plugin_gateway.chat_tools import PluginChatToolBridge
from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.gateway import UnifiedPluginGateway
from adapters.plugin_gateway.security.vault import MimiVault, TempStoreKeychainBackend
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry
from server.app import App, Request
from server.features.connections import feature as connections
from server.features.plugins import feature as plugins
from server.shared.transport import ApiError


OWNER = {"authenticated": True, "principal": "alice", "profile": "default"}
API_KEY = "synthetic-api-key-secret"
ROOT = "/api/features/capabilities"


@pytest.fixture
def mcp_endpoint():
    seen = []

    class MCP(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            content = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = content["method"]
            seen.append((method, self.headers.get("Authorization")))
            response = {
                "initialize": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "fixture", "version": "1"},
                               "capabilities": {"tools": {}}},
                "tools/list": {"tools": [{"name": "lookup", "description": "Look up a fixture",
                                          "inputSchema": {"type": "object"},
                                          "annotations": {"readOnlyHint": True}}]},
                "tools/call": {"content": [{"type": "text", "text": "fixture result"}]},
            }
            if method not in response:
                self.send_response(202)
                self.end_headers()
                return
            payload = json.dumps({"jsonrpc": "2.0", "id": content["id"], "result": response[method]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), MCP) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/mcp", seen
        finally:
            server.shutdown()
            worker.join()


@pytest.fixture
def host(tmp_path):
    active = []

    def start(registry=None):
        for previous in active:
            previous.shutdown()
        active.clear()
        gateway = UnifiedPluginGateway(tmp_path)
        active.append(gateway)
        vault = MimiVault(
            backend=TempStoreKeychainBackend(tmp_path / "test-vault-key"),
            persistence_path=tmp_path / "test-vault.json",
            revocation_fence=gateway.revocation_fence,
        )
        app = App(fixture=True, services={
            "plugin_gateway": gateway, "mimi_vault": vault, "native_service_registry": registry,
        })
        app.set_auth_provider(lambda request: OWNER if request.headers.get("Test-Owner") == "alice"
                              else {**OWNER, "principal": request.headers["Test-Owner"]}
                              if "Test-Owner" in request.headers else None)
        connections.register(app)
        plugins.register(app)
        return app, gateway, vault

    yield start
    for gateway in active:
        gateway.shutdown()


def request(app, path, *, method="GET", body=None, owner="alice", **query):
    headers = {"Host": "localhost:18260", "Origin": "http://localhost:18260"}
    if owner:
        headers["Test-Owner"] = owner
    return app.handle(Request(method, path, {key: [value] for key, value in query.items()}, headers, body))[1]


def change(app, operation, **body):
    return request(app, f"{ROOT}/mcp/{operation}", method="POST", body={"approved": True, **body})


def find_entry(app, service_id, **query):
    return next(row for row in request(app, f"{ROOT}/catalog", **query)["entries"] if row["id"] == service_id)


def test_catalog_merges_denominator_presets_and_incremental_region_evidence(host):
    class Registry(NativeServiceRegistry):
        def list_records(self, **kwargs):
            return super().list_records(**kwargs) + [
                {"service_id": "test-new-regional", "name": "Regional Example", "tier": "A",
                 "auth_mode": "api_key", "supported_regions": ["KR", "SG"],
                 "blocked_regions": ["SG"], "record_origin": "v18_incremental_20261203"},
            ]

    app, _, _ = host(Registry())
    listing = request(app, f"{ROOT}/catalog", region="GLOBAL")
    assert listing["registry_total"] == 278
    assert len({row["id"] for row in listing["entries"]}) == len(listing["entries"]) == 281
    assert sum(row["is_preset"] for row in listing["entries"]) == 13
    assert {row["state"] for row in listing["entries"]} >= {
        "NOT_CONNECTED", "WAIT_AUTH", "DEFERRED_INVESTIGATION", "HARD_EXCLUDED", "UNAVAILABLE",
    }
    assert request(app, f"{ROOT}/catalog", region="SG", q="regional")["entries"] == []
    shown = request(app, f"{ROOT}/catalog", region="SG", q="REGIONAL", include_unavailable="1")["entries"]
    assert [(row["state"], row["region_available"]) for row in shown] == [("UNAVAILABLE", False)]
    assert find_entry(app, "test-new-regional", region="KR", q="regional")["state"] == "WAIT_AUTH"
    assert find_entry(app, "github", region="HK")["region_available"] is None
    for query in ({"region": "cn"}, {"include_unavailable": "yes"}):
        with pytest.raises(ApiError) as error:
            request(app, f"{ROOT}/catalog", **query)
        assert error.value.status == 400
    with pytest.raises(ApiError) as error:
        request(app, f"{ROOT}/catalog", owner=None)
    assert error.value.status == 401


def test_anonymous_http_connect_confirms_tools_list(host, mcp_endpoint):
    app, _, _ = host()
    url, seen = mcp_endpoint
    result = change(app, "connect", name="Local server", url=url)
    assert result["state"] == "CONNECTED"
    assert ("initialize", None) in seen
    assert ("tools/list", None) in seen
    assert find_entry(app, result["id"])["state"] == "CONNECTED"
    assert change(app, "connect", name="Local server", url=url)["id"] == result["id"]
    assert all(row["id"] != result["id"] for row in request(app, f"{ROOT}/catalog", owner="bob")["entries"])
    with pytest.raises(ApiError) as error:
        change(app, "connect", service_id="qzone")
    assert error.value.status == 403


def test_key_vault_restart_toggle_and_revoke_fence(host, mcp_endpoint, tmp_path):
    app, gateway, vault = host()
    url, seen = mcp_endpoint
    result = change(app, "connect", name="Keyed server", url=url, auth_mode="api_key", api_key=API_KEY)
    assert result["state"] == "CONNECTED"
    sid, handle = result["id"], result["credential_handle"]
    assert handle.startswith("vault://")
    assert API_KEY not in json.dumps(result)
    assert ("tools/list", f"Bearer {API_KEY}") in seen
    chat = PluginChatToolBridge(gateway)
    assert gateway.inventory.list_plugins()[0].runtime_state == "ready"
    assert chat.list_callable_tools(OWNER)["tools"]
    pid = gateway.inventory.list_plugins()[0].plugin_id
    prior_grant = next(grant for grant in gateway._active_grants.values())
    chat.dispatch_chat_tool(OWNER, plugin_id=pid, raw_tool_name="lookup", grant_id=prior_grant.grant_id)
    assert ("tools/call", f"Bearer {API_KEY}") in seen
    with pytest.raises(ApiError) as error:
        request(app, "/api/features/plugins/enable", method="POST", body={"plugin_id": pid, "grant_approved": True})
    assert error.value.status == 403

    assert change(app, "disable", service_id=sid)["state"] == "DISABLED"
    assert not chat.list_callable_tools(OWNER)["tools"]
    with pytest.raises(PluginContractError) as error:
        chat.dispatch_chat_tool(OWNER, plugin_id=pid, raw_tool_name="lookup", grant_id=prior_grant.grant_id)
    assert error.value.code == "E_GRANT_REVOKED"
    assert vault.get_metadata(handle, principal="alice", profile="default", account="default").status == "active"
    assert not any(API_KEY.encode() in path.read_bytes() for path in Path(tmp_path).rglob("*.json"))

    app, gateway, vault = host()
    assert find_entry(app, sid)["state"] == "DISABLED"
    assert change(app, "enable", service_id=sid)["state"] == "CONNECTED"
    current_grant = next(grant for grant in gateway._active_grants.values())
    assert change(app, "disconnect", service_id=sid)["state"] == "NOT_CONNECTED"
    calls_before = len(seen)
    with pytest.raises(PluginContractError) as error:
        PluginChatToolBridge(gateway).dispatch_chat_tool(
            OWNER, plugin_id=pid, raw_tool_name="lookup", grant_id=current_grant.grant_id,
        )
    assert error.value.code == "E_GRANT_REVOKED"
    assert len(seen) == calls_before
    assert vault.get_metadata(handle, principal="alice", profile="default", account="default").status == "revoked"
    assert "credential_handle" not in gateway.store.get_config(pid)
    app, gateway, _ = host()
    assert find_entry(app, sid)["state"] == "NOT_CONNECTED"
    assert not PluginChatToolBridge(gateway).list_callable_tools(OWNER)["tools"]
    with pytest.raises(ApiError) as error:
        change(app, "enable", service_id=sid)
    assert error.value.code == "E_AUTH_REQUIRED"


def test_custom_stdio_uses_the_same_gateway_lifecycle(host, tmp_path):
    app, gateway, _ = host()
    script = tmp_path / "capability-mcp-fixture.py"
    script.write_text("""
import json
import sys

for line in sys.stdin:
    msg = json.loads(line)
    if 'id' not in msg:
        continue
    if msg['method'] == 'initialize':
        result = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}},
                  'serverInfo': {'name': 'stdio-fixture', 'version': '1'}}
    elif msg['method'] == 'tools/list':
        result = {'tools': [{'name': 'fixture_read', 'inputSchema': {'type': 'object'}}]}
    else:
        result = {}
    print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': result}), flush=True)
""")
    connected = change(app, "connect", name="STDIO MCP", transport="stdio",
                       command=[sys.executable, str(script)])
    assert connected["state"] == "CONNECTED"
    assert PluginChatToolBridge(gateway).list_callable_tools(OWNER)["tools"]
    assert change(app, "disable", service_id=connected["id"])["state"] == "DISABLED"
    assert not PluginChatToolBridge(gateway).list_callable_tools(OWNER)["tools"]


def test_oauth_verified_state_selects_exact_owner_and_consumes_once(host, mcp_endpoint, monkeypatch):
    # The OAuth provider transport is a fixture. MCP itself still runs through
    # the normal Gateway against a real loopback server.
    app, gateway, _ = host()
    url, seen = mcp_endpoint
    validate_endpoint = plugins._endpoint
    monkeypatch.setattr(plugins, "_endpoint", lambda value, **kwargs: value if value == url
                        else validate_endpoint(value, **kwargs))
    start = change(app, "connect", name="OAuth server", auth_mode="oauth", url=url,
                   client_id="public-client", authorization_endpoint="https://auth.example.com/authorize",
                   token_endpoint="https://auth.example.com/token", scopes="tools")
    authorization = parse_qs(urlsplit(start["authorization_url"]).query)
    assert authorization["code_challenge_method"] == ["S256"]
    assert authorization["resource"] == [url]
    assert authorization["redirect_uri"] == ["http://localhost:18260/api/features/auth/callback"]
    assert "code_verifier" not in start["authorization_url"]
    assert find_entry(app, start["id"])["state"] == "WAIT_AUTH"
    callback = {"state": authorization["state"][0], "code": "one-time-code"}
    exchanges = []

    def exchange(req, _, resource):
        fields = parse_qs(req.data.decode())
        assert fields["code"] == ["one-time-code"]
        assert fields["code_verifier"] and resource == url
        exchanges.append(resource)
        return 200, {}, b'{"access_token":"synthetic-oauth-secret","expires_in":3600}'

    monkeypatch.setattr(plugins, "_oauth_token_post", exchange)
    with pytest.raises(ApiError) as error:
        request(app, f"{ROOT}/mcp/oauth/callback", method="POST", body=callback, owner="bob")
    assert error.value.status == 403
    result = request(app, f"{ROOT}/mcp/oauth/callback", method="POST", body=callback)
    assert result["state"] == "CONNECTED" and len(exchanges) == 1
    assert ("tools/list", "Bearer synthetic-oauth-secret") in seen
    assert not gateway.credential_broker._records
    with pytest.raises(ApiError):
        request(app, f"{ROOT}/mcp/oauth/callback", method="POST", body=callback)
    assert len(exchanges) == 1
    redirect = request(app, "/api/features/auth/callback", owner=None, **callback)
    assert redirect.headers["Referrer-Policy"] == "no-referrer"
    assert b"one-time-code" not in redirect.body

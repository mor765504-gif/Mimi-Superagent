"""L-22 contracts through the HTTP router, WPE action and privacy gateway boundaries."""
import asyncio
import json
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from adapters.browser_runtime.actions import WPEAgentContract
from adapters.browser_runtime.takeover import HandoffCoordinator
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver
from adapters.plugin_gateway.security.cookie_import import PasswordInjectionContract
from adapters.plugin_gateway.security.vault import MimiVault, TempStoreKeychainBackend
from deploy.hermes.privacy_gateway.gateway import (
    Gateway, PrivacyRefusal, Scope, SecretStreamRedactor, Vault, redact_secret_payload,
)
from deploy.hermes.privacy_gateway.seam01 import MimiPrivacyHook, SSEStreamRestorer
from frontend.server.app import App, Request
from frontend.server.features.vault.feature import register
from server.shared.transport import ApiError


BASE = "/api/features/vault"
PAN = "4111 1111 1111 1111"
CANARY = "mimi-L22-fake-password-canary"
CARD = {
    "card_ref": "card-tx-a", "network": "Visa", "last4": "1111",
    "exp_month": 9, "exp_year": 2031, "token_ref": "ref-tx-b", "status": "active",
}


@pytest.fixture
def vault_http(tmp_path):
    handle = "vault://passwords/one"
    entries = [{
        "principal": "alice", "profile": "work", "handle": handle,
        "origin": "https://example.test", "account": "alice@example.test",
        "status": "active", "password": CANARY,
    }]

    def mutate(op):
        def apply(ref, *, principal, profile):
            assert (ref, principal, profile) == (handle, "alice", "work")
            if op == "revoke":
                entries[0]["status"] = "revoked"
            else:
                entries.clear()
            return True
        return apply

    def build(backend=None):
        # HTTP also filters the projection if an upstream registry accidentally returns other scopes.
        service = SimpleNamespace(list_entries=lambda **_: list(entries),
                                  revoke_entry=mutate("revoke"), delete_entry=mutate("delete"))
        app = App(fixture=True, services={"local_vault": service if backend is None else backend})
        app.set_auth_provider(lambda req: {
            "authenticated": req.headers.get("Test-User") is not None,
            "principal": req.headers.get("Test-User"), "profile": req.headers.get("Test-Profile"),
        })
        register(app)
        return app

    def call(app, path, *, principal="alice", profile="work", method="GET", body=None):
        status, response = app.handle(Request(method, BASE + path, {}, {
            "Test-User": principal, "Test-Profile": profile,
        }, json=body))
        assert status == 200
        assert response.headers["Cache-Control"] == "no-store"
        return json.loads(response.body)

    return build, call, quote(handle, safe="")


def test_http_vault_scope_masking_revoke_delete(vault_http):
    build, call, handle = vault_http
    app = build()
    assert call(app, "/status")["reveal_requires_user_auth"] is True
    for principal, profile in [(None, "work"), ("alice", None)]:
        with pytest.raises(ApiError) as err:
            call(app, "/entries", principal=principal, profile=profile)
        assert err.value.status == 401
    for principal, profile in [("bob", "work"), ("alice", "home")]:
        assert call(app, "/entries", principal=principal, profile=profile) == {"entries": []}
        for action in ("revoke", "delete"):
            with pytest.raises(ApiError) as err:
                call(app, f"/entries/{handle}/{action}", method="POST", principal=principal, profile=profile)
            assert err.value.status == 404
    payload = call(app, "/entries")
    assert CANARY not in json.dumps(payload)
    assert "password" not in payload["entries"][0]
    assert call(app, f"/entries/{handle}/revoke", method="POST") == {"ok": True}
    assert call(app, "/entries")["entries"][0]["status"] == "revoked"
    assert call(app, f"/entries/{handle}/delete", method="POST") == {"ok": True}
    assert call(app, "/entries") == {"entries": []}


@pytest.mark.parametrize("field", ["pan", "card_number", "Card-Number", "cvv", "cvc", "pin"])
def test_cards_reject_payment_fields_before_storage(vault_http, tmp_path, field):
    build, call, _ = vault_http
    with pytest.raises(ApiError) as err:
        call(build(), "/cards", method="POST", body={**CARD, "nested": [{field: None}]})
    assert (err.value.status, err.value.code) == (400, "SENSITIVE_PAYMENT_FIELD_FORBIDDEN")
    with pytest.raises(ApiError) as err:
        build().handle(Request("GET", BASE + "/cards", {field: [""]}, {
            "Test-User": "alice", "Test-Profile": "work",
        }))
    assert (err.value.status, err.value.code) == (400, "SENSITIVE_PAYMENT_FIELD_FORBIDDEN")
    assert not list(tmp_path.iterdir())


def test_card_metadata_projection_and_reopen(vault_http, tmp_path):
    build, call, _ = vault_http
    backend = TempStoreKeychainBackend(tmp_path / "keys")
    path = tmp_path / "vault.json"
    vault = MimiVault(backend=backend, persistence_path=path)
    app = build(vault)
    with pytest.raises(ApiError) as err:
        call(app, "/cards", method="POST", body={**CARD, "token_ref": PAN.replace(" ", "")})
    assert err.value.status == 400
    if not hasattr(vault, "store_card_reference"):
        # Standalone L-22 runs on the pre-L-10 vault. The same test exercises
        # real sealing and restart when the paired implementation is loaded.
        assert call(app, "/status")["cards_available"] is False
        with pytest.raises(ApiError) as err:
            call(app, "/cards", method="POST", body=CARD)
        assert err.value.status == 503
        assert not path.exists()
        return
    card = call(app, "/cards", method="POST", body=CARD)["card"]
    assert card == {**CARD, "network": "visa"}
    assert call(build(MimiVault(backend=backend, persistence_path=path)), "/cards") == {"cards": [card]}
    assert call(app, "/cards", profile="home") == {"cards": []}
    assert call(app, "/cards", principal="bob") == {"cards": []}
    assert path.stat().st_mode & 0o777 == 0o600
    assert CARD["token_ref"] not in path.read_text()


def test_real_vault_handle_revocation_and_delete(vault_http, tmp_path):
    build, call, _ = vault_http
    path = tmp_path / "vault.json"
    backend = TempStoreKeychainBackend(tmp_path / "keys")
    vault = MimiVault(backend=backend, persistence_path=path)
    binding = {
        "principal": "alice", "profile": "work", "account": "alice@example.test",
        "origin": "https://example.test", "scope": "password.fill", "grant_id": "local-fill",
    }
    meta = vault.store_secret(secret_value=CANARY, **binding)
    ref = quote(meta.handle, safe="")
    app = build(vault)
    assert call(app, "/entries")["entries"][0]["handle"] == meta.handle
    assert CANARY not in path.read_text()
    assert call(app, f"/entries/{ref}/revoke", method="POST") == {"ok": True}
    assert call(app, "/entries")["entries"][0]["status"] == "revoked"
    if hasattr(vault, "delete_handle"):
        assert call(app, f"/entries/{ref}/delete", method="POST") == {"ok": True}
        assert call(build(MimiVault(backend=backend, persistence_path=path)), "/entries") == {"entries": []}
        assert meta.handle not in path.read_text()
    else:
        assert call(app, "/status")["delete_available"] is False
        with pytest.raises(ApiError) as err:
            call(app, f"/entries/{ref}/delete", method="POST")
        assert err.value.status == 503


@pytest.mark.parametrize("ack", [True, False])
def test_wpe_fill_is_origin_bound_and_never_returns_readback(ack, caplog):
    async def scenario():
        backend = InMemoryWPEBackend()
        driver = WPENativeDriver(backend=backend, session_id="s")
        await driver.start()
        await driver.navigate("https://example.test/login")
        contract = PasswordInjectionContract(MimiVault())
        handle = contract.issue_password_handle(
            password=CANARY, principal="alice", profile="work", account="example",
            origin="https://example.test", field_selector="input[type=password]",
            grant_id="g", explicit_user_approval=True,
        )
        calls = []

        def native_fill(origin, selector, password):
            assert agent.handoffs.is_screenshot_blocked("s")
            assert (origin, selector, password) == (handle.origin, handle.field_selector, CANARY)
            calls.append("host-fill")
            # Emulate a page echo, independent of AT-SPI's normal password masking.
            backend.elements.append({"role": "text", "name": password, "value": password})
            if not ack:
                raise RuntimeError(password)
            return True

        agent = WPEAgentContract(
            driver, password_contract=contract, password_scope=("alice", "work"),
            password_grant=lambda ref: (handle, 1) if ref == handle.handle_id else None,
            host_fill_password=native_fill,
        )
        await driver.navigate("https://wrong.test/login")
        wrong = await agent.credential("fill_password", credential_ref=handle.handle_id)
        assert wrong["code"] == "E_GRANT_DENIED" and not calls
        await driver.navigate("https://example.test/login")
        filled = await agent.credential("fill_password", credential_ref=handle.handle_id)
        observe = await agent.observe()
        verify = await agent.verify(expected_text=CANARY)
        workspace = await agent.workspace()
        act = await agent.act("key", {"key": "Enter"})
        assert filled["status"] == ("injected" if ack else "UNKNOWN")
        assert all(row["code"] == "SENSITIVE_CAPTURE_PAUSED" for row in (observe, verify, workspace))
        assert act.get("readback") is None
        assert act["status"] == ("CONFIRMED" if ack else "UNKNOWN")
        assert CANARY not in json.dumps([filled, observe, verify, workspace, act])
        assert "type" not in [kind for kind, *_ in backend.calls]
        backend.elements.clear()
        agent.finish_password_fill()
        replay = await agent.credential("fill_password", credential_ref=handle.handle_id)
        assert replay["code"] == ("E_GRANT_REVOKED" if ack else "E_UNKNOWN_SIDE_EFFECT")
        assert calls == ["host-fill"]
        await driver.close()

    asyncio.run(scenario())
    assert CANARY not in caplog.text


def test_capture_signals_compose_and_release_independently():
    coordinator = HandoffCoordinator()
    with coordinator.sensitive_input_guard(reason="vault_reveal"):
        assert coordinator.is_screenshot_blocked("other")
        with coordinator.sensitive_input_guard(reason="payment_handoff", session_id="s"):
            assert coordinator.is_screenshot_blocked("s")
        assert coordinator.is_screenshot_blocked("s")
    assert not coordinator.is_screenshot_blocked("s")
    handoff = coordinator.request_handoff(session_id="s", reason="payment", target_url="https://example.test")
    assert coordinator.is_screenshot_blocked("s")
    assert not coordinator.is_screenshot_blocked("other")
    coordinator.cancel_handoff(handoff["handoff_id"])
    assert not coordinator.is_screenshot_blocked("s")


async def no_detector(_text):
    return []


def test_product_request_gateway_catches_payment_omitted_by_detector():
    hook = MimiPrivacyHook(detect=no_detector)
    scope = {"principal": "u", "profile": "p", "account": "a", "lineage": "l", "auth_generation": "1"}
    payload = {"messages": [{"role": "user", "content": f"Card {PAN}, CVV: 987"}]}
    _, wire, _ = hook.prepare_request(payload, scope=scope)
    assert b"987" not in wire and PAN.encode() not in wire
    with pytest.raises(PrivacyRefusal):
        hook.prepare_request({"messages": [{"role": "user", "content": f'{{"vault_secret":"{CANARY}"}}'}]}, scope=scope)

    gateway_scope = Scope("u", "p", "a", "l", 1)
    gateway = Gateway(Vault(gateway_scope), no_detector, (("PASSWORD", CANARY),))
    with pytest.raises(PrivacyRefusal):
        asyncio.run(gateway.mask_text(gateway_scope, f"Unlabeled {CANARY}"))


def test_memory_and_sse_redactors_are_irreversible_and_handle_split_canaries():
    source = f"Card {PAN}, CVV: 987, known {CANARY}"
    prepared = redact_secret_payload(
        {"text": source, "attributes": [{"cvv": 987, "cardNumber": 4111111111111111}],
         "card": {"last4": "1111", "exp_month": 9}},
        vault_literals=(CANARY,),
    )
    for secret in (PAN, "987", CANARY, "4111111111111111"):
        assert secret not in json.dumps(prepared)
    assert prepared["card"] == {"last4": "1111", "exp_month": 9}

    for split in range(len(source) + 1):
        sse = SSEStreamRestorer(SecretStreamRedactor(vault_literals=(CANARY,)))
        frames = []
        for part in (source[:split], source[split:]):
            frame = {"choices": [{"delta": {"content": part}, "finish_reason": None}]}
            frames.append(sse.feed_sse_line("data: " + json.dumps(frame) + "\n"))
        frames.append(sse.feed_sse_line("data: [DONE]\n"))
        wire = "".join(frames)
        assert all(secret not in wire for secret in (PAN, "987", CANARY))
        assert "[REDACTED]" in wire

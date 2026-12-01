"""Local committed-DB regression; software WebAuthn is not provider/hardware acceptance."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3
import threading

import pytest

from deploy.mimi_cli.account_auth import AccountAuthAuthority, AccountLinkError, SessionAuthError
from deploy.mimi_cli.tests.test_v18_account_auth_a01_a04 import (
    _make_authentication_response,
    _make_registration_response,
    _make_software_authenticator,
)


PASSPHRASE = "isolated-regression-passphrase"


@pytest.fixture
def account(tmp_path):
    path = tmp_path / "account.sqlite3"
    auth = AccountAuthAuthority(path)
    result = auth.register_local_account(username="fresh-owner", passphrase=PASSPHRASE)
    yield auth, result, path
    auth.close()


def committed_ids(path):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute(
            "SELECT identity_id FROM account_identities WHERE revoked = 0"
        )}


def assert_blocked(auth, result, identity_id):
    with pytest.raises(AccountLinkError) as exc:
        auth.unlink_identity(result.raw_session_token, identity_id=identity_id)
    assert exc.value.code == "E_CANNOT_UNLINK_LAST_IDENTITY"


def enroll(auth, result):
    priv, cred_id, attested = _make_software_authenticator()
    challenge = auth.enroll_local_passkey(result.raw_session_token)
    response = _make_registration_response(
        priv=priv, cred_id=cred_id, attested=attested,
        challenge=challenge["publicKey"]["challenge"], origin="https://mimi.local", rp_id="mimi.local",
    )
    device = auth.complete_local_passkey_enrollment(
        result.raw_session_token, challenge["challenge_id"], response,
    )
    identity = next(i for i in auth.list_identities(result.raw_session_token) if i.provider_id == "local_passkey")
    return identity, device, priv, cred_id


def test_last_password_identity_preserved_after_restart(account):
    auth, result, path = account
    assert_blocked(auth, result, result.identity.identity_id)
    assert committed_ids(path) == {result.identity.identity_id}
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM auth_audit_log WHERE event_type='identity_unlink'").fetchone()[0] == 0
    auth.close()
    with AccountAuthAuthority(path) as restarted:
        login = restarted.authenticate_local_account(username="fresh-owner", passphrase=PASSPHRASE)
        assert login.account.account_id == result.account.account_id


@pytest.mark.parametrize("remove", ["password", "passkey"])
def test_valid_unlink_multiple_identities_and_restart(account, remove):
    auth, result, path = account
    identity, _, priv, cred_id = enroll(auth, result)
    target = result.identity if remove == "password" else identity
    survivor = identity if remove == "password" else result.identity
    assert auth.unlink_identity(result.raw_session_token, identity_id=target.identity_id).revoked
    assert committed_ids(path) == {survivor.identity_id}
    auth.close()
    with AccountAuthAuthority(path) as restarted:
        if remove == "password":
            with pytest.raises(SessionAuthError):
                restarted.authenticate_local_account(username="fresh-owner", passphrase=PASSPHRASE)
            challenge = restarted.begin_local_passkey_login(account_id=result.account.account_id)
            response = _make_authentication_response(
                priv=priv, cred_id=cred_id, challenge=challenge["publicKey"]["challenge"],
                origin="https://mimi.local", rp_id="mimi.local",
            )
            login = restarted.complete_local_passkey_login(
                account_id=result.account.account_id, challenge_id=challenge["challenge_id"], response=response,
            )
        else:
            login = restarted.authenticate_local_account(username="fresh-owner", passphrase=PASSPHRASE)
        assert login.account.account_id == result.account.account_id
        assert_blocked(restarted, login, survivor.identity_id)


@pytest.mark.parametrize("backing", ["revoked", "missing", "empty_blob"])
def test_unusable_passkey_is_not_an_alternative(account, backing):
    auth, result, path = account
    _, device, _, _ = enroll(auth, result)
    if backing == "revoked":
        auth.unbind_device(result.raw_session_token, device_id=device.device_id)
    else:
        # Explicit corrupt-state fixture; only the account above is affected.
        with sqlite3.connect(path) as conn:
            if backing == "missing":
                conn.execute("DELETE FROM device_pairings WHERE device_id = ?", (device.device_id,))
            else:
                conn.execute("UPDATE device_pairings SET credential_blob_b64 = '' WHERE device_id = ?", (device.device_id,))
    assert_blocked(auth, result, result.identity.identity_id)
    assert result.identity.identity_id in committed_ids(path)


@pytest.mark.parametrize("verifier", [None, "bad", "scrypt$YQ==$Yg=="])
def test_password_identity_without_usable_verifier_is_not_an_alternative(account, verifier):
    auth, result, path = account
    identity, _, _, _ = enroll(auth, result)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE mimi_accounts SET local_secret_hash = ? WHERE account_id = ?", (verifier, result.account.account_id))
    assert_blocked(auth, result, identity.identity_id)
    assert identity.identity_id in committed_ids(path)


def test_disabled_provider_is_not_an_alternative(account):
    auth, result, _ = account
    identity, _, _, _ = enroll(auth, result)
    auth.registry.register(replace(auth.registry.get("local_passkey"), enabled=False))
    assert_blocked(auth, result, result.identity.identity_id)
    assert identity.identity_id != result.identity.identity_id


def test_concurrent_unlinks_serialize_remaining_authenticator_check(account):
    auth, result, path = account
    identity, _, _, _ = enroll(auth, result)
    other = AccountAuthAuthority(path)
    barrier = threading.Barrier(2)

    def unlink(authority, target):
        barrier.wait(timeout=5)
        try:
            authority.unlink_identity(result.raw_session_token, identity_id=target)
            return "unlinked"
        except AccountLinkError as exc:
            return exc.code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(unlink, a, i) for a, i in (
                (auth, result.identity.identity_id), (other, identity.identity_id),
            )]
            outcomes = [f.result(timeout=10) for f in futures]
        assert sorted(outcomes) == ["E_CANNOT_UNLINK_LAST_IDENTITY", "unlinked"]
        assert len(committed_ids(path)) == 1
    finally:
        other.close()


def test_public_unlink_route_reports_conflict(account):
    from server.app import App, Request
    from server.features.account_auth.feature import register
    from server.shared.transport import ApiError

    auth, result, path = account
    app = App(fixture=False, services={"account_auth": auth})
    register(app)
    request = Request("POST", "/api/features/auth/unlink", {},
                      {"Authorization": "Bearer " + result.raw_session_token},
                      json={"identity_id": result.identity.identity_id})
    with pytest.raises(ApiError) as exc:
        app.handle(request)
    assert exc.value.status == 409
    assert exc.value.code == "E_CANNOT_UNLINK_LAST_IDENTITY"
    assert committed_ids(path) == {result.identity.identity_id}

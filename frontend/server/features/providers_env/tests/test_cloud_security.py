import base64
from contextlib import closing
import json
import sqlite3
import stat
import subprocess
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import pytest

from frontend.server.app import App, RemoteAccessConfig, Request, create_server
from frontend.server.features.providers_env import environments_store
from frontend.tests.test_v18_remote_https import _make_self_signed_cert
from server.shared.transport import ApiError


def _public_pem(key):
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode('ascii')


def _add_cloud(store, tmp_path, *, ready=False):
    known_hosts = tmp_path / 'known_hosts'
    known_hosts.touch()
    store.import_cloud_pc({
        'env_id': 'cloud-test', 'host': 'cloud.example', 'username': 'mimi',
        'known_hosts_path': str(known_hosts),
    })
    if ready:
        with store._conn:
            store._conn.execute("UPDATE environments SET status = 'ready' WHERE env_id = 'cloud-test'")


def test_ssh_probe_never_attests_from_stdout_or_request(tmp_path, monkeypatch):
    monkeypatch.setattr(environments_store, 'verify_ssh_host_key_pinning', lambda *a, **kw: {'pinned': True})

    def ssh_runner(argv, *, timeout):
        return subprocess.CompletedProcess(argv, 0, 'Linux\nx86_64\n/dev/tdx_guest\ncvm_attested=1\n', '')

    with closing(environments_store.EnvironmentsStore(tmp_path / 'state', ssh_runner=ssh_runner)) as store:
        _add_cloud(store, tmp_path)
        with store._conn:
            unsafe = json.dumps({'confidential_tier': 'HARDWARE_CVM', 'is_hardware_cvm': True})
            store._conn.execute('UPDATE environments SET security_tier_json = ? WHERE env_id = ?', (unsafe, 'cloud-test'))
        assert store.get_environment('cloud-test')['security_tier']['confidential_tier'] == 'UNVERIFIED'
        for claimed_verification in (None, True):
            result = store.probe_cloud_pc('cloud-test', attestation_report_verified=claimed_verification)
            assert result['security_tier']['confidential_tier'] == 'UNVERIFIED'
            assert result['security_tier']['is_hardware_cvm'] is False


def _start_pairing(store, body):
    with pytest.raises(environments_store.EnvironmentsStoreError) as waiting:
        store.pair_cloud_pc('cloud-test', payload=body)
    assert waiting.value.code == 'WAIT_DEVICE_SIGNATURE'
    return waiting.value.details


def _response(details, key):
    signature = key.sign(base64.b64decode(details['signing_payload_b64']), ec.ECDSA(hashes.SHA256()))
    return {'challenge_id': details['challenge']['challenge_id'], 'signature': base64.urlsafe_b64encode(signature).decode()}


def test_pairing_requires_possession_and_rejects_replay(tmp_path):
    state_root = tmp_path / 'state'
    key = ec.generate_private_key(ec.SECP256R1())
    body = {'device_id': 'cloud-device', 'device_public_key_pem': _public_pem(key)}
    with closing(environments_store.EnvironmentsStore(state_root)) as store:
        _add_cloud(store, tmp_path, ready=True)
        with pytest.raises(environments_store.EnvironmentsStoreError) as no_key:
            store.pair_cloud_pc('cloud-test')
        assert no_key.value.code == 'WAIT_DEVICE_PUBLIC_KEY'
        with pytest.raises(environments_store.EnvironmentsStoreError) as install_pairing:
            store.install_cloud_pc('cloud-test', payload=body)
        assert install_pairing.value.code == 'PAIRING_REQUIRED'
        private_pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        ).decode('ascii')
        with pytest.raises(environments_store.EnvironmentsStoreError) as raw_key:
            store.pair_cloud_pc('cloud-test', payload={**body, 'device_public_key_pem': private_pem})
        assert raw_key.value.code == 'RAW_PRIVATE_KEY_FORBIDDEN'
        details = _start_pairing(store, body)
        assert store.list_state()['paired_devices'] == []
        wrong_key = ec.generate_private_key(ec.SECP256R1())
        for signing_key, code in ((wrong_key, 'PAIRING_SIGNATURE_REJECTED'), (key, 'INVALID_PAIRING_CHALLENGE')):
            with pytest.raises(environments_store.EnvironmentsStoreError) as rejected:
                store.pair_cloud_pc('cloud-test', payload={**body, **_response(details, signing_key)})
            assert rejected.value.code == code
        assert store.list_state()['paired_devices'] == []
        assert store.get_environment('cloud-test')['paired'] is False
        details = _start_pairing(store, body)
        signed = {**body, **_response(details, key)}
        assert store.pair_cloud_pc('cloud-test', payload=signed)['paired_device_id'] == 'cloud-device'
        with pytest.raises(environments_store.EnvironmentsStoreError) as replay:
            store.pair_cloud_pc('cloud-test', payload=signed)
        assert replay.value.code == 'INVALID_PAIRING_CHALLENGE'
    with closing(environments_store.EnvironmentsStore(state_root)) as restarted:
        assert restarted.get_environment('cloud-test')['paired_device_id'] == 'cloud-device'


def test_remote_token_and_shared_device_revocations_survive_restart(tmp_path):
    cert, key = _make_self_signed_cert(tmp_path)
    remote = RemoteAccessConfig(enabled=True, allowed_hosts=('localhost',), tls_cert=cert, tls_key=key)

    def start_host():
        app = App()
        app.services.update({'v18_state_root': tmp_path, 'remote_identity_for': lambda p, profile: {
            'authenticated': True, 'principal': p, 'profile': profile, 'allowed_sessions': ['kept'],
        }})
        app.register_features()
        with create_server(app, port=0, remote_config=remote):
            return app

    def issue(app, device_id):
        return app.remote_sessions.issue(principal='owner', profile='default', device_id=device_id, allowed_sessions=['kept'])

    host = start_host()
    active_token, active = issue(host, 'active-device')
    token_revoked, revoked = issue(host, 'token-only-device')
    device_token, device_session = issue(host, 'remote-retired')
    attested_token, _ = issue(host, 'cloud-retired')
    remote_only_token, remote_only = issue(host, 'remote-only-retired')
    key = ec.generate_private_key(ec.SECP256R1())
    for device_id in ('remote-retired', 'cloud-retired'):
        host.services['cloud_onboarding']._attestation.register_device(
            device_id=device_id, principal='owner', profile='default', workspace_id='ws-cloud-test',
            public_key_pem=_public_pem(key), algorithm='ecdsa-p256',
        )
    assert host.remote_sessions.revoke(principal='owner', token_id=revoked['token_id']) == [revoked['token_id']]
    assert host.remote_sessions.revoke(principal='owner', device_id='remote-retired') == [device_session['token_id']]
    assert host.remote_sessions.revoke(principal='owner', device_id='remote-only-retired') == [remote_only['token_id']]
    with closing(environments_store.EnvironmentsStore(tmp_path, cloud_manager=host.services['cloud_onboarding'])) as store:
        assert store.revoke_paired_device('cloud-retired')['device']['revoked'] is True

    restarted = start_host()
    assert restarted.remote_sessions.authenticate(active_token) == (active, None)
    for token in (token_revoked, device_token, attested_token, remote_only_token):
        with pytest.raises(ApiError) as retired:
            restarted.handle(Request('GET', '/api/remote/devices', {}, {'Authorization': f'Bearer {token}'}))
        assert (retired.value.status, retired.value.code) == (401, 'AUTH_RETIRED')
    assert restarted.services['cloud_onboarding']._attestation.get_device('remote-retired').revoked
    for device_id in ('remote-retired', 'cloud-retired', 'remote-only-retired'):
        with pytest.raises(ApiError) as retired:
            issue(restarted, device_id)
        assert retired.value.code == 'AUTH_RETIRED'
    assert issue(restarted, 'token-only-device')[0] != token_revoked

    path = tmp_path / 'remote_sessions.sqlite3'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with closing(sqlite3.connect(path)) as conn:
        state = conn.execute('SELECT state FROM remote_sessions').fetchone()[0]
    for token in (active_token, token_revoked, device_token, attested_token, remote_only_token):
        assert token not in state
        assert restarted.remote_sessions._hash_token(token) in json.loads(state)['tokens']


def test_vault_mounts_only_when_feature_is_present(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'server.features.vault.feature', None)
    index = tmp_path / 'docs' / 'worklines' / 'index.json'
    index.parent.mkdir(parents=True)
    index.write_text('{"lines": []}', encoding='utf-8')
    app = App(root=tmp_path, fixture=True)
    app.register_features()
    assert 'vault' not in app.features

    feature = tmp_path / 'server' / 'features' / 'vault' / 'feature.py'
    feature.parent.mkdir(parents=True)
    feature.write_text(
        'def register(app):\n    app.route("GET", "/api/features/vault/status")(lambda request: {"ready": True})\n',
        encoding='utf-8',
    )
    app = App(root=tmp_path, fixture=True)
    app.register_features()
    assert app.features == ['vault']
    assert app.handle(Request('GET', '/api/features/vault/status', {}, {})) == (200, {'ready': True})

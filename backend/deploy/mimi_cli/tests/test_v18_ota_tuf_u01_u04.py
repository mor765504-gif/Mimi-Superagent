"""VNext18 U01-U04 OTA / TUF end-to-end upgrade, rollback, publisher, and security tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import tarfile
import tempfile
import threading
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest

from deploy.mimi_cli.ota_client import (
    OtaClient,
    OtaClientError,
    OtaCompatibilityError,
    OtaConcurrencyError,
    OtaDiskSpaceError,
    OtaHealthCheckError,
    OtaMigrationError,
    OtaPlatformComplianceError,
    enforce_platform_ota_guard,
)
from deploy.mimi_cli.ota_publisher import (
    AdminAuthRegistry,
    OtaAuthError,
    OtaIdempotencyConflictError,
    OtaPublisher,
    OtaPublisherError,
    _load_role_keys,
)
from deploy.mimi_cli.ota_tuf import (
    Ed25519KeyPair,
    TufExpiredError,
    TufIntegrityError,
    TufMixAndMatchError,
    TufRollbackError,
    TufSignatureError,
    VerifiedTufState,
    canonical_json,
    format_utc_timestamp,
    generate_ed25519_keypair,
    parse_metadata_bytes,
    sha256_bytes,
    sign_metadata,
    verify_tuf_workflow,
)
from deploy.mimi_cli.update import ota_apply_update, ota_recover_interrupted
from deploy.mimi_cli.official_services import OfficialServicesConfigStore
from frontend.server.features.ota.feature import register as register_ota


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _start_tuf_http_server(repo_dir: Path) -> Tuple[ThreadingHTTPServer, str]:
    handler = partial(_QuietHandler, directory=str(repo_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def _build_release_dir_and_archive(
    work_dir: Path,
    *,
    version: str,
    platform: str = "darwin",
    arch: str = "arm64",
    healthy: bool = True,
    db_schema_version: int = 1,
    migration_id: str = "mig-1",
    candidate_sha: str = "cand-sha-001",
    paired_sha: str = "pair-sha-001",
    preflight_code: str | None = None,
) -> Tuple[Path, Path]:
    rel_dir = work_dir / f"src-{version}-{'good' if healthy else 'bad'}"
    if rel_dir.exists():
        shutil.rmtree(rel_dir)
    rel_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": version,
        "platform": platform,
        "arch": arch,
        "candidate_sha": candidate_sha,
        "paired_sha": paired_sha,
        "db_schema_version": db_schema_version,
        "migration_id": migration_id,
    }
    (rel_dir / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    if healthy:
        health_code = (
            "import json, sys\n"
            f"print(json.dumps({{'status': 'healthy', 'version': {version!r}}}))\n"
        )
    else:
        health_code = (
            "import json, sys\n"
            f"print(json.dumps({{'status': 'unhealthy', 'version': {version!r}, 'reason': 'injected_probe_failure'}}))\n"
            "sys.exit(1)\n"
        )
    (rel_dir / "health.py").write_text(health_code, encoding="utf-8")
    if preflight_code is not None:
        (rel_dir / "preflight.py").write_text(preflight_code, encoding="utf-8")

    archive_path = work_dir / f"mimi-{version}-{platform}-{arch}-{'good' if healthy else 'bad'}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tf:
        for file_path in sorted(rel_dir.rglob("*")):
            tf.add(file_path, arcname=str(file_path.relative_to(rel_dir)))
    return rel_dir, archive_path


def _make_publisher_env(tmp_path: Path) -> Tuple[OtaPublisher, AdminAuthRegistry, Dict[str, Path]]:
    repo_dir = tmp_path / "tuf_repo"
    state_dir = tmp_path / "publisher_state"
    offline_keys = tmp_path / "offline_root_vault"
    online_keys = tmp_path / "online_signing_vault"
    auth = AdminAuthRegistry()
    auth.register(
        "release-bot",
        "admin-secret-token-xyz",
        ("repo:init", "release:publish", "channel:promote", "rollout:manage", "channel:pause", "release:revoke", "root:rotate"),
    )
    auth.register("viewer-only", "viewer-token-123", ("release:read",))
    pub = OtaPublisher(
        repo_dir=repo_dir,
        state_dir=state_dir,
        offline_keys_dir=offline_keys,
        online_keys_dir=online_keys,
        auth_registry=auth,
    )
    pub.initialize_repo(actor="release-bot", token="admin-secret-token-xyz", idempotency_key="init-1")
    return pub, auth, {
        "repo_dir": repo_dir,
        "state_dir": state_dir,
        "offline_keys": offline_keys,
        "online_keys": online_keys,
    }


def test_full_u04_http_drill_n_to_n1_bad_n2_rollback_to_n1_then_good_n2(tmp_path: Path) -> None:
    """Real ThreadingHTTPServer N -> N+1 -> bad N+2 auto-rollback to N+1 -> good N+2 drill."""
    pub, _, dirs = _make_publisher_env(tmp_path)
    server, repo_url = _start_tuf_http_server(dirs["repo_dir"])
    try:
        artifacts_work = tmp_path / "build"
        artifacts_work.mkdir()

        # Bootstrap client at N = 1.0.0 with active tasks and Pure plugin
        n_dir, _ = _build_release_dir_and_archive(
            artifacts_work, version="1.0.0", db_schema_version=1, migration_id="mig-v1"
        )
        client = OtaClient(
            install_root=tmp_path / "client_install",
            repo_urls=[repo_url],
            channel="alpha",
            platform="darwin",
            arch="arm64",
            instance_id="inst-alpha-01",
        )
        client.bootstrap_installation(
            version="1.0.0",
            release_dir=n_dir,
            trusted_root_bytes=(dirs["repo_dir"] / "metadata" / "root.json").read_bytes(),
            db_schema_version=1,
            migration_id="mig-v1",
        )
        client.store.add_task(
            task_id="task-executed-001",
            status="completed",
            payload={"kind": "daily_brief"},
            effect_idempotency_key="eff-001",
            external_effect_state="executed",
        )
        client.store.add_task(
            task_id="task-pending-002",
            status="queued",
            payload={"kind": "memo_sync"},
            effect_idempotency_key="eff-002",
            external_effect_state="pending",
        )
        client.store.register_pure_plugin(
            plugin_id="pure-reader",
            version="1.0.0",
            config={"mode": "strict"},
            state={"cursor": 42},
        )

        # Publish N+1 (1.1.0) to internal and promote to alpha
        _, n1_archive = _build_release_dir_and_archive(
            artifacts_work,
            version="1.1.0",
            healthy=True,
            db_schema_version=2,
            migration_id="mig-v2",
            candidate_sha="cand-110",
            paired_sha="pair-110",
        )
        pub.publish_release(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="pub-110",
            artifact_path=n1_archive,
            version="1.1.0",
            channel="internal",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-110",
            paired_sha="pair-110",
            min_compatible_version="1.0.0",
            db_schema_version=2,
            migration_id="mig-v2",
            release_notes="N+1 release",
        )
        pub.promote_channel(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="prom-110-alpha",
            version="1.1.0",
            from_channel="internal",
            to_channel="alpha",
            platform="darwin",
            arch="arm64",
        )

        # Upgrade N -> N+1
        res_n1 = client.apply_update()
        assert res_n1["status"] == "updated"
        assert res_n1["active_version"] == "1.1.0"
        assert res_n1["health"]["status"] == "healthy"
        assert client.current_version() == "1.1.0"
        assert client.store.schema_info() == (2, "mig-v2")
        assert client.store.dispatch_mode() == "active"
        assert res_n1["recovery"]["tasks_count"] == 2
        assert res_n1["recovery"]["plugins_count"] == 1
        snap_ts_after_n1 = (dirs["repo_dir"] / "metadata" / "timestamp.json").read_bytes()

        # Publish bad N+2 (1.2.0) directly to alpha (health probe fails)
        _, bad_n2_archive = _build_release_dir_and_archive(
            artifacts_work,
            version="1.2.0",
            healthy=False,
            db_schema_version=3,
            migration_id="mig-v3-bad",
            candidate_sha="cand-120-bad",
            paired_sha="pair-120-bad",
        )
        pub.publish_release(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="pub-120-bad",
            artifact_path=bad_n2_archive,
            version="1.2.0",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-120-bad",
            paired_sha="pair-120-bad",
            min_compatible_version="1.1.0",
            db_schema_version=3,
            migration_id="mig-v3-bad",
            release_notes="Bad N+2 release",
        )

        # Attempt N+1 -> bad N+2: must auto-rollback cleanly to N+1 (1.1.0) and restore schema 2
        res_bad = client.apply_update()
        assert res_bad["status"] == "rolled_back"
        assert res_bad["active_version"] == "1.1.0"
        assert res_bad["failed_version"] == "1.2.0"
        assert client.current_version() == "1.1.0"
        assert client.store.schema_info() == (2, "mig-v2")
        assert client.store.dispatch_mode() == "active"
        assert res_bad["recovery"]["tasks_count"] == 2
        assert res_bad["recovery"]["plugins_count"] == 1

        # Crash-loop guard: re-running apply_update against same bad N+2 does not re-install it
        res_skip = client.apply_update()
        assert res_skip["status"] == "up_to_date"
        assert res_skip["active_version"] == "1.1.0"

        # CRITICAL TUF invariant: rollback NEVER weakened TUF anti-rollback!
        # Replaying older N+1 timestamp metadata must still be rejected.
        trusted_after_rollback = client._load_trusted_tuf_state()
        with pytest.raises(TufRollbackError):
            verify_tuf_workflow(
                trusted_after_rollback,
                timestamp_bytes=snap_ts_after_n1,
                snapshot_bytes=(dirs["repo_dir"] / "metadata" / "snapshot.json").read_bytes(),
                targets_bytes=(dirs["repo_dir"] / "metadata" / "targets.json").read_bytes(),
            )

        # Publish good N+2 (1.2.0 fixed artifact with new sha256)
        _, good_n2_archive = _build_release_dir_and_archive(
            artifacts_work,
            version="1.2.0",
            healthy=True,
            db_schema_version=3,
            migration_id="mig-v3-good",
            candidate_sha="cand-120-good",
            paired_sha="pair-120-good",
        )
        pub.publish_release(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="pub-120-good",
            artifact_path=good_n2_archive,
            version="1.2.0",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="cand-120-good",
            paired_sha="pair-120-good",
            min_compatible_version="1.1.0",
            db_schema_version=3,
            migration_id="mig-v3-good",
            release_notes="Fixed good N+2 release",
        )

        # Upgrade N+1 -> good N+2 succeeds and recovers all tasks & Pure plugin
        res_good = client.apply_update()
        assert res_good["status"] == "updated"
        assert res_good["active_version"] == "1.2.0"
        assert client.current_version() == "1.2.0"
        assert client.store.schema_info() == (3, "mig-v3-good")
        assert res_good["recovery"]["tasks_count"] == 2
        assert res_good["recovery"]["plugins_count"] == 1
        tasks_by_id = {t["task_id"]: t for t in res_good["recovery"]["tasks"]}
        assert tasks_by_id["task-executed-001"]["external_effect_state"] == "executed"
        assert tasks_by_id["task-pending-002"]["status"] == "queued"
    finally:
        server.shutdown()
        server.server_close()


def test_ios_platform_compliance_guard_refuses_ota(tmp_path: Path) -> None:
    """iOS native builds must refuse self-OTA with APP_STORE_TESTFLIGHT_MANAGED."""
    with pytest.raises(OtaPlatformComplianceError) as exc_info:
        enforce_platform_ota_guard("ios")
    assert exc_info.value.code == "APP_STORE_TESTFLIGHT_MANAGED"

    ios_client = OtaClient(
        install_root=tmp_path / "ios_root",
        repo_urls=["http://127.0.0.1:9999"],
        platform="iOS",
        arch="arm64",
    )
    for fn in (ios_client.check_for_update, ios_client.apply_update):
        with pytest.raises(OtaPlatformComplianceError) as err:
            fn()
        assert err.value.code == "APP_STORE_TESTFLIGHT_MANAGED"


def test_negative_security_attacks_tuf_and_client(tmp_path: Path) -> None:
    """Reject tampered artifact, tampered metadata, freeze/expiry, rollback, mix-and-match, unauthorized key."""
    pub, _, dirs = _make_publisher_env(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    n_dir, _ = _build_release_dir_and_archive(build, version="1.0.0")
    _, n1_archive = _build_release_dir_and_archive(build, version="1.1.0", db_schema_version=2)

    pub.publish_release(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="pub-110",
        artifact_path=n1_archive,
        version="1.1.0",
        channel="alpha",
        platform="darwin",
        arch="arm64",
        candidate_sha="c1",
        paired_sha="p1",
        min_compatible_version="1.0.0",
        db_schema_version=2,
        migration_id="mig-2",
        release_notes="v1.1.0",
    )

    # Save snapshot of v2 metadata before publishing v3
    meta_dir = dirs["repo_dir"] / "metadata"
    ts_v2 = (meta_dir / "timestamp.json").read_bytes()
    snap_v2 = (meta_dir / "snapshot.json").read_bytes()
    targets_v2 = (meta_dir / "targets.json").read_bytes()

    _, n2_archive = _build_release_dir_and_archive(build, version="1.2.0", db_schema_version=2)
    pub.publish_release(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="pub-120",
        artifact_path=n2_archive,
        version="1.2.0",
        channel="alpha",
        platform="darwin",
        arch="arm64",
        candidate_sha="c2",
        paired_sha="p2",
        min_compatible_version="1.0.0",
        db_schema_version=2,
        migration_id="mig-2",
        release_notes="v1.2.0",
    )
    ts_v3 = (meta_dir / "timestamp.json").read_bytes()
    snap_v3 = (meta_dir / "snapshot.json").read_bytes()
    targets_v3 = (meta_dir / "targets.json").read_bytes()
    root_bytes = (meta_dir / "root.json").read_bytes()

    trusted_v3 = verify_tuf_workflow(
        VerifiedTufState(root=parse_metadata_bytes(root_bytes)),
        timestamp_bytes=ts_v3,
        snapshot_bytes=snap_v3,
        targets_bytes=targets_v3,
    )

    # 1. Tampered metadata
    tampered = json.loads(targets_v3.decode("utf-8"))
    tampered["signed"]["version"] = 999
    with pytest.raises(TufSignatureError):
        verify_tuf_workflow(
            trusted_v3,
            timestamp_bytes=ts_v3,
            snapshot_bytes=snap_v3,
            targets_bytes=canonical_json(tampered),
        )

    # 2. Expired timestamp / freeze attack
    future_now = datetime.now(timezone.utc) + timedelta(days=30)
    with pytest.raises(TufExpiredError):
        verify_tuf_workflow(
            trusted_v3,
            timestamp_bytes=ts_v3,
            snapshot_bytes=snap_v3,
            targets_bytes=targets_v3,
            now=future_now,
        )

    # 3. Rollback to older metadata (v2 served to v3 client)
    with pytest.raises(TufRollbackError):
        verify_tuf_workflow(
            trusted_v3,
            timestamp_bytes=ts_v2,
            snapshot_bytes=snap_v2,
            targets_bytes=targets_v2,
        )

    # 4. Mix-and-match snapshot attack (v3 timestamp + v2 snapshot, or v3 snapshot + v2 targets)
    with pytest.raises(TufMixAndMatchError):
        verify_tuf_workflow(
            VerifiedTufState(root=parse_metadata_bytes(root_bytes)),
            timestamp_bytes=ts_v3,
            snapshot_bytes=snap_v2,
            targets_bytes=targets_v2,
        )
    with pytest.raises(TufMixAndMatchError):
        verify_tuf_workflow(
            VerifiedTufState(root=parse_metadata_bytes(root_bytes)),
            timestamp_bytes=ts_v3,
            snapshot_bytes=snap_v3,
            targets_bytes=targets_v2,
        )

    # 5. Unauthorized signer key
    rogue_key = generate_ed25519_keypair()
    rogue_targets = sign_metadata(parse_metadata_bytes(targets_v3)["signed"], [rogue_key])
    with pytest.raises(TufSignatureError):
        verify_tuf_workflow(
            VerifiedTufState(root=parse_metadata_bytes(root_bytes)),
            timestamp_bytes=ts_v3,
            snapshot_bytes=snap_v3,
            targets_bytes=canonical_json(rogue_targets),
        )

    # 6. Tampered artifact bytes over HTTP server
    server, repo_url = _start_tuf_http_server(dirs["repo_dir"])
    try:
        client = OtaClient(
            install_root=tmp_path / "client_sec",
            repo_urls=[repo_url],
            channel="alpha",
            platform="darwin",
            arch="arm64",
        )
        client.bootstrap_installation(
            version="1.0.0",
            release_dir=n_dir,
            trusted_root_bytes=root_bytes,
        )
        candidate = client.check_for_update()
        assert candidate is not None and candidate.custom["version"] == "1.2.0"

        # Flip 1 byte in the published tar.gz on server
        served_artifact = dirs["repo_dir"] / "targets" / candidate.target_name
        raw_art = bytearray(served_artifact.read_bytes())
        raw_art[-1] ^= 0xFF
        served_artifact.write_bytes(bytes(raw_art))

        with pytest.raises(TufIntegrityError):
            client.download_update(candidate)
        assert client.current_version() == "1.0.0"
    finally:
        server.shutdown()
        server.server_close()


def test_root_rotation_threshold_and_negative_rotation(tmp_path: Path) -> None:
    """Root rotation v1 -> v2 requires threshold of BOTH v1 and v2; threshold=2 rejects duplicate sigs."""
    repo_dir = tmp_path / "tuf_rot_repo"
    pub_auth = AdminAuthRegistry()
    pub_auth.register("admin", "tok-1", ("repo:init", "root:rotate", "release:publish"))
    pub = OtaPublisher(
        repo_dir=repo_dir,
        state_dir=tmp_path / "rot_state",
        offline_keys_dir=tmp_path / "rot_offline",
        online_keys_dir=tmp_path / "rot_online",
        auth_registry=pub_auth,
    )
    pub.initialize_repo(
        actor="admin",
        token="tok-1",
        idempotency_key="init",
        root_key_count=2,
        root_threshold=2,
    )
    v1_root_bytes = (repo_dir / "metadata" / "1.root.json").read_bytes()

    # Rotate root v1 -> v2
    rot = pub.rotate_root_keys(
        actor="admin",
        token="tok-1",
        idempotency_key="rot-1",
        new_root_key_count=2,
        new_root_threshold=2,
        rotate_online_roles=("targets",),
    )
    assert rot["root_version"] == 2
    v2_root_bytes = (repo_dir / "metadata" / "2.root.json").read_bytes()
    ts_bytes = (repo_dir / "metadata" / "timestamp.json").read_bytes()
    snap_bytes = (repo_dir / "metadata" / "snapshot.json").read_bytes()
    targets_bytes = (repo_dir / "metadata" / "targets.json").read_bytes()

    # Valid rotation succeeds
    verified = verify_tuf_workflow(
        VerifiedTufState(root=parse_metadata_bytes(v1_root_bytes)),
        root_rotations=[v2_root_bytes],
        timestamp_bytes=ts_bytes,
        snapshot_bytes=snap_bytes,
        targets_bytes=targets_bytes,
    )
    assert verified.root["signed"]["version"] == 2

    # Missing v1 signature on v2 root fails
    v2_obj = parse_metadata_bytes(v2_root_bytes)
    v1_keyids = set(parse_metadata_bytes(v1_root_bytes)["signed"]["roles"]["root"]["keyids"])
    only_v2_sigs = {
        "signatures": [s for s in v2_obj["signatures"] if s["keyid"] not in v1_keyids],
        "signed": v2_obj["signed"],
    }
    with pytest.raises(TufSignatureError):
        verify_tuf_workflow(
            VerifiedTufState(root=parse_metadata_bytes(v1_root_bytes)),
            root_rotations=[canonical_json(only_v2_sigs)],
            timestamp_bytes=ts_bytes,
            snapshot_bytes=snap_bytes,
            targets_bytes=targets_bytes,
        )

    # Duplicate signature from same v1 key cannot satisfy threshold=2
    v1_obj = parse_metadata_bytes(v1_root_bytes)
    dup_v1 = {
        "signatures": [v1_obj["signatures"][0], v1_obj["signatures"][0]],
        "signed": v1_obj["signed"],
    }
    with pytest.raises(TufSignatureError):
        verify_tuf_workflow(
            VerifiedTufState(root=dup_v1),
            timestamp_bytes=ts_bytes,
            snapshot_bytes=snap_bytes,
            targets_bytes=targets_bytes,
        )

    # Skipped root version (v1 -> v3) fails
    v3_signed = dict(v2_obj["signed"], version=3)
    bad_v3 = {"signatures": v2_obj["signatures"], "signed": v3_signed}
    with pytest.raises(TufRollbackError):
        verify_tuf_workflow(
            VerifiedTufState(root=parse_metadata_bytes(v1_root_bytes)),
            root_rotations=[canonical_json(bad_v3)],
            timestamp_bytes=ts_bytes,
            snapshot_bytes=snap_bytes,
            targets_bytes=targets_bytes,
        )


def test_publisher_key_isolation_auth_idempotency_rollout_pause(tmp_path: Path) -> None:
    """Verify offline root isolation, admin auth, audit scrub, idempotency, rollout, pause/resume."""
    pub, _, dirs = _make_publisher_env(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    _, arch_v11 = _build_release_dir_and_archive(build, version="1.1.0", db_schema_version=1)

    # Offline root key must NOT be needed during normal publish!
    # Temporarily move offline_keys away to prove publish_release never loads root private key.
    offline_backup = tmp_path / "offline_temporarily_unmounted"
    dirs["offline_keys"].rename(offline_backup)
    try:
        res1 = pub.publish_release(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="pub-110",
            artifact_path=arch_v11,
            version="1.1.0",
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha="c11",
            paired_sha="p11",
            min_compatible_version="1.0.0",
            db_schema_version=1,
            migration_id="mig-1",
            release_notes="notes",
            rollout_percentage=0,
            allowlist=["allowed-instance"],
        )
        assert res1["idempotent_replay"] is False
    finally:
        offline_backup.rename(dirs["offline_keys"])

    # Idempotent replay returns cached response without bumping versions
    res2 = pub.publish_release(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="pub-110",
        artifact_path=arch_v11,
        version="1.1.0",
        channel="alpha",
        platform="darwin",
        arch="arm64",
        candidate_sha="c11",
        paired_sha="p11",
        min_compatible_version="1.0.0",
        db_schema_version=1,
        migration_id="mig-1",
        release_notes="notes",
        rollout_percentage=0,
        allowlist=["allowed-instance"],
    )
    assert res2["idempotent_replay"] is True
    assert res2["metadata_versions"] == res1["metadata_versions"]

    # Same idempotency_key with different params fails
    with pytest.raises(OtaIdempotencyConflictError):
        pub.publish_release(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="pub-110",
            artifact_path=arch_v11,
            version="1.1.0",
            channel="stable",
            platform="darwin",
            arch="arm64",
            candidate_sha="c11",
            paired_sha="p11",
            min_compatible_version="1.0.0",
            db_schema_version=1,
            migration_id="mig-1",
            release_notes="notes",
        )

    # Admin auth rejection
    with pytest.raises(OtaAuthError):
        pub.pause_channel(
            actor="viewer-only",
            token="viewer-token-123",
            idempotency_key="pause-1",
            channel="alpha",
        )
    with pytest.raises(OtaAuthError):
        pub.pause_channel(
            actor="release-bot",
            token="wrong-token",
            idempotency_key="pause-2",
            channel="alpha",
        )

    # Verify audit log & repo_dir contain NO private key material or raw admin tokens
    audit_text = (dirs["state_dir"] / "audit.jsonl").read_text(encoding="utf-8")
    assert "admin-secret-token-xyz" not in audit_text
    assert "private" not in audit_text
    for p in dirs["repo_dir"].rglob("*"):
        if p.is_file() and p.suffix == ".json":
            txt = p.read_text(encoding="utf-8")
            assert '"private"' not in txt
            assert "admin-secret-token-xyz" not in txt

    # Allowlist rollout check using file:// URL (zero central account, offline mirror)
    n_dir, _ = _build_release_dir_and_archive(build, version="1.0.0")
    root_bytes = (dirs["repo_dir"] / "metadata" / "root.json").read_bytes()
    file_url = dirs["repo_dir"].as_uri()

    c_denied = OtaClient(
        install_root=tmp_path / "inst_denied",
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        instance_id="unlisted-instance",
    )
    c_denied.bootstrap_installation(version="1.0.0", release_dir=n_dir, trusted_root_bytes=root_bytes)
    assert c_denied.check_for_update() is None

    c_allowed = OtaClient(
        install_root=tmp_path / "inst_allowed",
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        instance_id="allowed-instance",
    )
    c_allowed.bootstrap_installation(version="1.0.0", release_dir=n_dir, trusted_root_bytes=root_bytes)
    cand = c_allowed.check_for_update()
    assert cand is not None and cand.custom["version"] == "1.1.0"

    # Pause alpha channel -> allowlisted client now receives None
    pub.pause_channel(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="pause-alpha",
        channel="alpha",
    )
    assert c_allowed.check_for_update() is None

    # Resume alpha channel -> eligible again
    pub.resume_channel(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="resume-alpha",
        channel="alpha",
    )
    assert c_allowed.check_for_update() is not None


def test_client_concurrency_disk_space_crash_recovery_auto_toggle_and_update_hook(tmp_path: Path) -> None:
    """Verify concurrency lock, disk space guard, crash recovery, auto_update toggle, and update.py hook."""
    pub, _, dirs = _make_publisher_env(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    n_dir, _ = _build_release_dir_and_archive(build, version="1.0.0")
    _, arch_11 = _build_release_dir_and_archive(build, version="1.1.0", db_schema_version=2, migration_id="mig-2")
    pub.publish_release(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="pub-11",
        artifact_path=arch_11,
        version="1.1.0",
        channel="alpha",
        platform="darwin",
        arch="arm64",
        candidate_sha="c11",
        paired_sha="p11",
        min_compatible_version="1.0.0",
        db_schema_version=2,
        migration_id="mig-2",
        release_notes="v1.1.0",
    )
    root_bytes = (dirs["repo_dir"] / "metadata" / "root.json").read_bytes()
    file_url = dirs["repo_dir"].as_uri()

    # 1. Insufficient disk space rejected before download
    low_disk_client = OtaClient(
        install_root=tmp_path / "low_disk",
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        disk_usage_fn=lambda _p: SimpleNamespace(total=1000, used=900, free=100),
    )
    low_disk_client.bootstrap_installation(version="1.0.0", release_dir=n_dir, trusted_root_bytes=root_bytes)
    with pytest.raises(OtaDiskSpaceError):
        low_disk_client.apply_update()

    # 2. Concurrent duplicate update rejected under ota.lock
    conc_client = OtaClient(
        install_root=tmp_path / "conc_client",
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
    )
    conc_client.bootstrap_installation(version="1.0.0", release_dir=n_dir, trusted_root_bytes=root_bytes)
    staged = conc_client.download_update(conc_client.check_for_update())
    with conc_client._update_lock():
        with pytest.raises(OtaConcurrencyError):
            conc_client.install_update(staged)

    # 3. Power/process interruption after switch -> recover_interrupted_update rolls back to 1.0.0
    conc_client.store.add_task(
        task_id="t-crash-1",
        status="running",
        payload={"step": 2},
        effect_idempotency_key="eff-crash-1",
        external_effect_state="unknown",
    )
    with pytest.raises(OtaClientError, match="simulated_power_interruption"):
        conc_client.install_update(staged, simulate_crash_before_health=True)
    rec = ota_recover_interrupted(
        conc_client.install_root,
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
    )
    assert rec is not None
    assert rec["status"] == "rolled_back"
    assert rec["active_version"] == "1.0.0"
    assert conc_client.current_version() == "1.0.0"
    assert conc_client.store.schema_info() == (1, "init-v1")
    assert rec["recovery"]["tasks_count"] == 1

    # 4. auto_update=False skips automatic apply, manual=True succeeds via update.py hook
    toggle_client = OtaClient(
        install_root=tmp_path / "toggle_client",
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        auto_update=False,
    )
    toggle_client.bootstrap_installation(version="1.0.0", release_dir=n_dir, trusted_root_bytes=root_bytes)
    skipped = ota_apply_update(
        toggle_client.install_root,
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        manual=False,
    )
    assert skipped["status"] == "skipped"
    assert skipped["reason"] == "auto_update_disabled"

    applied = ota_apply_update(
        toggle_client.install_root,
        repo_urls=[file_url],
        channel="alpha",
        platform="darwin",
        arch="arm64",
        manual=True,
    )
    assert applied["status"] == "updated"
    assert applied["active_version"] == "1.1.0"

    # 5. Irreversible schema downgrade refused
    with pytest.raises(OtaMigrationError):
        toggle_client.store.apply_forward_migration(1, "downgrade-1")


def test_mirror_fallback_stable_promotion_min_compat_and_endless_data(tmp_path: Path) -> None:
    """Verify mirror fallback, alpha->stable promotion, min_compatible_version, and endless-data guard."""
    pub, _, dirs = _make_publisher_env(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    n_dir, _ = _build_release_dir_and_archive(build, version="1.0.0")
    _, arch_20 = _build_release_dir_and_archive(build, version="2.0.0", db_schema_version=2, migration_id="mig-2")

    pub.publish_release(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="pub-20",
        artifact_path=arch_20,
        version="2.0.0",
        channel="alpha",
        platform="linux",
        arch="x86_64",
        candidate_sha="c20",
        paired_sha="p20",
        min_compatible_version="1.5.0",
        db_schema_version=2,
        migration_id="mig-2",
        release_notes="requires 1.5.0+",
    )
    pub.promote_channel(
        actor="release-bot",
        token="admin-secret-token-xyz",
        idempotency_key="prom-20-stable",
        version="2.0.0",
        from_channel="alpha",
        to_channel="stable",
        platform="linux",
        arch="x86_64",
    )
    # Invalid reverse promotion stable -> alpha must fail
    with pytest.raises(OtaPublisherError):
        pub.promote_channel(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key="prom-bad",
            version="2.0.0",
            from_channel="stable",
            to_channel="alpha",
            platform="linux",
            arch="x86_64",
        )

    server, repo_url = _start_tuf_http_server(dirs["repo_dir"])
    try:
        root_bytes = (dirs["repo_dir"] / "metadata" / "root.json").read_bytes()

        # First URL unreachable -> falls back to second mirror URL
        old_client = OtaClient(
            install_root=tmp_path / "old_linux",
            repo_urls=["http://127.0.0.1:1", repo_url],
            channel="stable",
            platform="linux",
            arch="x86_64",
        )
        old_client.bootstrap_installation(version="1.0.0", release_dir=n_dir, trusted_root_bytes=root_bytes)
        with pytest.raises(OtaCompatibilityError):
            old_client.check_for_update()

        # Compatible 1.5.0 client discovers 2.0.0 via fallback mirror
        compat_dir, _ = _build_release_dir_and_archive(build, version="1.5.0", platform="linux", arch="x86_64")
        compat_client = OtaClient(
            install_root=tmp_path / "compat_linux",
            repo_urls=["http://127.0.0.1:1", repo_url],
            channel="stable",
            platform="linux",
            arch="x86_64",
        )
        compat_client.bootstrap_installation(version="1.5.0", release_dir=compat_dir, trusted_root_bytes=root_bytes)
        cand = compat_client.check_for_update()
        assert cand is not None and cand.custom["version"] == "2.0.0"

        # Endless-data attack: append extra bytes beyond declared length on server
        served_artifact = dirs["repo_dir"] / "targets" / cand.target_name
        served_artifact.write_bytes(served_artifact.read_bytes() + b"ENDLESS_PADDING" * 100)
        with pytest.raises(TufIntegrityError) as exc_info:
            compat_client.download_update(cand)
        assert exc_info.value.code == "target_length_exceeded"
    finally:
        server.shutdown()
        server.server_close()


def test_check_for_update_discovers_newer_despite_historical_targets(tmp_path: Path) -> None:
    """Repo containing 1.8.0, 1.8.1, 1.8.2 lets a 1.8.1 client discover 1.8.2 instead of raising on 1.8.0."""
    pub, _, dirs = _make_publisher_env(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    _, arc_180 = _build_release_dir_and_archive(build, version="1.8.0")
    dir_181, arc_181 = _build_release_dir_and_archive(build, version="1.8.1")
    _, arc_182 = _build_release_dir_and_archive(build, version="1.8.2")

    for ver, arc in (("1.8.0", arc_180), ("1.8.1", arc_181), ("1.8.2", arc_182)):
        pub.publish_release(
            actor="release-bot",
            token="admin-secret-token-xyz",
            idempotency_key=f"pub-{ver}",
            artifact_path=arc,
            version=ver,
            channel="alpha",
            platform="darwin",
            arch="arm64",
            candidate_sha=f"c-{ver}",
            paired_sha=f"p-{ver}",
            min_compatible_version="1.8.0",
            db_schema_version=1,
            migration_id="mig-1",
            release_notes=f"release {ver}",
        )

    server, repo_url = _start_tuf_http_server(dirs["repo_dir"])
    try:
        root_bytes = (dirs["repo_dir"] / "metadata" / "root.json").read_bytes()
        client = OtaClient(
            install_root=tmp_path / "client_181",
            repo_urls=[repo_url],
            channel="alpha",
            platform="darwin",
            arch="arm64",
        )
        client.bootstrap_installation(version="1.8.1", release_dir=dir_181, trusted_root_bytes=root_bytes)
        cand = client.check_for_update()
        assert cand is not None and cand.custom["version"] == "1.8.2"

        # When installed version exceeds every target in repo (1.9.0 > 1.8.2), downgrade still raises.
        dir_190, _ = _build_release_dir_and_archive(build, version="1.9.0")
        higher_client = OtaClient(
            install_root=tmp_path / "client_190",
            repo_urls=[repo_url],
            channel="alpha",
            platform="darwin",
            arch="arm64",
        )
        higher_client.bootstrap_installation(version="1.9.0", release_dir=dir_190, trusted_root_bytes=root_bytes)
        with pytest.raises(OtaCompatibilityError) as err:
            higher_client.check_for_update()
        assert err.value.code == "downgrade_rejected"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def ota_installation(tmp_path: Path):
    publisher, _, dirs = _make_publisher_env(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    baseline, _ = _build_release_dir_and_archive(build, version="1.0.0")
    client = OtaClient(
        install_root=tmp_path / "client",
        repo_urls=[dirs["repo_dir"].as_uri()],
        channel="alpha",
        platform="darwin",
        arch="arm64",
    )
    client.bootstrap_installation(
        version="1.0.0", release_dir=baseline,
        trusted_root_bytes=(publisher.metadata_dir / "root.json").read_bytes(),
    )
    return client, publisher, build


def _publish_candidate(publisher, build, version, *, schema=2, **archive_options):
    migration = f"mig-{schema}"
    _, archive = _build_release_dir_and_archive(
        build, version=version, db_schema_version=schema, migration_id=migration, **archive_options,
    )
    return publisher.publish_release(
        actor="release-bot", token="admin-secret-token-xyz", idempotency_key=f"publish-{version}",
        artifact_path=archive, version=version, channel="alpha", platform="darwin", arch="arm64",
        candidate_sha="cand-sha-001", paired_sha="pair-sha-001", min_compatible_version="1.0.0",
        db_schema_version=schema, migration_id=migration, release_notes=version,
    )


@pytest.mark.parametrize("role", ["timestamp", "snapshot", "targets"])
@pytest.mark.parametrize("replay", ["lower_version", "changed_same_version"])
def test_tuf_role_floors_survive_root_rotation(ota_installation, role, replay):
    client, publisher, build = ota_installation
    _publish_candidate(publisher, build, "1.1.0")
    trusted = client.sync_tuf_metadata()
    publisher.rotate_root_keys(actor="release-bot", token="admin-secret-token-xyz", idempotency_key="root-only")
    metadata = publisher.metadata_dir
    rotated_root = (metadata / "2.root.json").read_bytes()

    chain = {}
    child = None
    for name in ("targets", "snapshot", "timestamp"):
        signed = parse_metadata_bytes((metadata / f"{name}.json").read_bytes())["signed"]
        if name == role:
            prior = getattr(trusted, name)["signed"]
            signed["version"] = prior["version"] - (replay == "lower_version")
            signed["x_test_revision"] = "different"
        if child is not None:
            child_name, version, raw = child
            signed["meta"][f"{child_name}.json"] = {
                "version": version, "length": len(raw), "hashes": {"sha256": sha256_bytes(raw)},
            }
        raw = canonical_json(sign_metadata(signed, _load_role_keys(publisher.online_keys_dir, name)))
        chain[f"{name}_bytes"] = raw
        child = (name, signed["version"], raw)

    code = "rollback_detected" if replay == "lower_version" else "version_reused"
    with pytest.raises(TufRollbackError, match=f"{role}_{code}"):
        verify_tuf_workflow(trusted, root_rotations=[rotated_root], **chain)
    if replay == "lower_version" and role != "timestamp":
        partial_state = replace(trusted, **{role: None})
        with pytest.raises(TufRollbackError, match=f"{role}_{code}"):
            verify_tuf_workflow(partial_state, root_rotations=[rotated_root], **chain)

    # A real root-only publication retains the floors and advances changed metadata.
    advanced = client.sync_tuf_metadata()
    assert advanced.root["signed"]["version"] == 2
    assert advanced.targets["signed"]["version"] > trusted.targets["signed"]["version"]
    restarted = OtaClient(install_root=client.install_root, repo_urls=client.repo_urls)
    assert restarted._load_trusted_tuf_state() == advanced


def test_preflight_failure_blocks_switch_and_isolates_candidate(ota_installation):
    client, publisher, build = ota_installation
    probe = (
        "from pathlib import Path\n"
        "import sqlite3, sys\n"
        "root = Path(sys.argv[2])\n"
        "with sqlite3.connect(root / 'data' / 'ota_tasks.sqlite3') as conn:\n"
        "    conn.execute('DELETE FROM tasks')\n"
        "assert (root / 'current' / 'manifest.json').is_file()\n"
        "sys.exit(23)\n"
    )
    _publish_candidate(publisher, build, "1.1.0", preflight_code=probe)
    client.store.add_task(task_id="pending", status="queued", payload={}, effect_idempotency_key="pending-1")
    initial_link = client.current_link.readlink()
    with pytest.raises(OtaHealthCheckError, match="preflight_failed.*rc=23"):
        client.apply_update()
    assert client.current_link.readlink() == initial_link
    assert not client.previous_link.is_symlink()
    assert not client.journal_path.exists()
    assert client.store.dispatch_mode() == "active"
    assert client.store.schema_info() == (1, "init-v1")
    assert client.store.verify_recovery_readback({})["tasks_count"] == 1
    assert client.check_for_update() is None
    assert json.loads(client.history_path.read_text().splitlines()[-1])["event"] == "preflight_failed"

    _publish_candidate(publisher, build, "1.1.1")
    assert client.apply_update()["active_version"] == "1.1.1"


def _record_upgrade_activity(client):
    with sqlite3.connect(client.store.db_path) as conn:
        conn.execute("INSERT INTO effect_receipts VALUES ('send-1', 'confirmed')")
        conn.execute("INSERT INTO revocations VALUES ('delegation-1', 7)")
        conn.execute("UPDATE business_revisions SET revision=12 WHERE id='draft-1'")
    client.store.add_task(
        task_id="upgrade-task", status="completed", payload={},
        effect_idempotency_key="send-1", external_effect_state="confirmed",
    )


def _seed_business_state(client):
    with sqlite3.connect(client.store.db_path) as conn:
        conn.executescript("""
            CREATE TABLE effect_receipts (id TEXT PRIMARY KEY, state TEXT);
            CREATE TABLE revocations (id TEXT PRIMARY KEY, revision INTEGER);
            CREATE TABLE business_revisions (id TEXT PRIMARY KEY, revision INTEGER);
            INSERT INTO business_revisions VALUES ('draft-1', 11);
        """)


def _assert_upgrade_activity(client):
    with sqlite3.connect(client.store.db_path) as conn:
        assert conn.execute("SELECT * FROM effect_receipts").fetchall() == [("send-1", "confirmed")]
        assert conn.execute("SELECT * FROM revocations").fetchall() == [("delegation-1", 7)]
        assert conn.execute("SELECT id, revision FROM business_revisions").fetchall() == [("draft-1", 12)]
    assert client.store.verify_recovery_readback({})["tasks"][0]["effect_idempotency_key"] == "send-1"


@pytest.mark.parametrize("entrypoint", ["api", "legacy_cli"])
def test_emergency_rollback_preserves_live_state_pure_and_tuf_revocation(ota_installation, entrypoint, capsys):
    client, publisher, build = ota_installation
    _seed_business_state(client)
    settings_root = client.data_dir / "settings"
    settings = OfficialServicesConfigStore(settings_root)
    pure_source = Path(__file__).resolve().parents[3] / "plugins" / "mimi-pure" / "mimi_pure.py"
    runpy.run_path(str(pure_source))["MimiPurePlugin"]().enable(settings)
    user_settings = settings.config_path.read_bytes()

    _publish_candidate(publisher, build, "1.1.0")
    assert client.apply_update()["status"] == "updated"
    assert OfficialServicesConfigStore(settings_root).config_path.read_bytes() == user_settings
    _record_upgrade_activity(client)
    revoked = publisher.revoke_release(
        actor="release-bot", token="admin-secret-token-xyz", idempotency_key="revoke",
        version="1.1.0", channel="alpha", platform="darwin", arch="arm64",
    )
    before = client.sync_tuf_metadata()
    audit_before = publisher.audit_log_path.read_bytes()
    ota_audit_before = client.history_path.read_bytes()
    if entrypoint == "api":
        routes = {}
        app = SimpleNamespace(
            services={"ota_client": client},
            route=lambda method, path: lambda handler: routes.setdefault((method, path), handler),
        )
        register_ota(app)
        rollback = routes["POST", "/api/features/ota/rollback"]
        result = rollback(SimpleNamespace(fixture=False, auth={"authenticated": True, "principal": "test-owner"}))
    else:
        from deploy.mimi_cli.__main__ import _run_ota_subcommand

        assert _run_ota_subcommand(["rollback", "--root", str(client.install_root)]) == 0
        result = json.loads(capsys.readouterr().out)

    assert result["status"] == "rolled_back"
    assert client.current_version() == "1.0.0"
    assert client.store.schema_info() == (1, "init-v1")
    _assert_upgrade_activity(client)
    reopened = OfficialServicesConfigStore(settings_root)
    assert reopened.config_path.read_bytes() == user_settings
    presentation = reopened.get_surface_presentation("model_settings_balance", existing_t0_user=True)
    assert presentation["pure_mode_enabled"]
    assert presentation["show_account_billing_access"]
    assert not presentation["show_purchase_prompt"]
    assert client._load_trusted_tuf_state() == before
    for role in ("root", "timestamp", "snapshot", "targets"):
        assert parse_metadata_bytes((client.tuf_dir / f"{role}.json").read_bytes()) == getattr(before, role)
    assert before.targets["signed"]["targets"][revoked["target_name"]]["custom"]["rollout"]["revoked"]
    assert publisher.audit_log_path.read_bytes() == audit_before
    assert client.history_path.read_bytes().startswith(ota_audit_before)
    assert client.check_for_update() is None


def test_incompatible_partial_fault_requires_forward_fix_without_losing_state(ota_installation):
    client, publisher, build = ota_installation
    _seed_business_state(client)
    _publish_candidate(publisher, build, "1.1.0")

    def interrupted_migration(store, custom):
        store.apply_forward_migration(custom["db_schema_version"], custom["migration_id"])
        _record_upgrade_activity(client)
        with sqlite3.connect(store.db_path) as conn:
            conn.execute("ALTER TABLE business_revisions ADD COLUMN note TEXT")
        raise RuntimeError("interrupted after durable writes")

    client._migration_fn = interrupted_migration
    result = client.apply_update()
    assert result["status"] == "forward_fix_required"
    assert client.current_version() == "1.0.0"
    assert client.store.schema_info() == (2, "mig-2")
    assert client.store.dispatch_mode() == "draining"
    assert client.check_for_update() is None

    client._migration_fn = None
    _publish_candidate(publisher, build, "1.1.1")
    assert client.apply_update()["active_version"] == "1.1.1"
    assert client.store.dispatch_mode() == "active"
    with sqlite3.connect(client.store.db_path) as conn:
        assert conn.execute("SELECT note FROM business_revisions").fetchall() == [(None,)]
    _assert_upgrade_activity(client)


def test_revocation_blocks_previously_downloaded_candidate(ota_installation, monkeypatch):
    from deploy.mimi_cli import ota_client

    client, publisher, build = ota_installation
    _publish_candidate(publisher, build, "1.1.0")
    staged = client.download_update(client.check_for_update())
    publisher.revoke_release(
        actor="release-bot", token="admin-secret-token-xyz", idempotency_key="revoke",
        version="1.1.0", channel="alpha", platform="darwin", arch="arm64",
    )
    atomic_write = ota_client._atomic_write_bytes

    def interrupt_snapshot_write(path, data, mode=0o644):
        if path == client.tuf_dir / "snapshot.json":
            raise OSError("interrupted TUF persistence")
        atomic_write(path, data, mode)

    with monkeypatch.context() as patch:
        patch.setattr(ota_client, "_atomic_write_bytes", interrupt_snapshot_write)
        with pytest.raises(OSError, match="interrupted TUF persistence"):
            client.sync_tuf_metadata()

    with pytest.raises(OtaClientError, match="trusted_chain_incomplete"):
        client.install_update(staged)
    client.sync_tuf_metadata()
    with pytest.raises(OtaCompatibilityError, match="staged_release_untrusted"):
        client.install_update(staged)
    assert client.current_version() == "1.0.0"
    assert client.store.dispatch_mode() == "active"


def test_interrupted_emergency_rollback_recovers_without_rewinding_data(ota_installation, monkeypatch):
    from deploy.mimi_cli import ota_client

    client, publisher, build = ota_installation
    _seed_business_state(client)
    _publish_candidate(publisher, build, "1.1.0")
    assert client.apply_update()["status"] == "updated"
    _record_upgrade_activity(client)

    def interrupted(_target, _link):
        raise OSError("injected interruption before symlink swap")

    with monkeypatch.context() as patch:
        patch.setattr(ota_client, "_atomic_symlink", interrupted)
        with pytest.raises(OSError, match="injected interruption"):
            client.emergency_rollback()

    restarted = OtaClient(install_root=client.install_root, repo_urls=client.repo_urls)
    assert restarted.recover_interrupted_update()["status"] == "rolled_back"
    assert restarted.recover_interrupted_update() is None
    assert restarted.current_version() == "1.0.0"
    _assert_upgrade_activity(restarted)

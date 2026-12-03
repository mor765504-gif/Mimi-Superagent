"""Regression tests for the VNext18 ASC boundary and Xcode Cloud hook."""

from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from deploy.mimi_cli import apple_asc_config as asc


@pytest.fixture
def key_path(tmp_path):
    path = tmp_path / "AuthKey_TEST.p8"
    path.write_text("fixture key data", encoding="utf-8")
    path.chmod(0o600)
    return path


@pytest.fixture
def asc_env(key_path):
    return {
        "PATH": "/test/bin",
        "ASC_KEY_ID": "test-key-id",
        "ASC_ISSUER_ID": "test-issuer-id",
        "ASC_PRIVATE_KEY_PATH": str(key_path),
    }


@pytest.mark.parametrize(
    ("prefix", "key_id_suffix"),
    [
        ("ASC", "KEY_ID"),
        ("APP_STORE_CONNECT", "API_KEY_ID"),
        ("APPLE_APP_STORE_CONNECT", "KEY_ID"),
        ("APPLE_CONNECT", "KEY_ID"),
    ],
)
def test_resolves_all_four_env_schemas(prefix, key_id_suffix, key_path):
    env = {
        "PATH": "",
        f"{prefix}_{key_id_suffix}": "key-id",
        f"{prefix}_ISSUER_ID": "issuer-id",
        f"{prefix}_PRIVATE_KEY_PATH": str(key_path),
    }
    result = asc.resolve_asc_credentials(env)
    assert result.source == prefix
    assert (result.key_id, result.issuer_id, result.private_key_path) == (
        "key-id", "issuer-id", str(key_path)
    )
    for secret in (result.key_id, result.issuer_id, result.private_key_path):
        assert secret not in repr(result)
        assert secret not in json.dumps(result.to_safe_dict())


def test_legacy_private_key_variable_accepts_pem_or_path(key_path):
    env = {
        "PATH": "",
        "APPLE_APP_STORE_CONNECT_KEY_ID": "legacy-id",
        "APPLE_APP_STORE_CONNECT_ISSUER_ID": "legacy-issuer",
        "APPLE_APP_STORE_CONNECT_PRIVATE_KEY": str(key_path),
    }
    assert asc.resolve_asc_credentials(env).private_key_path == str(key_path)
    pem = "-----BEGIN PRIVATE KEY-----\nprivate fixture\n-----END PRIVATE KEY-----"
    env["APPLE_APP_STORE_CONNECT_PRIVATE_KEY"] = pem
    result = asc.resolve_asc_credentials(env)
    assert result.private_key == pem
    assert "private fixture" not in repr(result)
    assert result.to_safe_dict()["private_key"] == "[redacted]"


def test_supports_legacy_early_access_pairing(key_path):
    result = asc.resolve_asc_credentials({
        "PATH": "",
        "APPLE_CONNECT_KEY_ID": "legacy-id",
        "APPLE_CONNECT_ISSUER_ID": "legacy-issuer",
        "ASC_PRIVATE_KEY_PATH": str(key_path),
    })
    assert result.source == "APPLE_CONNECT"
    assert result.private_key_path == str(key_path)


def test_supports_local_testflight_default_key_path(tmp_path):
    key = tmp_path / ".appstoreconnect/private_keys/AuthKey_LOCAL123.p8"
    key.parent.mkdir(parents=True)
    key.write_text("fixture", encoding="utf-8")
    key.chmod(0o600)
    result = asc.resolve_asc_credentials({
        "PATH": "",
        "HOME": str(tmp_path),
        "APP_STORE_CONNECT_API_KEY_ID": "LOCAL123",
        "APP_STORE_CONNECT_ISSUER_ID": "local-issuer",
    })
    assert result.private_key_path == str(key)


def test_complete_canonical_schema_wins_and_ids_stay_together(asc_env):
    env = {**asc_env, "PATH": "", "APPLE_CONNECT_KEY_ID": "legacy-key",
           "APPLE_CONNECT_ISSUER_ID": "legacy-issuer",
           "APPLE_CONNECT_PRIVATE_KEY_PATH": asc_env["ASC_PRIVATE_KEY_PATH"]}
    assert asc.resolve_asc_credentials(env).source == "ASC"
    del env["ASC_ISSUER_ID"]
    assert asc.resolve_asc_credentials(env).source == "APPLE_CONNECT"
    del env["APPLE_CONNECT_KEY_ID"]
    with pytest.raises(asc.AscConfigurationError, match="Incomplete"):
        asc.resolve_asc_credentials(env)


def test_explicit_empty_env_does_not_inherit_credentials(monkeypatch, asc_env):
    for name, value in asc_env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(asc.AscConfigurationError, match="credentials unavailable"):
        asc.resolve_asc_credentials({})
    assert asc.resolve_asc_credentials().source == "ASC"


@pytest.mark.parametrize("mode", [0o644, 0o660, 0o000])
def test_rejects_unsafe_or_unreadable_permissions(asc_env, key_path, mode):
    key_path.chmod(mode)
    with pytest.raises(asc.AscConfigurationError, match="0600") as caught:
        asc.resolve_asc_credentials(asc_env)
    assert str(key_path) not in str(caught.value)
    assert key_path.stat().st_mode & 0o777 == mode


def test_read_only_secret_mount_warns_without_disclosing_the_path(asc_env, key_path):
    key_path.chmod(0o400)
    with pytest.warns(UserWarning, match="0600") as seen:
        assert asc.resolve_asc_credentials(asc_env).source == "ASC"
    assert str(key_path) not in str(seen[0].message)


@pytest.mark.parametrize("invalid_kind", ["missing", "directory", "wrong suffix", "empty"])
def test_invalid_key_path_fails_closed(asc_env, key_path, invalid_kind):
    if invalid_kind == "directory":
        key_path.unlink()
        key_path.mkdir()
    elif invalid_kind == "missing":
        key_path.unlink()
    elif invalid_kind == "empty":
        key_path.write_text("")
    else:
        wrong_suffix = key_path.with_suffix(".txt")
        key_path.rename(wrong_suffix)
        asc_env["ASC_PRIVATE_KEY_PATH"] = str(wrong_suffix)
    with pytest.raises(asc.AscConfigurationError, match="private key"):
        asc.resolve_asc_credentials(asc_env)


@pytest.fixture
def fake_asc(monkeypatch):
    monkeypatch.setattr(asc.shutil, "which", lambda *_args, **_kwargs: "/test/bin/asc")
    calls = []
    outcomes = {
        ("auth", "doctor"): {
            "summary": {"errors": 0},
            "sections": [{"title": "Storage", "checks": [
                {"status": "ok", "message": "System keychain is available"},
            ]}],
        },
        ("auth", "status"): {"credentials": []},
    }

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        outcome = outcomes[tuple(argv[1:3])]
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, tuple):
            code, payload = outcome
        else:
            code, payload = 0, json.dumps(outcome)
        return subprocess.CompletedProcess(argv, code, payload, "SECRET child stderr")

    monkeypatch.setattr(asc.subprocess, "run", run)
    return calls, outcomes


def test_keychain_priority_and_pinned_profile(fake_asc, asc_env):
    calls, outcomes = fake_asc
    outcomes[("auth", "status")] = {"credentials": [
        {"name": "default", "keyId": "old", "isDefault": True, "storedIn": "keychain"},
        {"name": "selected", "keyId": "private-keychain-id", "storedIn": "keychain"},
    ]}
    outcomes[("builds", "list")] = {"data": []}
    asc_env.update(ASC_PROFILE="selected", ASC_BEARER_TOKEN_COMMAND="ignored",
                   ASC_CONFIG_PATH="/some/other/config.json")
    result = asc.resolve_asc_credentials(asc_env)
    assert result.source == "keychain"
    assert result.profile == "selected"
    assert "private-keychain-id" not in json.dumps(result.to_safe_dict())
    assert asc.AscCliClient(asc_env).builds_list("mimi") == {"data": []}
    assert [argv[1:3] for argv, _ in calls] == [
        ["auth", "doctor"], ["auth", "status"],
        ["auth", "doctor"], ["auth", "status"], ["builds", "list"],
    ]
    for _, kwargs in calls:
        assert "ASC_KEY_ID" not in kwargs["env"]
        assert "ASC_BEARER_TOKEN_COMMAND" not in kwargs["env"]
        assert kwargs["env"]["ASC_PROFILE"] == "selected"
    assert calls[-1][1]["env"]["ASC_CONFIG_PATH"] != asc_env["ASC_CONFIG_PATH"]


@pytest.mark.parametrize("storage", ["config: /path/to/config.json", None])
def test_no_keychain_credential_uses_explicit_env(fake_asc, asc_env, storage):
    _, outcomes = fake_asc
    if storage:
        outcomes[("auth", "status")]["credentials"].append({
            "name": "default", "keyId": "old", "isDefault": True, "storedIn": storage,
        })
    assert asc.resolve_asc_credentials(asc_env).source == "ASC"
    with pytest.raises(asc.AscConfigurationError, match="unavailable"):
        asc.resolve_asc_credentials({"PATH": "/test/bin"})


@pytest.mark.parametrize("doctor", [(0, "invalid"), {"summary": {"errors": 1}}, (1, "secret")])
def test_failed_doctor_falls_back_to_explicit_env(fake_asc, asc_env, doctor):
    calls, outcomes = fake_asc
    outcomes[("auth", "doctor")] = doctor
    assert asc.resolve_asc_credentials(asc_env).source == "ASC"
    assert calls[0][0][1:] == ["auth", "doctor", "--output", "json"]
    assert len(calls) == 1


def test_cli_is_required_for_operations(asc_env):
    asc_env["PATH"] = "/no/asc/here"
    with pytest.raises(asc.AscConfigurationError, match="CLI is unavailable"):
        asc.AscCliClient(asc_env)


def test_cli_dispatch_binds_arguments_and_env(fake_asc, key_path, tmp_path):
    calls, outcomes = fake_asc
    for operation in (("builds", "list"), ("builds", "upload"),
                      ("testflight", "testers"), ("xcode-cloud", "run")):
        outcomes[operation] = {"data": []}
    env = {
        "PATH": "/test/bin",
        "APPLE_CONNECT_KEY_ID": "legacy-id",
        "APPLE_CONNECT_ISSUER_ID": "legacy-issuer",
        "APPLE_CONNECT_PRIVATE_KEY_PATH": str(key_path),
        "ASC_PROFILE": "unrelated",
        "ASC_BEARER_TOKEN": "secret-token",
    }
    ipa = tmp_path / "Mimi Release.ipa"
    ipa.touch()
    pkg = tmp_path / "Mimi Release.pkg"
    pkg.touch()
    client = asc.AscCliClient(env, timeout=23)
    client.builds_list("Mimi")
    client.builds_upload("Mimi", ipa)
    client.builds_upload("Mimi", pkg)
    client.testflight_invite("Mimi", "group-1", "test@example.invalid")
    client.xcode_cloud_run("Mimi", "Release", "@env:NOT_A_REFERENCE")
    expected = [
        ["builds", "list", "--app=Mimi", "--paginate"],
        ["builds", "upload", "--app=Mimi", f"--ipa={ipa}"],
        ["builds", "upload", "--app=Mimi", f"--pkg={pkg}"],
        ["testflight", "testers", "add", "--app=Mimi", "--group=group-1",
         "--email=test@example.invalid"],
        ["xcode-cloud", "run", "--app=Mimi", "--workflow=Release",
         "--branch=@@env:NOT_A_REFERENCE"],
    ]
    for (argv, kwargs), operation in zip(calls[2:], expected, strict=True):
        assert argv == ["/test/bin/asc", *operation, "--output", "json"]
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["timeout"] == 23
        child = kwargs["env"]
        assert child["ASC_BYPASS_KEYCHAIN"] == "1"
        assert child["ASC_KEY_ID"] == "legacy-id"
        assert child["ASC_ISSUER_ID"] == "legacy-issuer"
        assert child["ASC_PRIVATE_KEY_PATH"] == str(key_path)
        assert not Path(child["ASC_CONFIG_PATH"]).exists()
        assert not {"ASC_PROFILE", "ASC_BEARER_TOKEN", "APPLE_CONNECT_KEY_ID"} & child.keys()


def test_key_permissions_rechecked_at_dispatch(fake_asc, asc_env, key_path):
    calls, _ = fake_asc
    client = asc.AscCliClient(asc_env)
    key_path.chmod(0o644)
    with pytest.raises(asc.AscConfigurationError, match="0600"):
        client.builds_list("Mimi")
    assert len(calls) == 2


@pytest.mark.parametrize("outcome", [
    (2, "SECRET stdout"),
    (0, "SECRET stdout"),
    (0, '{"errors":[{"detail":"SECRET stdout"}]}'),
    subprocess.TimeoutExpired(["asc", "SECRET argv"], 1, output="SECRET"),
])
def test_cli_failure_is_redacted_and_never_retried(fake_asc, asc_env, outcome):
    calls, outcomes = fake_asc
    outcomes[("testflight", "testers")] = outcome
    client = asc.AscCliClient(asc_env)
    with pytest.raises(asc.AscCliError) as caught:
        client.testflight_invite("app", "group", "person@example.invalid")
    assert "SECRET" not in str(caught.value)
    assert "person@example.invalid" not in str(caught.value)
    assert len(calls) == 3


@pytest.mark.parametrize("status", ["Accepted", "Rejected", "In Progress"])
def test_notarization_requires_acceptance_before_stapling(fake_asc, asc_env, tmp_path, status):
    calls, outcomes = fake_asc
    dmg = tmp_path / "Mimi.dmg"
    dmg.touch()
    outcomes[("notarization", "submit")] = {"data": {
        "id": "submission-id", "attributes": {"status": status},
    }}
    outcomes[("notarization", "staple")] = {"stapled": True, "validated": True}
    client = asc.AscCliClient(asc_env)
    if status == "Accepted":
        result = client.notarization_submit_and_validate(dmg)
        assert result["ticket"]["validated"] is True
        assert calls[-1][0][1:-2] == ["notarization", "staple", f"--file={dmg}", "--confirm"]
        submit_call = calls[-2]
    else:
        with pytest.raises(asc.AscCliError, match="did not report acceptance"):
            client.notarization_submit_and_validate(dmg)
        submit_call = calls[-1]
    assert submit_call[0][1:-2] == ["notarization", "submit", f"--file={dmg}", "--wait"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Xcode Cloud hook uses macOS plutil")
@pytest.mark.parametrize("layout", ["ios", "backend/ios"])
@pytest.mark.parametrize("scenario", ["baseline", "missing asset", "broken build number",
                                     "missing pins", "pinned", "resolution failure"])
def test_post_clone_hook(tmp_path, layout, scenario):
    ios = tmp_path / layout
    script = ios / "ci_scripts/ci_post_clone.sh"
    bundler = ios / "scripts/bundle_assets.sh"
    pbx = ios / "Mimi.xcodeproj/project.pbxproj"
    info = ios / "Mimi/Info.plist"
    repo_lockfile = REPO_ROOT / "ios/Mimi.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
    for path in (script, bundler, pbx, info):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "ios" / path.relative_to(ios), path)
    if repo_lockfile.is_file() and scenario not in {"missing pins", "pinned", "resolution failure"}:
        dst_lock = pbx.parent / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
        dst_lock.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo_lockfile, dst_lock)
    frontend = tmp_path / "frontend"
    asset = frontend / "web/shell/main.js"
    asset.parent.mkdir(parents=True)
    (frontend / "index.html").write_text('<script type="module" src="/web/shell/main.js"></script>')
    if scenario != "missing asset":
        asset.write_text("export {};")
    if scenario in {"missing pins", "pinned", "resolution failure"}:
        packages = [
            "https://github.com/devicekit/DeviceKit.git",
            "https://github.com/SFSafeSymbols/SFSafeSymbols",
        ]
        # Add the package objects in OpenStep syntax, preserving the build settings.
        refs = "".join(
            f'package-{i} = {{isa = XCRemoteSwiftPackageReference; repositoryURL = "{url}"; }};\n'
            for i, url in enumerate(packages)
        )
        pbx.write_text(pbx.read_text().replace("objects = {", "objects = {\n" + refs, 1))
        if scenario != "missing pins":
            lockfile = pbx.parent / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
            lockfile.parent.mkdir(parents=True)
            lockfile.write_text(json.dumps({"version": 2, "pins": [
                {"location": url.removesuffix(".git"), "state": {"revision": "a" * 40}}
                for url in packages
            ]}))

    xcodebuild = tmp_path / "xcodebuild"
    xcodebuild.write_text("""#!/bin/bash
case "$1" in
  -version) echo 'Xcode fixture' ;;
  -showsdks) echo 'iOS fixture -sdk iphoneos18.5' ;;
  -resolvePackageDependencies)
    printf '%s\\n' "$@" > "$XCODE_ARGS"
    exit "$XCODE_EXIT"
    ;;
  *) exit 1 ;;
esac
""")
    xcodebuild.chmod(0o755)
    log = tmp_path / "xcode-args"
    result = subprocess.run(
        ["bash", script],
        env={**os.environ, "PATH": f"{tmp_path}:/usr/bin:/bin", "CI_XCODE_CLOUD": "TRUE",
             "CI_BUILD_NUMBER": "wrong" if scenario == "broken build number" else "42",
             "XCODE_ARGS": str(log), "XCODE_EXIT": "1" if scenario == "resolution failure" else "0"},
        capture_output=True, text=True, timeout=30,
    )
    errors = {
        "missing asset": "missing or invalid staged WebAssets resource",
        "broken build number": "CI_BUILD_NUMBER must be a positive integer",
        "missing pins": "remote Swift packages require a committed Package.resolved",
        "resolution failure": "Mimi Swift package resolution failed",
    }
    if scenario in errors:
        assert result.returncode != 0
        assert errors[scenario] in result.stderr
        assert plistlib.loads(info.read_bytes())["CFBundleVersion"] != "42"
        return
    assert result.returncode == 0, result.stderr
    assert "preparation complete" in result.stdout
    assert plistlib.loads(info.read_bytes())["CFBundleVersion"] == "42"
    assert set(re.findall(r"CURRENT_PROJECT_VERSION = ([^;]+);", pbx.read_text())) == {"42"}
    args = log.read_text().splitlines()
    assert args[:5] == ["-resolvePackageDependencies", "-project", str(pbx.parent.resolve()),
                        "-scheme", "Mimi"]
    has_remote_pkgs = "XCRemoteSwiftPackageReference" in pbx.read_text()
    assert ("-onlyUsePackageVersionsFromResolvedFile" in args) == (scenario == "pinned" or has_remote_pkgs)

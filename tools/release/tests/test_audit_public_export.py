"""Unit and integration tests for tools/release/audit_public_export.py."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

from tools.release.audit_public_export import (
    PINNED_MIKA_COMMIT,
    audit_export_tree,
    main as audit_cli_main,
    render_trilingual_readme_templates,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_clean_export_tree(tmp_path: Path, *, include_android: bool = True) -> Path:
    export_dir = tmp_path / "mimi-public-export"
    export_dir.mkdir()
    (export_dir / "LICENSE").write_text(
        "MIT License\n\nCopyright (c) 2026 Mimi Contributors\n\nPermission is hereby granted, free of charge...",
        encoding="utf-8",
    )
    render_trilingual_readme_templates(export_dir)

    # Copy actual sanitized android_phone_agent adapter, reconciled ios/, & android host skeleton into candidate!
    shutil.copytree(
        REPO_ROOT / "adapters" / "android_phone_agent",
        export_dir / "adapters" / "android_phone_agent",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(
        REPO_ROOT / "ios",
        export_dir / "ios",
        ignore=shutil.ignore_patterns("build", "*.ipa"),
    )
    if include_android:
        shutil.copytree(
            REPO_ROOT / "android",
            export_dir / "android",
            ignore=shutil.ignore_patterns("build", ".gradle"),
        )
    return export_dir


def test_clean_allowlisted_export_with_real_android_and_adapter_passes(tmp_path: Path) -> None:
    export_dir = _make_clean_export_tree(tmp_path, include_android=True)
    report_path = tmp_path / "report.json"
    exit_code = audit_cli_main([str(export_dir), "--report-json", str(report_path)])
    assert exit_code == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["finding_count"] == 0
    assert report["checks"]["trilingual_readme"] == "PASS"
    assert report["checks"]["license_and_third_party_notices"] == "PASS"
    assert report["checks"]["no_unverified_experimental_default_on"] == "PASS"


def test_detects_private_home_path_and_private_repo_url(tmp_path: Path) -> None:
    export_dir = _make_clean_export_tree(tmp_path)
    leaked_home = "/" + "Users" + "/" + "jeon" + "choi" + "/Dev/secret"
    (export_dir / "notes.md").write_text(
        f"Local debug path: {leaked_home}\nRepo: https://github.com/example/assisthub.git\n",
        encoding="utf-8",
    )
    report = audit_export_tree(export_dir)
    codes = {f.code for f in report.findings}
    assert report.passed is False
    assert "PRIVATE_MACOS_HOME_PATH" in codes
    assert "PRIVATE_REPO_URL" in codes


def test_detects_git_history_sqlite_env_and_secrets(tmp_path: Path) -> None:
    export_dir = _make_clean_export_tree(tmp_path)
    (export_dir / ".git").mkdir()
    (export_dir / "state.sqlite3").write_bytes(b"SQLite format 3\x00")
    (export_dir / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (export_dir / "leak.py").write_text(
        'KEY = "' + "sk-proj-" + "A1B2C3D4E5F6G7H8I9J0K1L2" + '"\n'
        + "-----BEGIN " + "RSA PRIVATE KEY-----\n",
        encoding="utf-8",
    )
    # .env.example should NOT trigger FORBIDDEN_ENV_FILE
    (export_dir / ".env.example").write_text("MIMI_PORT=8080\n", encoding="utf-8")

    report = audit_export_tree(export_dir)
    codes = {f.code for f in report.findings}
    assert report.passed is False
    assert "PRIVATE_GIT_HISTORY" in codes
    assert "FORBIDDEN_ARTIFACT_EXTENSION" in codes
    assert "FORBIDDEN_ENV_FILE" in codes
    assert "OPENAI_STYLE_KEY" in codes
    assert "PEM_PRIVATE_KEY" in codes
    assert not any(".env.example" in f.path for f in report.findings)


def test_detects_unverified_experimental_flag_defaulted_on(tmp_path: Path) -> None:
    export_dir = _make_clean_export_tree(tmp_path)
    (export_dir / "config.py").write_text(
        "ANDROID_PHONE_AGENT_DEFAULT_ENABLED: bool = True\n",
        encoding="utf-8",
    )
    report = audit_export_tree(export_dir)
    assert report.passed is False
    assert any(f.code == "EXPERIMENTAL_ANDROID_DEFAULT_ON" for f in report.findings)


def test_detects_missing_mika_attribution_and_missing_trilingual_readme(tmp_path: Path) -> None:
    export_dir = _make_clean_export_tree(tmp_path, include_android=True)
    # Strip Mika pinned SHA from THIRD_PARTY_NOTICES.md and remove Traditional Chinese README.
    notices = (export_dir / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    (export_dir / "THIRD_PARTY_NOTICES.md").write_text(
        notices.replace(PINNED_MIKA_COMMIT, "UNPINNED"),
        encoding="utf-8",
    )
    (export_dir / "README.zh-TW.md").unlink()

    report = audit_export_tree(export_dir)
    codes = {f.code for f in report.findings}
    assert report.passed is False
    assert "MISSING_MIKA_ATTRIBUTION" in codes
    assert "MISSING_TRILINGUAL_README" in codes

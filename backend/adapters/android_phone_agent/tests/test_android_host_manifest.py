"""Static structural & security invariant tests for the canonical android/ host skeleton."""
from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[3]
ANDROID_DIR = REPO_ROOT / "android"

FORBIDDEN_PERMISSIONS = (
    "android.permission.READ_SMS",
    "android.permission.RECEIVE_SMS",
    "android.permission.SEND_SMS",
    "android.permission.CALL_PHONE",
    "android.permission.READ_CALL_LOG",
    "android.permission.ANSWER_PHONE_CALLS",
    "android.permission.RECORD_AUDIO",
    "android.permission.BIND_NOTIFICATION_LISTENER_SERVICE",
    "android.permission.QUERY_ALL_PACKAGES",
)


def test_android_manifest_least_privilege_and_valid_xml() -> None:
    manifest_path = ANDROID_DIR / "app" / "src" / "main" / "AndroidManifest.xml"
    assert manifest_path.is_file()
    tree = ET.parse(manifest_path)
    root = tree.getroot()
    android_ns = "{http://schemas.android.com/apk/res/android}"

    declared_perms = {
        elem.attrib.get(f"{android_ns}name", "")
        for elem in root.findall("uses-permission")
    }
    for forbidden in FORBIDDEN_PERMISSIONS:
        assert forbidden not in declared_perms, f"Forbidden permission found: {forbidden}"

    app_elem = root.find("application")
    assert app_elem is not None
    assert app_elem.attrib.get(f"{android_ns}allowBackup") == "false"
    assert app_elem.attrib.get(f"{android_ns}usesCleartextTraffic") == "false"


def test_android_tokens_and_no_mika_branding_or_asr_ui() -> None:
    tokens_kt = (
        ANDROID_DIR / "app/src/main/kotlin/com/mimi/android/agent/theme/MimiTokens.kt"
    ).read_text(encoding="utf-8")
    assert "0xFF5C7CF6" in tokens_kt
    assert "0xFF72246C" in tokens_kt
    assert "0xFFF2F3F7" in tokens_kt
    assert "0xFF000000" in tokens_kt

    screen_kt = (
        ANDROID_DIR / "app/src/main/kotlin/com/mimi/android/agent/ui/MimiDeviceAgentScreen.kt"
    ).read_text(encoding="utf-8")
    assert "Mimi Device Agent" in screen_kt
    assert "STOP & REVOKE" in screen_kt
    assert "SpeechRecognizer" not in screen_kt
    assert "AudioRecord" not in screen_kt


def test_kotlin_policy_mirrors_qq_wechat_hard_denial() -> None:
    enforcer_kt = (
        ANDROID_DIR / "app/src/main/kotlin/com/mimi/android/agent/policy/DevicePolicyEnforcer.kt"
    ).read_text(encoding="utf-8")
    assert '"com.tencent.mobileqq"' in enforcer_kt
    assert '"com.tencent.mm"' in enforcer_kt
    assert "PROTECTED_SURFACE_REFUSED" in enforcer_kt
    assert "GRANT_REVOKED" in enforcer_kt


def test_upstream_reference_and_notice_pinned_apache2() -> None:
    upstream_md = (ANDROID_DIR / "UPSTREAM_REFERENCE.md").read_text(encoding="utf-8")
    notice = (ANDROID_DIR / "NOTICE").read_text(encoding="utf-8")
    pinned_sha = "834f331afdd5f4d3e063da2fb49d13a3dac8fac7"
    assert pinned_sha in upstream_md
    assert "Apache License 2.0" in upstream_md
    assert "Copyright 2026 wangzan101" in upstream_md
    assert pinned_sha in notice
    assert "Copyright 2026 wangzan101" in notice

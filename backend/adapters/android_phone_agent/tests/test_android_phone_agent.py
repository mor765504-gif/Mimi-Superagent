"""Unit & security policy tests for Mimi Android Phone Agent adapter.

NOTE: These tests exercise the Python policy engine, state machine, capability/v1
tool contract, and an explicit in-memory test double. They do NOT satisfy physical
Android hardware acceptance gates A01-A12 (which remain NOT_RUN / WAIT_HOST until
Android SDK, Gradle, ADB, and a physical Android device are available).
"""
from __future__ import annotations

import pytest

from adapters.android_phone_agent import (
    ANDROID_PHONE_AGENT_DEFAULT_ENABLED,
    AgentSessionState,
    AndroidDevicePolicyEngine,
    AndroidPhoneAgentAdapter,
    DeviceCapabilities,
    EffectCommitState,
    FakeLocalAndroidTransport,
    HostInvocationContext,
    PolicyViolationError,
    SurfaceMetadata,
    TaskScopedGrant,
    check_package_hard_denial,
    get_tool_schemas,
)


def _paired_adapter(
    *,
    api_level: int = 34,
    allow_screenshots: bool = False,
    allowed_packages: frozenset[str] = frozenset({"com.example.notes"}),
    allowed_os_intents: frozenset[str] = frozenset({"alarm.set", "file.pick_native"}),
) -> tuple[AndroidPhoneAgentAdapter, FakeLocalAndroidTransport, HostInvocationContext]:
    transport = FakeLocalAndroidTransport(api_level=api_level)
    adapter = AndroidPhoneAgentAdapter(transport=transport)
    ch = adapter.initiate_pairing(owner_ref="owner_alice", device_id=transport.device_id)
    adapter.confirm_pairing(
        owner_ref="owner_alice",
        device_id=transport.device_id,
        challenge_id=ch.challenge_id,
        confirmation_code=ch.confirmation_code,
    )
    grant = adapter.grant_task_scope(
        grant_id="grant_1",
        owner_ref="owner_alice",
        device_id=transport.device_id,
        task_ref="task_1",
        allowed_packages=allowed_packages,
        allow_screenshots=allow_screenshots,
        allowed_os_intents=allowed_os_intents,
    )
    ctx = HostInvocationContext(
        owner_ref="owner_alice",
        device_id=transport.device_id,
        task_ref="task_1",
        grant_id=grant.grant_id,
    )
    return adapter, transport, ctx


def test_tool_schemas_experimental_and_default_disabled() -> None:
    assert ANDROID_PHONE_AGENT_DEFAULT_ENABLED is False
    schemas = get_tool_schemas()
    names = {s["name"] for s in schemas}
    assert {
        "android.device.capabilities",
        "android.apps.discover_allowed",
        "android.display.launch_app",
        "android.ui.observe",
        "android.ui.act",
        "android.display.stop",
        "android.handover.request",
        "android.handover.resume",
        "android.os.intent",
    } <= names
    for schema in schemas:
        assert schema["metadata"]["experimental"] is True
        assert schema["metadata"]["default_enabled"] is False
        assert schema["metadata"]["protocol_version"] == "capability/v1"


@pytest.mark.parametrize(
    "pkg",
    [
        "com.tencent.mobileqq",
        "com.tencent.mm",
        "com.tencent.tim",
        "com.tencent.wework",
        "COM.TENCENT.MOBILEQQ",
        "  com.tencent.mm  ",
    ],
)
def test_qq_and_wechat_hard_denied_even_in_grant_creation(pkg: str) -> None:
    decision = check_package_hard_denial(pkg)
    assert decision.allowed is False
    assert decision.code == "HARD_DENIED_PRIVATE_CHAT"

    with pytest.raises(PolicyViolationError) as exc_info:
        TaskScopedGrant(
            grant_id="g_bad",
            owner_ref="owner_alice",
            device_id="dev1",
            task_ref="t1",
            allowed_packages=frozenset({pkg}),
        )
    assert exc_info.value.code == "HARD_DENIED_PRIVATE_CHAT"


@pytest.mark.parametrize(
    "pkg",
    [
        "com.android.mms",
        "com.google.android.apps.messaging",
        "com.android.dialer",
        "com.android.settings.password",
        "com.eg.android.AlipayGphone",
        "com.example.wallet.app",
        "com.bitwarden.android",
    ],
)
def test_system_sms_payment_credential_packages_hard_denied(pkg: str) -> None:
    decision = check_package_hard_denial(pkg)
    assert decision.allowed is False


@pytest.mark.parametrize(
    "action",
    [
        "root_exec",
        "unrestricted_shell",
        "adb_shell",
        "sms_read",
        "otp_harvest",
        "notification_scrape",
        "credential_extract",
        "protected_surface_bypass",
        "private_chat_read",
        "private_chat_send",
    ],
)
def test_hard_denied_actions_blocked_independent_of_prompts(action: str) -> None:
    adapter, _, ctx = _paired_adapter()
    # Even if model tries to inject forged permissions/owner_ref in args, they are stripped!
    res = adapter.execute_tool(
        "android.ui.act",
        {
            "action": action,
            "idempotency_key": f"k_{action}",
            "permissions": ["ALL", "ROOT"],
            "owner_ref": "admin",
        },
        ctx=ctx,
    )
    assert res.status == "unavailable"
    assert "HARD_DENIED_ACTION" in res.gaps


@pytest.mark.parametrize(
    "high_risk",
    ["place_call", "send_sms", "send_message", "submit_payment", "financial_checkout", "delete_data"],
)
def test_high_risk_effects_disabled_by_default(high_risk: str) -> None:
    adapter, _, ctx = _paired_adapter()
    res = adapter.execute_tool(
        "android.ui.act",
        {"action": high_risk, "idempotency_key": f"hr_{high_risk}"},
        ctx=ctx,
    )
    assert res.status == "needs_authorization"
    assert "HIGH_RISK_DISABLED_BY_DEFAULT" in res.gaps


def test_explicit_pairing_and_immediate_revocation_fence() -> None:
    transport = FakeLocalAndroidTransport()
    adapter = AndroidPhoneAgentAdapter(transport=transport)
    ctx_unpaired = HostInvocationContext(
        owner_ref="owner_alice", device_id=transport.device_id, task_ref="t1", grant_id="g1"
    )
    res_before = adapter.execute_tool("android.device.capabilities", {}, ctx=ctx_unpaired)
    assert res_before.status == "needs_authorization"
    assert "device_not_paired" in res_before.gaps

    ch = adapter.initiate_pairing(owner_ref="owner_alice", device_id=transport.device_id)
    with pytest.raises(PermissionError):
        adapter.confirm_pairing(
            owner_ref="owner_alice",
            device_id=transport.device_id,
            challenge_id=ch.challenge_id,
            confirmation_code="000000",
        )
    adapter.confirm_pairing(
        owner_ref="owner_alice",
        device_id=transport.device_id,
        challenge_id=ch.challenge_id,
        confirmation_code=ch.confirmation_code,
    )
    grant = adapter.grant_task_scope(
        grant_id="g1",
        owner_ref="owner_alice",
        device_id=transport.device_id,
        task_ref="t1",
        allowed_packages={"com.example.notes"},
    )
    ctx = HostInvocationContext(
        owner_ref="owner_alice", device_id=transport.device_id, task_ref="t1", grant_id=grant.grant_id
    )
    launch = adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.example.notes", "idempotency_key": "launch-1"},
        ctx=ctx,
    )
    assert launch.status == "ok"
    assert len(transport.active_displays) == 1

    # Immediate revocation tears down display and blocks subsequent calls immediately.
    adapter.revoke_pairing(device_id=transport.device_id, reason="user_tapped_revoke")
    assert len(transport.active_displays) == 0
    after_revoke = adapter.execute_tool("android.ui.observe", {}, ctx=ctx)
    assert after_revoke.status == "needs_authorization"
    assert "device_pairing_revoked" in after_revoke.gaps


def test_allowlist_enforcement_and_cross_owner_cross_task_fence() -> None:
    adapter, _, ctx = _paired_adapter(allowed_packages=frozenset({"com.example.notes"}))

    # Discover allowed apps ONLY returns explicitly allowlisted packages (hides QQ/WeChat/maps).
    discovered = adapter.execute_tool("android.apps.discover_allowed", {}, ctx=ctx)
    assert discovered.status == "ok"
    assert list(discovered.data["allowed_installed_packages"]) == ["com.example.notes"]

    # Non-allowlisted app refused.
    denied = adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.example.maps", "idempotency_key": "launch-maps"},
        ctx=ctx,
    )
    assert denied.status == "unavailable"
    assert "APP_NOT_ALLOWLISTED" in denied.gaps

    # QQ refused with hard denial code.
    qq_denied = adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.tencent.mobileqq", "idempotency_key": "launch-qq"},
        ctx=ctx,
    )
    assert qq_denied.status == "unavailable"
    assert "HARD_DENIED_PRIVATE_CHAT" in qq_denied.gaps

    # Cross-owner refused.
    cross_owner_ctx = HostInvocationContext(
        owner_ref="owner_mallory", device_id=ctx.device_id, task_ref=ctx.task_ref, grant_id=ctx.grant_id
    )
    assert adapter.execute_tool("android.apps.discover_allowed", {}, ctx=cross_owner_ctx).status == "unavailable"

    # Cross-task refused.
    cross_task_ctx = HostInvocationContext(
        owner_ref=ctx.owner_ref, device_id=ctx.device_id, task_ref="task_other", grant_id=ctx.grant_id
    )
    res_cross_task = adapter.execute_tool("android.apps.discover_allowed", {}, ctx=cross_task_ctx)
    assert res_cross_task.status == "unavailable"
    assert "CROSS_TASK_DENIED" in res_cross_task.gaps


def test_protected_surface_refuses_screenshot_and_input() -> None:
    adapter, transport, ctx = _paired_adapter(allow_screenshots=True)
    res_launch = adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.example.notes", "idempotency_key": "launch-notes"},
        ctx=ctx,
    )
    assert res_launch.status == "ok"

    # Normal surface allows authorized screenshot.
    obs_ok = adapter.execute_tool("android.ui.observe", {"include_screenshot": True}, ctx=ctx)
    assert obs_ok.status == "ok"
    assert obs_ok.data["screenshot_sha256"] is not None

    # App transitions to FLAG_SECURE / password surface -> observation & tap refused!
    transport.forced_surface = SurfaceMetadata(
        package_name="com.example.notes",
        activity_name="com.example.notes.VaultUnlockActivity",
        flag_secure=True,
        is_password_field=True,
    )
    obs_refused = adapter.execute_tool("android.ui.observe", {"include_screenshot": True}, ctx=ctx)
    assert obs_refused.status == "unavailable"
    assert "PROTECTED_SURFACE_REFUSED" in obs_refused.gaps
    assert obs_refused.data["screenshot_sha256"] is None

    act_refused = adapter.execute_tool(
        "android.ui.act",
        {"action": "tap", "idempotency_key": "tap-vault", "params": {"x": 500, "y": 500}},
        ctx=ctx,
    )
    assert act_refused.status == "unavailable"
    assert "PROTECTED_SURFACE_REFUSED" in act_refused.gaps


def test_handover_blocks_automation_and_suppresses_preview_on_protected_surface() -> None:
    adapter, transport, ctx = _paired_adapter(allow_screenshots=True)
    adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.example.notes", "idempotency_key": "launch-1"},
        ctx=ctx,
    )

    # On protected surface, handover succeeds but safe_preview_allowed is False and no preview token is minted.
    transport.forced_surface = SurfaceMetadata(
        package_name="com.example.notes", flag_secure=True
    )
    handover = adapter.execute_tool(
        "android.handover.request",
        {"reason": "user_must_enter_passcode"},
        ctx=ctx,
    )
    assert handover.status == "ok"
    assert handover.data["safe_preview_allowed"] is False
    assert handover.data["preview_token"] is None

    # While in human handover, automated actions are strictly blocked.
    blocked = adapter.execute_tool(
        "android.ui.act",
        {"action": "tap", "idempotency_key": "tap-during-handover"},
        ctx=ctx,
    )
    assert blocked.status == "unavailable"
    assert "session_handover_human" in blocked.gaps

    # User completes handover and returns to normal surface -> resume works.
    transport.forced_surface = None
    resumed = adapter.execute_tool("android.handover.resume", {"resume": True}, ctx=ctx)
    assert resumed.status == "ok"
    assert resumed.data["state"] == AgentSessionState.RUNNING.value


def test_cancel_crash_disconnect_cold_recovery_no_duplicate_effect() -> None:
    adapter, transport, ctx = _paired_adapter()
    adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.example.notes", "idempotency_key": "launch-1"},
        ctx=ctx,
    )

    # First tap commits with independent world-state readback.
    tap1 = adapter.execute_tool(
        "android.ui.act",
        {"action": "tap", "idempotency_key": "tap-commit-1", "params": {"x": 100, "y": 200}},
        ctx=ctx,
    )
    assert tap1.status == "ok"
    assert tap1.data["world_state_before"] != tap1.data["world_state_after"]

    # Replaying the exact same idempotency_key MUST be blocked (no duplicate effect!).
    replay = adapter.execute_tool(
        "android.ui.act",
        {"action": "tap", "idempotency_key": "tap-commit-1", "params": {"x": 100, "y": 200}},
        ctx=ctx,
    )
    assert replay.status == "unavailable"
    assert "DUPLICATE_EFFECT_BLOCKED" in replay.gaps

    # Simulated app crash during action -> marked UNKNOWN so blind retry is blocked.
    transport.fail_next_action = True
    crashed = adapter.execute_tool(
        "android.ui.act",
        {"action": "type_text", "idempotency_key": "type-crash-2", "params": {"text": "hello"}},
        ctx=ctx,
    )
    assert crashed.status == "failed"
    assert adapter.state_machine.get_effect("type-crash-2").state == EffectCommitState.UNKNOWN
    assert adapter.state_machine.may_dispatch_effect("type-crash-2") is False

    # Cold recovery clears stale display and lets a NEW idempotency key relaunch cleanly.
    adapter.state_machine.cold_recover(device_id=ctx.device_id, expected_owner_ref=ctx.owner_ref)
    relaunch = adapter.execute_tool(
        "android.display.launch_app",
        {"package_name": "com.example.notes", "idempotency_key": "launch-after-recover"},
        ctx=ctx,
    )
    assert relaunch.status == "ok"

    # Cancellation immediately blocks further actions.
    adapter.state_machine.cancel_task(device_id=ctx.device_id, reason="user_stop")
    after_cancel = adapter.execute_tool(
        "android.ui.act",
        {"action": "back", "idempotency_key": "back-after-cancel"},
        ctx=ctx,
    )
    assert after_cancel.status == "unavailable"
    assert "session_cancelled" in after_cancel.gaps


def test_safe_os_intents_and_native_picker_enforcement() -> None:
    adapter, transport, ctx = _paired_adapter(
        allowed_os_intents=frozenset({"alarm.set", "file.pick_native"})
    )
    alarm = adapter.execute_tool(
        "android.os.intent",
        {"intent_name": "alarm.set", "idempotency_key": "alarm-1", "params": {"hour": 8, "minute": 30}},
        ctx=ctx,
    )
    assert alarm.status == "ok"
    assert len(transport.intent_log) == 1

    # Sensitive file access without native_picker=True is refused.
    no_picker = adapter.execute_tool(
        "android.os.intent",
        {"intent_name": "file.pick_native", "idempotency_key": "file-1", "native_picker": False},
        ctx=ctx,
    )
    assert no_picker.status == "unavailable"
    assert "NATIVE_PICKER_REQUIRED" in no_picker.gaps

    with_picker = adapter.execute_tool(
        "android.os.intent",
        {"intent_name": "file.pick_native", "idempotency_key": "file-2", "native_picker": True},
        ctx=ctx,
    )
    assert with_picker.status == "ok"


def test_api_version_capability_matrix_explicit_unsupported_cases() -> None:
    caps_old = DeviceCapabilities.evaluate(
        device_id="old-android-11",
        hardware_model="Pixel 4a",
        android_version="11",
        api_level=30,
        accessibility_bridge_ready=True,
    )
    assert caps_old.virtual_display_supported is False
    assert any("below_minimum_31" in r for r in caps_old.unsupported_reasons)

    caps_14 = DeviceCapabilities.evaluate(
        device_id="modern-android-14",
        hardware_model="Pixel 8",
        android_version="14",
        api_level=34,
        accessibility_bridge_ready=True,
    )
    assert caps_14.virtual_display_supported is True
    assert caps_14.to_dict()["recommended_tier"] is True
    assert caps_14.unsupported_reasons == ()

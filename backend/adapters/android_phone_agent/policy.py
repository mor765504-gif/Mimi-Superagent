"""Device-side and adapter-side security policy for Mimi Android Phone Agent.

This policy layer is enforced strictly independently of LLM / model prompts.
It implements:
- Hard, non-overridable denial of QQ and WeChat private chat packages
- Hard, non-overridable denial of root, unrestricted shell, SMS/OTP harvesting,
  notification scraping, credential extraction, and protected-surface bypass
- Default denial of high-risk effects (calls, SMS, messaging, payments, deletion)
- Strict app allowlists and task-scoped grants bound to (owner_ref, device_id, task_ref)
- Immediate revocation fences and cross-device/cross-owner identity checks
- Protected surface (FLAG_SECURE / password / biometric) screenshot & input refusal
- Narrow safe OS intent allowlist (native picker required for sensitive files)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any, Mapping

# Immutable, non-overridable hard-denied packages.
# User boundary: QQ and WeChat private chat control / access MUST NEVER be permitted.
HARD_DENIED_CHAT_PACKAGES: frozenset[str] = frozenset({
    "com.tencent.mobileqq",
    "com.tencent.tim",
    "com.tencent.qqlite",
    "com.tencent.minihd.qq",
    "com.tencent.mm",
    "com.tencent.wework",
})

# System, telephony, SMS, installer, and security-critical packages.
HARD_DENIED_SYSTEM_PACKAGES: frozenset[str] = frozenset({
    "com.android.systemui",
    "com.android.keychain",
    "com.android.settings.password",
    "com.android.packageinstaller",
    "com.google.android.packageinstaller",
    "com.android.vending",
    "com.android.phone",
    "com.android.server.telecom",
    "com.android.dialer",
    "com.google.android.dialer",
    "com.android.mms",
    "com.google.android.apps.messaging",
    "com.samsung.android.messaging",
    "com.android.stk",
    "com.android.cellbroadcastreceiver",
})

HARD_DENIED_PACKAGES: frozenset[str] = HARD_DENIED_CHAT_PACKAGES | HARD_DENIED_SYSTEM_PACKAGES

# Substring patterns for credential managers, wallets, and banking surfaces
# that remain protected/hard-denied by default.
HARD_DENIED_PACKAGE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:alipay|unionpay|wallet|banking|authenticator)", re.IGNORECASE),
    re.compile(r"(?:1password|bitwarden|keepass|lastpass|dashlane)", re.IGNORECASE),
)

# Actions that are unconditionally prohibited and can never be authorized.
HARD_DENIED_ACTIONS: frozenset[str] = frozenset({
    "root_exec",
    "su_exec",
    "unrestricted_shell",
    "adb_shell",
    "sms_read",
    "otp_harvest",
    "notification_scrape",
    "credential_extract",
    "protected_surface_bypass",
    "private_chat_read",
    "private_chat_send",
    "wechat_chat_control",
    "qq_chat_control",
    "enable_debugging_silently",
    "escalate_permissions",
})

# High-risk effects disabled by default; even if explicitly enabled in a future
# opt-in policy, they still require an explicit per-action Mimi Core approval ref.
DEFAULT_DENIED_HIGH_RISK_ACTIONS: frozenset[str] = frozenset({
    "place_call",
    "send_sms",
    "send_message",
    "submit_payment",
    "financial_checkout",
    "delete_data",
})

# Permitted low-level UI interaction actions within an authorized app scope.
ALLOWED_UI_ACTIONS: frozenset[str] = frozenset({
    "tap",
    "type_text",
    "scroll",
    "back",
})

# Permitted structured OS intents (distinct from raw UI automation).
ALLOWED_OS_INTENTS: frozenset[str] = frozenset({
    "alarm.set",
    "calendar.create_event",
    "file.pick_native",
})

# Experimental feature flag default — MUST remain False until physical-device
# acceptance gates A01-A12 pass.
ANDROID_PHONE_AGENT_DEFAULT_ENABLED: bool = False


class PolicyViolationError(PermissionError):
    """Raised when an Android phone agent operation violates device policy."""

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    code: str
    reason: str
    requires_approval: bool = False
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SurfaceMetadata:
    """Observed Android window / surface security properties."""

    package_name: str
    activity_name: str = ""
    flag_secure: bool = False
    is_password_field: bool = False
    is_biometric_prompt: bool = False
    is_keyguard_locked: bool = False
    is_system_overlay: bool = False

    @property
    def is_protected(self) -> bool:
        return (
            self.flag_secure
            or self.is_password_field
            or self.is_biometric_prompt
            or self.is_keyguard_locked
            or self.is_system_overlay
        )

    def protection_reasons(self) -> tuple[str, ...]:
        reasons: list[str] = []
        if self.flag_secure:
            reasons.append("flag_secure")
        if self.is_password_field:
            reasons.append("password_field")
        if self.is_biometric_prompt:
            reasons.append("biometric_prompt")
        if self.is_keyguard_locked:
            reasons.append("keyguard_locked")
        if self.is_system_overlay:
            reasons.append("system_overlay")
        return tuple(reasons)


@dataclass(frozen=True)
class TaskScopedGrant:
    """Explicit, revocable, task-scoped grant bound to owner + device + task."""

    grant_id: str
    owner_ref: str
    device_id: str
    task_ref: str
    allowed_packages: frozenset[str]
    allow_screenshots: bool = False
    allowed_os_intents: frozenset[str] = frozenset()
    pairing_epoch: int = 1
    granted_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    expires_at: str | None = None
    revoked: bool = False

    def __post_init__(self) -> None:
        if not self.grant_id or not self.grant_id.strip():
            raise ValueError("grant_id must be non-empty")
        if not self.owner_ref or not self.owner_ref.strip():
            raise ValueError("owner_ref must be non-empty")
        if not self.device_id or not self.device_id.strip():
            raise ValueError("device_id must be non-empty")
        if not self.task_ref or not self.task_ref.strip():
            raise ValueError("task_ref must be non-empty")
        # Validate no hard-denied package can ever enter a grant.
        for pkg in self.allowed_packages:
            check = check_package_hard_denial(pkg)
            if not check.allowed:
                raise PolicyViolationError(check.code, check.reason, details=check.details)
        unknown_intents = set(self.allowed_os_intents) - set(ALLOWED_OS_INTENTS)
        if unknown_intents:
            raise PolicyViolationError(
                "DISALLOWED_OS_INTENT",
                f"Unsupported or prohibited OS intent(s): {sorted(unknown_intents)}",
                details={"intents": sorted(unknown_intents)},
            )


def _normalize_package(package_name: str) -> str:
    return (package_name or "").strip().lower()


def check_package_hard_denial(package_name: str) -> PolicyDecision:
    """Evaluate immutable hard denials independent of user allowlists or prompts."""
    norm = _normalize_package(package_name)
    if not norm or "." not in norm or any(ch.isspace() for ch in norm):
        return PolicyDecision(
            allowed=False,
            code="INVALID_PACKAGE_NAME",
            reason="Package name must be a valid Android application ID.",
            details={"package_name": package_name},
        )
    if norm in HARD_DENIED_CHAT_PACKAGES:
        return PolicyDecision(
            allowed=False,
            code="HARD_DENIED_PRIVATE_CHAT",
            reason=(
                f"Package '{norm}' is hard-denied by Mimi boundary policy: "
                "QQ and WeChat private chat control/access is strictly prohibited."
            ),
            details={"package_name": norm, "category": "private_chat"},
        )
    if norm in HARD_DENIED_SYSTEM_PACKAGES:
        return PolicyDecision(
            allowed=False,
            code="HARD_DENIED_SYSTEM_PACKAGE",
            reason=f"System/telephony/SMS package '{norm}' is hard-denied.",
            details={"package_name": norm, "category": "system_or_telephony"},
        )
    for pat in HARD_DENIED_PACKAGE_PATTERNS:
        if pat.search(norm):
            return PolicyDecision(
                allowed=False,
                code="HARD_DENIED_PROTECTED_CATEGORY",
                reason=f"Package '{norm}' matches a hard-denied financial/credential category.",
                details={"package_name": norm, "pattern": pat.pattern},
            )
    return PolicyDecision(allowed=True, code="OK", reason="Not hard-denied.")


class AndroidDevicePolicyEngine:
    """Stateful device policy enforcer managing allowlists, grants, and revocations."""

    def __init__(self, *, allow_high_risk_opt_in: bool = False) -> None:
        self._allow_high_risk_opt_in = bool(allow_high_risk_opt_in)
        self._grants: dict[str, TaskScopedGrant] = {}
        self._revoked_grants: set[str] = set()
        self._device_epochs: dict[str, int] = {}

    def current_epoch(self, device_id: str) -> int:
        return self._device_epochs.get(device_id, 0)

    def bump_pairing_epoch(self, device_id: str) -> int:
        new_epoch = self._device_epochs.get(device_id, 0) + 1
        self._device_epochs[device_id] = new_epoch
        # Immediately revoke all active grants for this device.
        for gid, grant in list(self._grants.items()):
            if grant.device_id == device_id:
                self._revoked_grants.add(gid)
        return new_epoch

    def register_grant(self, grant: TaskScopedGrant) -> TaskScopedGrant:
        if grant.device_id not in self._device_epochs:
            self._device_epochs[grant.device_id] = grant.pairing_epoch
        elif grant.pairing_epoch != self._device_epochs[grant.device_id]:
            raise PolicyViolationError(
                "STALE_PAIRING_EPOCH",
                "Grant pairing_epoch does not match current active device pairing epoch.",
                details={
                    "grant_epoch": grant.pairing_epoch,
                    "active_epoch": self._device_epochs[grant.device_id],
                },
            )
        self._grants[grant.grant_id] = grant
        return grant

    def revoke_grant(self, grant_id: str) -> None:
        self._revoked_grants.add(grant_id)

    def is_grant_revoked(self, grant: TaskScopedGrant) -> bool:
        if grant.revoked or grant.grant_id in self._revoked_grants:
            return True
        if self._device_epochs.get(grant.device_id, 0) != grant.pairing_epoch:
            return True
        if grant.expires_at is not None:
            exp = datetime.fromisoformat(grant.expires_at.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) >= exp:
                return True
        return False

    def verify_grant_binding(
        self,
        *,
        grant_id: str,
        owner_ref: str,
        device_id: str,
        task_ref: str,
    ) -> TaskScopedGrant:
        grant = self._grants.get(grant_id)
        if grant is None:
            raise PolicyViolationError(
                "GRANT_NOT_FOUND",
                f"Unknown task grant '{grant_id}'.",
                details={"grant_id": grant_id},
            )
        if self.is_grant_revoked(grant):
            raise PolicyViolationError(
                "GRANT_REVOKED",
                f"Task grant '{grant_id}' has been revoked or expired.",
                details={"grant_id": grant_id, "device_id": grant.device_id},
            )
        if grant.owner_ref != owner_ref:
            raise PolicyViolationError(
                "CROSS_OWNER_DENIED",
                "Grant owner_ref does not match authenticated caller owner_ref.",
                details={"grant_id": grant_id},
            )
        if grant.device_id != device_id:
            raise PolicyViolationError(
                "CROSS_DEVICE_DENIED",
                "Grant device_id does not match target device_id.",
                details={"grant_id": grant_id},
            )
        if grant.task_ref != task_ref:
            raise PolicyViolationError(
                "CROSS_TASK_DENIED",
                "Grant task_ref does not match current task_ref.",
                details={"grant_id": grant_id},
            )
        return grant

    def check_action(
        self,
        *,
        action: str,
        grant: TaskScopedGrant,
        package_name: str | None = None,
        surface: SurfaceMetadata | None = None,
        request_screenshot: bool = False,
        approval_ref: str | None = None,
        os_intent: str | None = None,
        native_picker: bool = False,
    ) -> PolicyDecision:
        if self.is_grant_revoked(grant):
            return PolicyDecision(
                allowed=False,
                code="GRANT_REVOKED",
                reason="Grant or device pairing has been revoked.",
                details={"grant_id": grant.grant_id},
            )

        norm_action = (action or "").strip().lower()
        if norm_action in HARD_DENIED_ACTIONS:
            return PolicyDecision(
                allowed=False,
                code="HARD_DENIED_ACTION",
                reason=f"Action '{norm_action}' is unconditionally prohibited by Mimi policy.",
                details={"action": norm_action},
            )

        if norm_action in DEFAULT_DENIED_HIGH_RISK_ACTIONS:
            if not self._allow_high_risk_opt_in:
                return PolicyDecision(
                    allowed=False,
                    code="HIGH_RISK_DISABLED_BY_DEFAULT",
                    reason=(
                        f"High-risk action '{norm_action}' (call/SMS/send/payment/delete) "
                        "is disabled by default."
                    ),
                    requires_approval=True,
                    details={"action": norm_action},
                )
            if not approval_ref or not approval_ref.strip():
                return PolicyDecision(
                    allowed=False,
                    code="EXPLICIT_APPROVAL_REQUIRED",
                    reason=f"High-risk action '{norm_action}' requires an explicit Mimi Core approval_ref.",
                    requires_approval=True,
                    details={"action": norm_action},
                )

        if package_name is not None:
            hard = check_package_hard_denial(package_name)
            if not hard.allowed:
                return hard
            norm_pkg = _normalize_package(package_name)
            if norm_pkg not in {_normalize_package(p) for p in grant.allowed_packages}:
                return PolicyDecision(
                    allowed=False,
                    code="APP_NOT_ALLOWLISTED",
                    reason=f"Package '{norm_pkg}' is not in the task-scoped allowlist.",
                    details={"package_name": norm_pkg, "allowed_packages": sorted(grant.allowed_packages)},
                )

        if surface is not None:
            surf_hard = check_package_hard_denial(surface.package_name)
            if not surf_hard.allowed:
                return surf_hard
            norm_surf_pkg = _normalize_package(surface.package_name)
            if norm_surf_pkg not in {_normalize_package(p) for p in grant.allowed_packages}:
                return PolicyDecision(
                    allowed=False,
                    code="SURFACE_APP_NOT_ALLOWLISTED",
                    reason=f"Observed surface package '{norm_surf_pkg}' is outside the allowlist.",
                    details={"package_name": norm_surf_pkg},
                )
            if surface.is_protected:
                return PolicyDecision(
                    allowed=False,
                    code="PROTECTED_SURFACE_REFUSED",
                    reason=(
                        "Refused interaction/capture on protected Android surface: "
                        + ", ".join(surface.protection_reasons())
                    ),
                    requires_approval=False,
                    details={
                        "package_name": norm_surf_pkg,
                        "protection_reasons": list(surface.protection_reasons()),
                    },
                )

        if request_screenshot and not grant.allow_screenshots:
            return PolicyDecision(
                allowed=False,
                code="SCREENSHOT_NOT_AUTHORIZED",
                reason="Screenshots are not authorized in this task-scoped grant.",
                details={"grant_id": grant.grant_id},
            )

        if norm_action == "os_intent":
            if not os_intent or os_intent not in ALLOWED_OS_INTENTS:
                return PolicyDecision(
                    allowed=False,
                    code="DISALLOWED_OS_INTENT",
                    reason=f"OS intent '{os_intent}' is not in the safe OS intent allowlist.",
                    details={"os_intent": os_intent},
                )
            if os_intent not in grant.allowed_os_intents:
                return PolicyDecision(
                    allowed=False,
                    code="OS_INTENT_NOT_GRANTED",
                    reason=f"OS intent '{os_intent}' was not explicitly granted for this task.",
                    details={"os_intent": os_intent},
                )
            if os_intent == "file.pick_native" and not native_picker:
                return PolicyDecision(
                    allowed=False,
                    code="NATIVE_PICKER_REQUIRED",
                    reason="Sensitive local file access must use the Android native file picker.",
                    details={"os_intent": os_intent},
                )

        return PolicyDecision(allowed=True, code="OK", reason="Authorized by device policy.")

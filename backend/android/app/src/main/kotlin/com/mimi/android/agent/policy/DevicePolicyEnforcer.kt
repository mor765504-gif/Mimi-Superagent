package com.mimi.android.agent.policy

/**
 * On-device Android security policy enforcer.
 *
 * Enforced strictly independently of LLM / model prompts:
 * - Hard denial of QQ (`com.tencent.mobileqq`) & WeChat (`com.tencent.mm`) private chat control
 * - Hard denial of root, unrestricted shell, SMS/OTP harvesting, notification scraping,
 *   credential extraction, and protected-surface bypass
 * - Explicit app allowlist & task-scoped grant bound to (ownerRef, deviceId, taskRef, pairingEpoch)
 * - Immediate revocation fence & protected-surface (`FLAG_SECURE` / password / biometric) refusal
 * - High-risk actions (call/SMS/send/payment/delete) denied by default
 */
object DevicePolicyEnforcer {

    val HARD_DENIED_CHAT_PACKAGES: Set<String> = setOf(
        "com.tencent.mobileqq",
        "com.tencent.tim",
        "com.tencent.qqlite",
        "com.tencent.minihd.qq",
        "com.tencent.mm",
        "com.tencent.wework",
    )

    val HARD_DENIED_SYSTEM_PACKAGES: Set<String> = setOf(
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
    )

    private val HARD_DENIED_SUBSTRINGS: List<String> = listOf(
        "alipay",
        "unionpay",
        "wallet",
        "banking",
        "authenticator",
        "1password",
        "bitwarden",
        "keepass",
        "lastpass",
        "dashlane",
    )

    val HARD_DENIED_ACTIONS: Set<String> = setOf(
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
    )

    val DEFAULT_DENIED_HIGH_RISK_ACTIONS: Set<String> = setOf(
        "place_call",
        "send_sms",
        "send_message",
        "submit_payment",
        "financial_checkout",
        "delete_data",
    )

    data class SurfaceState(
        val packageName: String,
        val flagSecure: Boolean = false,
        val isPasswordField: Boolean = false,
        val isBiometricPrompt: Boolean = false,
        val isKeyguardLocked: Boolean = false,
    ) {
        val isProtected: Boolean
            get() = flagSecure || isPasswordField || isBiometricPrompt || isKeyguardLocked
    }

    data class TaskGrant(
        val grantId: String,
        val ownerRef: String,
        val deviceId: String,
        val taskRef: String,
        val pairingEpoch: Long,
        val allowedPackages: Set<String>,
        val allowScreenshots: Boolean = false,
        val revoked: Boolean = false,
    )

    data class Decision(
        val allowed: Boolean,
        val code: String,
        val reason: String,
    )

    fun checkPackageHardDenial(packageName: String): Decision {
        val norm = packageName.trim().lowercase()
        if (norm.isEmpty() || !norm.contains('.')) {
            return Decision(false, "INVALID_PACKAGE_NAME", "Invalid Android package name.")
        }
        if (norm in HARD_DENIED_CHAT_PACKAGES) {
            return Decision(
                false,
                "HARD_DENIED_PRIVATE_CHAT",
                "QQ and WeChat private chat control/access is strictly prohibited.",
            )
        }
        if (norm in HARD_DENIED_SYSTEM_PACKAGES) {
            return Decision(false, "HARD_DENIED_SYSTEM_PACKAGE", "System/SMS/telephony package denied.")
        }
        if (HARD_DENIED_SUBSTRINGS.any { norm.contains(it) }) {
            return Decision(
                false,
                "HARD_DENIED_PROTECTED_CATEGORY",
                "Financial/wallet/credential manager package denied.",
            )
        }
        return Decision(true, "OK", "Not hard-denied.")
    }

    fun evaluate(
        action: String,
        grant: TaskGrant,
        activePairingEpoch: Long,
        targetPackage: String? = null,
        surface: SurfaceState? = null,
        requestScreenshot: Boolean = false,
    ): Decision {
        if (grant.revoked || grant.pairingEpoch != activePairingEpoch) {
            return Decision(false, "GRANT_REVOKED", "Grant or pairing epoch has been revoked.")
        }
        val normAction = action.trim().lowercase()
        if (normAction in HARD_DENIED_ACTIONS) {
            return Decision(false, "HARD_DENIED_ACTION", "Action '$normAction' is unconditionally prohibited.")
        }
        if (normAction in DEFAULT_DENIED_HIGH_RISK_ACTIONS) {
            return Decision(
                false,
                "HIGH_RISK_DISABLED_BY_DEFAULT",
                "High-risk action '$normAction' is disabled by default.",
            )
        }
        val allowSet = grant.allowedPackages.map { it.trim().lowercase() }.toSet()
        if (targetPackage != null) {
            val hard = checkPackageHardDenial(targetPackage)
            if (!hard.allowed) return hard
            if (targetPackage.trim().lowercase() !in allowSet) {
                return Decision(false, "APP_NOT_ALLOWLISTED", "Package '$targetPackage' is not allowlisted.")
            }
        }
        if (surface != null) {
            val hard = checkPackageHardDenial(surface.packageName)
            if (!hard.allowed) return hard
            if (surface.packageName.trim().lowercase() !in allowSet) {
                return Decision(false, "SURFACE_APP_NOT_ALLOWLISTED", "Active surface is not allowlisted.")
            }
            if (surface.isProtected) {
                return Decision(
                    false,
                    "PROTECTED_SURFACE_REFUSED",
                    "Refused capture or input on protected surface (FLAG_SECURE/password/biometric/keyguard).",
                )
            }
        }
        if (requestScreenshot && !grant.allowScreenshots) {
            return Decision(false, "SCREENSHOT_NOT_AUTHORIZED", "Screenshots not granted for this task.")
        }
        return Decision(true, "OK", "Authorized by on-device policy.")
    }
}

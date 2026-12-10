package com.mimi.android.agent.bridge

import android.accessibilityservice.AccessibilityService
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import com.mimi.android.agent.policy.DevicePolicyEnforcer

/**
 * Narrow Accessibility bridge service for safe UI tree observation & bounded input dispatch.
 *
 * Security invariants:
 * - Password / sensitive fields are always redacted.
 * - Protected surfaces (`FLAG_SECURE` / password / biometric / keyguard) and hard-denied
 *   packages (QQ / WeChat / SMS / telephony / wallets) are refused immediately.
 * - Never acts while user handover is active or pairing is revoked.
 */
class MimiAccessibilityBridgeService : AccessibilityService() {

    data class SafeUiNode(
        val className: String,
        val text: String,
        val clickable: Boolean,
        val redacted: Boolean,
    )

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Passive observation only when an explicit Mimi Core task requests an observation.
    }

    override fun onInterrupt() {
        // No background autonomous loop; Mimi Core owns orchestration and cancellation.
    }

    companion object {
        fun sanitizeNode(node: AccessibilityNodeInfo): SafeUiNode {
            val isSecret = node.isPassword
            val rawText = node.text?.toString().orEmpty()
            return SafeUiNode(
                className = node.className?.toString().orEmpty(),
                text = if (isSecret) "[REDACTED]" else rawText,
                clickable = node.isClickable,
                redacted = isSecret,
            )
        }

        fun canObserveSurface(
            grant: DevicePolicyEnforcer.TaskGrant,
            activePairingEpoch: Long,
            surface: DevicePolicyEnforcer.SurfaceState,
        ): DevicePolicyEnforcer.Decision {
            return DevicePolicyEnforcer.evaluate(
                action = "observe_ui",
                grant = grant,
                activePairingEpoch = activePairingEpoch,
                surface = surface,
                requestScreenshot = false,
            )
        }
    }
}

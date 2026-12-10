package com.mimi.android.agent.display

import android.os.Build
import com.mimi.android.agent.policy.DevicePolicyEnforcer

/**
 * Private virtual display lifecycle contract for background app execution.
 *
 * Referenced pattern: Mika virtual-display background screen (Android 12+ / API 31 min,
 * Android 14+ / API 34 recommended). Enforces protected-surface refusal and instant stop.
 */
class VirtualDisplayController(
    private val apiLevelProvider: () -> Int = { Build.VERSION.SDK_INT },
) {
    companion object {
        const val MIN_SUPPORTED_API = 31
        const val RECOMMENDED_API = 34
    }

    data class DisplayCapability(
        val apiLevel: Int,
        val virtualDisplaySupported: Boolean,
        val recommendedTier: Boolean,
        val unsupportedReason: String? = null,
    )

    @Volatile
    var activeDisplayId: Int? = null
        private set

    @Volatile
    var handoverActive: Boolean = false
        private set

    fun probeCapability(): DisplayCapability {
        val api = apiLevelProvider()
        val supported = api >= MIN_SUPPORTED_API
        return DisplayCapability(
            apiLevel = api,
            virtualDisplaySupported = supported,
            recommendedTier = api >= RECOMMENDED_API,
            unsupportedReason = if (supported) null else "android_api_${api}_below_minimum_$MIN_SUPPORTED_API",
        )
    }

    fun allowPreviewFrame(
        grant: DevicePolicyEnforcer.TaskGrant,
        activePairingEpoch: Long,
        surface: DevicePolicyEnforcer.SurfaceState,
    ): Boolean {
        val decision = DevicePolicyEnforcer.evaluate(
            action = "observe_ui",
            grant = grant,
            activePairingEpoch = activePairingEpoch,
            surface = surface,
            requestScreenshot = true,
        )
        return decision.allowed
    }

    fun enterHumanHandover() {
        handoverActive = true
    }

    fun exitHumanHandover() {
        handoverActive = false
    }

    fun stopImmediately() {
        handoverActive = false
        activeDisplayId = null
    }
}

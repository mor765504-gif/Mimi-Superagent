package com.mimi.android.agent

import com.mimi.android.agent.policy.DevicePolicyEnforcer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * JVM unit tests for on-device policy invariants.
 * Executed on Android SDK/JDK build hosts via `gradle testDebugUnitTest`.
 */
class DevicePolicyEnforcerTest {

    private fun sampleGrant(allowed: Set<String> = setOf("com.example.notes")) =
        DevicePolicyEnforcer.TaskGrant(
            grantId = "grant-1",
            ownerRef = "owner-alice",
            deviceId = "pixel-test",
            taskRef = "task-1",
            pairingEpoch = 1L,
            allowedPackages = allowed,
            allowScreenshots = true,
        )

    @Test
    fun qqAndWeChatAreHardDenied() {
        val qq = DevicePolicyEnforcer.checkPackageHardDenial("com.tencent.mobileqq")
        val wx = DevicePolicyEnforcer.checkPackageHardDenial("com.tencent.mm")
        assertFalse(qq.allowed)
        assertEquals("HARD_DENIED_PRIVATE_CHAT", qq.code)
        assertFalse(wx.allowed)
        assertEquals("HARD_DENIED_PRIVATE_CHAT", wx.code)
    }

    @Test
    fun protectedSurfaceRefusesCaptureAndInput() {
        val decision = DevicePolicyEnforcer.evaluate(
            action = "observe_ui",
            grant = sampleGrant(),
            activePairingEpoch = 1L,
            surface = DevicePolicyEnforcer.SurfaceState(
                packageName = "com.example.notes",
                flagSecure = true,
            ),
            requestScreenshot = true,
        )
        assertFalse(decision.allowed)
        assertEquals("PROTECTED_SURFACE_REFUSED", decision.code)
    }

    @Test
    fun revokedEpochFailsClosedImmediately() {
        val decision = DevicePolicyEnforcer.evaluate(
            action = "tap",
            grant = sampleGrant(),
            activePairingEpoch = 2L,
            targetPackage = "com.example.notes",
        )
        assertFalse(decision.allowed)
        assertEquals("GRANT_REVOKED", decision.code)
    }

    @Test
    fun allowlistedNonProtectedAppIsAuthorized() {
        val decision = DevicePolicyEnforcer.evaluate(
            action = "tap",
            grant = sampleGrant(),
            activePairingEpoch = 1L,
            targetPackage = "com.example.notes",
            surface = DevicePolicyEnforcer.SurfaceState(packageName = "com.example.notes"),
        )
        assertTrue(decision.allowed)
    }
}

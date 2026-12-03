package com.mimi.android.agent.pairing

import java.security.SecureRandom
import java.util.concurrent.atomic.AtomicLong

/**
 * Explicit local pairing manager.
 * Pairing requires user confirmation of a 6-digit code; never silently enables debugging or permissions.
 */
class LocalPairingManager {
    private val rng = SecureRandom()
    private val epochCounter = AtomicLong(0L)

    data class PairingState(
        val paired: Boolean = false,
        val ownerRef: String? = null,
        val deviceId: String = "android-local",
        val pairingEpoch: Long = 0L,
        val pendingCode: String? = null,
        val allowedPackages: Set<String> = emptySet(),
    )

    @Volatile
    var state: PairingState = PairingState()
        private set

    fun beginExplicitPairing(ownerRef: String, deviceId: String): String {
        val code = (100000 + rng.nextInt(900000)).toString()
        state = state.copy(
            paired = false,
            ownerRef = ownerRef,
            deviceId = deviceId,
            pendingCode = code,
        )
        return code
    }

    fun confirmPairing(code: String): Boolean {
        val expected = state.pendingCode ?: return false
        if (expected != code.trim()) return false
        val newEpoch = epochCounter.incrementAndGet()
        state = state.copy(
            paired = true,
            pairingEpoch = newEpoch,
            pendingCode = null,
        )
        return true
    }

    fun revokeImmediately(): Long {
        val newEpoch = epochCounter.incrementAndGet()
        state = state.copy(
            paired = false,
            pairingEpoch = newEpoch,
            pendingCode = null,
            allowedPackages = emptySet(),
        )
        return newEpoch
    }
}

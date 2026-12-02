package com.mimi.android.agent

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.annotation.MainThread
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import com.mimi.android.agent.display.VirtualDisplayController
import com.mimi.android.agent.handoff.HandoffDispatchRequest
import com.mimi.android.agent.handoff.HandoffLaunchResult
import com.mimi.android.agent.handoff.HandoffReturnResult
import com.mimi.android.agent.handoff.HandoffState
import com.mimi.android.agent.handoff.PaymentHandoffBridge
import com.mimi.android.agent.handoff.launchRefused
import com.mimi.android.agent.handoff.returnBinding
import com.mimi.android.agent.pairing.LocalPairingManager
import com.mimi.android.agent.security.MimiKeystoreVault
import com.mimi.android.agent.theme.MimiColorTheme
import com.mimi.android.agent.theme.MimiDeviceAgentTheme
import com.mimi.android.agent.ui.MimiDeviceAgentScreen

class MimiPhoneAgentActivity : ComponentActivity() {
    private val pairingManager = LocalPairingManager()
    private val displayController = VirtualDisplayController()
    private val pendingPayment by lazy { getSharedPreferences("payment_handoff", MODE_PRIVATE) }
    private val paymentHandoffBridge by lazy {
        val host = getString(R.string.payment_app_link_host)
        PaymentHandoffBridge(this, expectedReturnOrigin = "https://$host")
    }
    internal var paymentHandoffReturn by mutableStateOf<HandoffReturnResult?>(null)
        private set

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        MimiKeystoreVault.protectWindow(window)
        handlePaymentReturn(intent)
        setContent {
            var pairingState by remember { mutableStateOf(pairingManager.state) }
            var handoverActive by remember { mutableStateOf(displayController.handoverActive) }

            MimiDeviceAgentTheme(theme = MimiColorTheme.MIST_BLUE, darkMode = true) {
                MimiDeviceAgentScreen(
                    pairingState = pairingState,
                    handoverActive = handoverActive,
                    paymentReadbackPending = paymentHandoffReturn?.requiresMerchantReadback == true,
                    onRequestPairing = {
                        clearPaymentHandoff()
                        pairingManager.beginExplicitPairing(ownerRef = "local-owner", deviceId = "android-local")
                        pairingState = pairingManager.state
                    },
                    onToggleHandover = {
                        if (displayController.handoverActive) {
                            displayController.exitHumanHandover()
                        } else {
                            displayController.enterHumanHandover()
                        }
                        handoverActive = displayController.handoverActive
                    },
                    onStopAndRevoke = {
                        displayController.stopImmediately()
                        pairingManager.revokeImmediately()
                        clearPaymentHandoff()
                        handoverActive = displayController.handoverActive
                        pairingState = pairingManager.state
                    },
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handlePaymentReturn(intent)
    }

    /** Entry for an in-process caller holding a Core-approved dispatch and its original deadline. */
    @MainThread
    internal fun launchPaymentHandoff(
        request: HandoffDispatchRequest,
        expiresAtEpochMillis: Long,
    ): HandoffLaunchResult {
        val now = System.currentTimeMillis()
        if (expiresAtEpochMillis <= now) {
            return request.launchRefused(HandoffState.CANCELLED, "HANDOFF_EXPIRED")
        }
        if (pendingPayment.getLong("expires_at", 0) > now) {
            return request.launchRefused(HandoffState.RECONCILIATION_UNKNOWN, "HANDOFF_ALREADY_PENDING")
        }
        if (listOf(request.handoffId, request.orderId, request.nonce, request.authContextHash, request.pairedDeviceId)
                .any(String::isBlank)
        ) {
            return request.launchRefused(HandoffState.CANCELLED, "MISSING_DISPATCH_BINDING")
        }
        val result = paymentHandoffBridge.launchHandoff(request)
        if (!result.launched) return result

        paymentHandoffReturn = null
        val stored = pendingPayment.edit().putString("binding", request.returnBinding())
            .putLong("expires_at", expiresAtEpochMillis).commit()
        return if (stored) result else result.copy(reasonCode = "DEVICE_LAUNCHED_RETURN_BINDING_NOT_DURABLE")
    }

    private fun handlePaymentReturn(intent: Intent?) {
        if (intent?.action != Intent.ACTION_VIEW) return
        // Keep callback query data out of the activity's retained intent.
        setIntent(Intent(this, MimiPhoneAgentActivity::class.java))
        val binding = pendingPayment.getString("binding", null) ?: return
        if (pendingPayment.getLong("expires_at", 0) <= System.currentTimeMillis()) return
        val result = paymentHandoffBridge.handleReturnIntent(intent, binding) {
            pendingPayment.edit().clear().commit()
        }
        if (result.accepted) paymentHandoffReturn = result
    }

    private fun clearPaymentHandoff() {
        pendingPayment.edit().clear().commit()
        paymentHandoffReturn = null
    }
}

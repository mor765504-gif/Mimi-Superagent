package com.mimi.android.agent

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import com.mimi.android.agent.display.VirtualDisplayController
import com.mimi.android.agent.pairing.LocalPairingManager
import com.mimi.android.agent.theme.MimiColorTheme
import com.mimi.android.agent.theme.MimiDeviceAgentTheme
import com.mimi.android.agent.ui.MimiDeviceAgentScreen

class MimiPhoneAgentActivity : ComponentActivity() {
    private val pairingManager = LocalPairingManager()
    private val displayController = VirtualDisplayController()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            var pairingState by remember { mutableStateOf(pairingManager.state) }
            var handoverActive by remember { mutableStateOf(displayController.handoverActive) }

            MimiDeviceAgentTheme(theme = MimiColorTheme.MIST_BLUE, darkMode = true) {
                MimiDeviceAgentScreen(
                    pairingState = pairingState,
                    handoverActive = handoverActive,
                    onRequestPairing = {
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
                        handoverActive = displayController.handoverActive
                        pairingState = pairingManager.state
                    },
                )
            }
        }
    }
}

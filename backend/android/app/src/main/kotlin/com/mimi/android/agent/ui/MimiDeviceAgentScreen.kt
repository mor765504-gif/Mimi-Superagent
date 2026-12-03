package com.mimi.android.agent.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.mimi.android.agent.R
import com.mimi.android.agent.pairing.LocalPairingManager
import com.mimi.android.agent.theme.MimiTokens

/**
 * Narrow Mimi Android Device Agent control surface.
 *
 * Deliberately minimal: pairing status, explicit app allowlist summary, background virtual
 * display handover toggle, and immediate STOP / REVOKE controls.
 * - Zero ASR microphone/voice UI
 * - Zero second chat/agent loop or local memory DB
 * - Zero Mika branding
 */
@Composable
fun MimiDeviceAgentScreen(
    pairingState: LocalPairingManager.PairingState,
    handoverActive: Boolean,
    onRequestPairing: () -> Unit,
    onToggleHandover: () -> Unit,
    onStopAndRevoke: () -> Unit,
    paymentReadbackPending: Boolean = false,
) {
    Surface(
        modifier = Modifier.fillMaxSize(),
        color = MaterialTheme.colorScheme.background,
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(
                text = "Mimi Device Agent (Experimental)",
                style = MaterialTheme.typography.headlineSmall,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Text(
                text = "Device-scoped executor for Mimi Core. QQ/WeChat private chats, protected screens, SMS/OTP, and root are always blocked.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onBackground.copy(alpha = 0.78f),
            )

            if (paymentReadbackPending) {
                Text(
                    text = stringResource(R.string.payment_return_pending),
                    style = MaterialTheme.typography.bodyMedium,
                )
            }

            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = if (pairingState.paired) "Status: Paired (Epoch ${pairingState.pairingEpoch})" else "Status: Unpaired",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    if (pairingState.pendingCode != null) {
                        Text(
                            text = "Confirm Pairing Code in Mimi Core: ${pairingState.pendingCode}",
                            style = MaterialTheme.typography.bodyLarge,
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }
                    Text(
                        text = "Allowlisted Apps: ${pairingState.allowedPackages.size} selected",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        text = if (handoverActive) "Handover: Human in control (automation paused)" else "Handover: Ready",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Button(
                    onClick = onRequestPairing,
                    modifier = Modifier.weight(1f),
                ) {
                    Text(if (pairingState.paired) "Re-Pair" else "Pair Device")
                }
                OutlinedButton(
                    onClick = onToggleHandover,
                    modifier = Modifier.weight(1f),
                    enabled = pairingState.paired,
                ) {
                    Text(if (handoverActive) "Resume Task" else "Take Over")
                }
            }

            Spacer(modifier = Modifier.height(8.dp))

            Button(
                onClick = onStopAndRevoke,
                modifier = Modifier.fillMaxWidth(),
                colors = ButtonDefaults.buttonColors(containerColor = MimiTokens.DangerRed),
            ) {
                Text("STOP & REVOKE IMMEDIATELY")
            }
        }
    }
}

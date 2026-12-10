package com.mimi.android.agent.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.mimi.android.agent.R
import com.mimi.android.agent.pairing.LocalPairingManager
import com.mimi.android.agent.theme.MimiTokens

/**
 * Narrow Mimi Android Device Bridge control surface.
 *
 * Deliberately minimal: pairing status, explicit app allowlist summary,
 * human handover toggle, and immediate STOP / REVOKE controls.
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
    embedded: Boolean = false,
) {
    val content: @Composable () -> Unit = {
        Column(
            modifier = if (embedded) {
                Modifier.fillMaxWidth()
            } else {
                Modifier
                    .fillMaxSize()
                    .statusBarsPadding()
                    .navigationBarsPadding()
                    .padding(20.dp)
            },
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "设备执行桥接（可选）",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    Text(
                        text = "仅在你主动配对后启用，用于协助操作已授权的应用。私密聊天、支付密码等受保护页面始终受本机策略拦截。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.76f),
                    )

                    if (paymentReadbackPending) {
                        Text(
                            text = stringResource(R.string.payment_return_pending),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }

                    Text(
                        text = if (pairingState.paired) "配对状态：已配对" else "配对状态：未配对",
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Medium,
                    )
                    if (pairingState.pendingCode != null) {
                        Text(
                            text = "请在 Mimi Core 中确认配对码：${pairingState.pendingCode}",
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.SemiBold,
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }
                    Text(
                        text = "已授权应用：${pairingState.allowedPackages.size} 个",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.8f),
                    )
                    Text(
                        text = if (handoverActive) "接管状态：人工控制中（已暂停自动执行）" else "接管状态：就绪",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.8f),
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Button(
                            onClick = onRequestPairing,
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(if (pairingState.paired) "重新配对" else "配对设备")
                        }
                        OutlinedButton(
                            onClick = onToggleHandover,
                            modifier = Modifier.weight(1f),
                            enabled = pairingState.paired,
                        ) {
                            Text(if (handoverActive) "恢复任务" else "人工接管")
                        }
                    }

                    Button(
                        onClick = onStopAndRevoke,
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = MimiTokens.DangerRed),
                    ) {
                        Text("立即停止并撤销授权")
                    }
                }
            }
        }
    }

    if (embedded) {
        content()
    } else {
        Surface(
            modifier = Modifier.fillMaxSize(),
            color = MaterialTheme.colorScheme.background,
        ) {
            content()
        }
    }
}

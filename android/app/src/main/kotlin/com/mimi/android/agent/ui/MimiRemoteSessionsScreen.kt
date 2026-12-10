package com.mimi.android.agent.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.mimi.android.agent.remote.MimiRemoteUiState
import com.mimi.android.agent.theme.MimiColorTheme
import com.mimi.android.agent.theme.MimiTokens

/**
 * Native Mimi Server Connection & Account Settings panel (Level 2).
 *
 * Focuses strictly on connection configuration, device authorization/revocation,
 * quick session jump back to the fullscreen Workspace (zero duplicate native chat UI),
 * appearance settings, and a collapsed-by-default "安全与诊断详情" expandable section.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MimiRemoteSessionsScreen(
    uiState: MimiRemoteUiState,
    darkMode: Boolean,
    colorTheme: MimiColorTheme,
    onToggleDarkMode: () -> Unit,
    onToggleColorTheme: () -> Unit,
    onServerUrlChanged: (String) -> Unit,
    onConnect: (serverUrl: String, password: String) -> Unit,
    onReconnect: () -> Unit,
    onDisconnect: () -> Unit,
    onRevokeCurrentDevice: () -> Unit,
    onRevokeDevice: (tokenId: String?, deviceId: String?) -> Unit,
    onOpenSessionInWorkspace: (String) -> Unit,
    onCreateSession: () -> Unit,
    onReturnToWorkspace: () -> Unit,
    onBiometricVaultProbe: () -> Unit,
    biometricVaultStatus: String?,
    modifier: Modifier = Modifier,
) {
    var passwordInput by rememberSaveable { mutableStateOf("") }
    var showDiagnostics by rememberSaveable { mutableStateOf(false) }

    Surface(
        modifier = modifier.fillMaxSize(),
        color = MaterialTheme.colorScheme.background,
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            // 1. Server Connection Card
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "服务器连接",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Icon(
                                imageVector = if (uiState.isConnected) Icons.Filled.CheckCircle else Icons.Filled.Warning,
                                contentDescription = null,
                                tint = if (uiState.isConnected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error,
                                modifier = Modifier.size(16.dp),
                            )
                            Text(
                                text = when {
                                    uiState.isConnecting -> "连接中…"
                                    uiState.isConnected -> "已连接"
                                    else -> "未连接"
                                },
                                style = MaterialTheme.typography.labelMedium,
                                color = if (uiState.isConnected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error,
                            )
                        }
                    }

                    if (uiState.auth?.isAuthenticated == true) {
                        val accountName = uiState.context?.principal ?: uiState.auth.principal ?: "当前账号"
                        Text(
                            text = "当前账号：$accountName",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.78f),
                        )
                    }

                    OutlinedTextField(
                        value = uiState.serverUrlInput,
                        onValueChange = onServerUrlChanged,
                        label = { Text("服务器地址") },
                        placeholder = { Text("https://mimi.example:8443") },
                        singleLine = true,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .semantics { contentDescription = "Mimi Server URL Input" },
                    )

                    OutlinedTextField(
                        value = passwordInput,
                        onValueChange = { passwordInput = it },
                        label = { Text("访问密码") },
                        singleLine = true,
                        shape = RoundedCornerShape(12.dp),
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                        modifier = Modifier
                            .fillMaxWidth()
                            .semantics { contentDescription = "Mimi Access Password Input" },
                    )

                    if (!uiState.statusBanner.isNullOrBlank()) {
                        Text(
                            text = uiState.statusBanner,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }
                    if (!uiState.lastError.isNullOrBlank()) {
                        Text(
                            text = uiState.lastError,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error,
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Button(
                            onClick = {
                                val pw = passwordInput
                                passwordInput = ""
                                onConnect(uiState.serverUrlInput, pw)
                            },
                            enabled = !uiState.isConnecting,
                            modifier = Modifier
                                .weight(1f)
                                .semantics { contentDescription = "Connect to Mimi Core Button" },
                        ) {
                            Text(if (uiState.isConnected) "重新登录" else "连接服务器")
                        }
                        if (uiState.auth?.isAuthenticated == true) {
                            OutlinedButton(
                                onClick = onReconnect,
                                enabled = !uiState.isSyncing,
                                modifier = Modifier
                                    .weight(1f)
                                    .semantics { contentDescription = "Reconnect and Sync Button" },
                            ) {
                                Icon(Icons.Filled.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                                Text(" 同步重连")
                            }
                        }
                    }

                    if (uiState.auth?.isAuthenticated == true) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            OutlinedButton(
                                onClick = onDisconnect,
                                modifier = Modifier
                                    .weight(1f)
                                    .semantics { contentDescription = "Disconnect Local Session Button" },
                            ) {
                                Text("断开连接")
                            }
                            Button(
                                onClick = onRevokeCurrentDevice,
                                colors = ButtonDefaults.buttonColors(containerColor = MimiTokens.DangerRed),
                                modifier = Modifier
                                    .weight(1f)
                                    .semantics { contentDescription = "Revoke This Device Button" },
                            ) {
                                Text("撤销此设备")
                            }
                        }
                    }
                }
            }

            // 2. Quick Session Jump to Fullscreen Workspace (No duplicate native chat UI)
            if (uiState.isConnected) {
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
                            text = "工作区会话（${uiState.sessions.size}）",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "选择会话后将直接返回全屏工作区继续对话",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.68f),
                        )

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            OutlinedButton(
                                onClick = onCreateSession,
                                modifier = Modifier
                                    .weight(1f)
                                    .semantics { contentDescription = "Create New Session" },
                            ) {
                                Icon(Icons.Filled.Add, contentDescription = null, modifier = Modifier.size(16.dp))
                                Text(" 新建对话", maxLines = 1)
                            }
                            Button(
                                onClick = onReturnToWorkspace,
                                modifier = Modifier
                                    .weight(1f)
                                    .semantics { contentDescription = "Open Session In Workspace" },
                            ) {
                                Text("返回工作区", maxLines = 1)
                            }
                        }

                        if (uiState.sessions.isEmpty()) {
                            Text(
                                text = "当前还没有会话，点击“新建对话”即可开始。",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.72f),
                            )
                        } else {
                            FlowRow(
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                uiState.sessions.forEach { session ->
                                    FilterChip(
                                        selected = session.id == uiState.selectedSessionId,
                                        onClick = { onOpenSessionInWorkspace(session.id) },
                                        label = { Text(session.title.ifBlank { "未命名对话" }) },
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // 3. Authorized Devices Card
            if (uiState.devices.isNotEmpty()) {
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
                            text = "已授权设备（${uiState.devices.size}）",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                        )
                        uiState.devices.forEachIndexed { idx, dev ->
                            if (idx > 0) {
                                HorizontalDivider(color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.08f))
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = dev.deviceName.ifBlank { "已连接设备" },
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontWeight = FontWeight.Medium,
                                    )
                                    Text(
                                        text = if (dev.revoked) "已撤销" else "使用中",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = if (dev.revoked) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
                                    )
                                }
                                if (!dev.revoked) {
                                    OutlinedButton(onClick = { onRevokeDevice(dev.tokenId, dev.deviceId) }) {
                                        Text("撤销")
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // 4. Appearance Card (cleanly tucked into Level 2 Settings)
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        text = "外观与主题",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "深色模式",
                                style = MaterialTheme.typography.bodyMedium,
                            )
                            Text(
                                text = if (darkMode) "纯黑 OLED 深色外观" else "柔和浅色外观",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.65f),
                            )
                        }
                        Switch(
                            checked = darkMode,
                            onCheckedChange = { onToggleDarkMode() },
                            modifier = Modifier.semantics { contentDescription = "Toggle Dark Mode" },
                        )
                    }
                    HorizontalDivider(color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.08f))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "主题强调色",
                                style = MaterialTheme.typography.bodyMedium,
                            )
                            Text(
                                text = if (colorTheme == MimiColorTheme.MIST_BLUE) "雾蓝" else "静紫",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.65f),
                            )
                        }
                        OutlinedButton(
                            onClick = onToggleColorTheme,
                            modifier = Modifier.semantics { contentDescription = "Toggle Accent Theme" },
                        ) {
                            Text(if (colorTheme == MimiColorTheme.MIST_BLUE) "切换为静紫" else "切换为雾蓝")
                        }
                    }
                }
            }

            // 5. Collapsed "安全与诊断详情" Expandable Section
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            ) {
                Column(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { showDiagnostics = !showDiagnostics }
                            .padding(horizontal = 16.dp, vertical = 14.dp)
                            .semantics { contentDescription = "展开或收起连接安全与诊断详情" },
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Icon(
                                imageVector = Icons.Filled.Lock,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.primary,
                                modifier = Modifier.size(18.dp),
                            )
                            Column {
                                Text(
                                    text = "安全与诊断详情",
                                    style = MaterialTheme.typography.titleSmall,
                                    fontWeight = FontWeight.Medium,
                                )
                                Text(
                                    text = "凭证加密、硬件保险库与连接信息",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.65f),
                                )
                            }
                        }
                        Icon(
                            imageVector = if (showDiagnostics) Icons.Filled.KeyboardArrowUp else Icons.Filled.KeyboardArrowDown,
                            contentDescription = if (showDiagnostics) "收起" else "展开",
                            tint = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f),
                        )
                    }

                    AnimatedVisibility(visible = showDiagnostics) {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            HorizontalDivider(color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.08f))
                            Text(
                                text = "本地凭证存储：${uiState.storageProtectionLabel}",
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.76f),
                            )
                            if (uiState.auth?.isAuthenticated == true) {
                                Text(
                                    text = "凭证摘要：${uiState.auth.maskedCredentialPreview()}",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.76f),
                                )
                                Text(
                                    text = "已连接服务：${uiState.connectedBaseUrl ?: "-"} • 身份：${uiState.context?.principal ?: uiState.auth.principal ?: "owner"} (${uiState.context?.profile ?: uiState.auth.profile ?: "default"})",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.76f),
                                )
                            }
                            if (!uiState.selectedSessionId.isNullOrBlank()) {
                                Text(
                                    text = "当前会话标识：${uiState.selectedSessionId}",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.72f),
                                )
                            }
                            Spacer(modifier = Modifier.height(4.dp))
                            OutlinedButton(
                                onClick = onBiometricVaultProbe,
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text("验证硬件生物识别保险库")
                            }
                            if (!biometricVaultStatus.isNullOrBlank()) {
                                Text(
                                    text = biometricVaultStatus,
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.78f),
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

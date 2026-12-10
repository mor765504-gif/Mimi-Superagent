package com.mimi.android.agent.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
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
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.mimi.android.agent.display.VirtualDisplayController
import com.mimi.android.agent.pairing.LocalPairingManager
import com.mimi.android.agent.policy.DevicePolicyEnforcer
import com.mimi.android.agent.remote.MimiRemoteUiState
import com.mimi.android.agent.theme.MimiColorTheme

enum class MimiSettingsSection(val label: String) {
    CONNECTION("服务器与连接"),
    DEVICE_BRIDGE("设备桥接"),
}

/**
 * Primary Mimi Android Client shell implementing the 3-level ChatGPT Mobile hierarchy:
 * - Level 0: Fullscreen edge-to-edge WebView Workspace when connected (zero native top bar,
 *   zero URL bar, zero bottom NavigationBar), or a sleek Welcome/Connect screen when disconnected.
 * - Level 1: Shared Web 82% slide drawer with JS-bridge trigger (`MimiAndroidBridge.openNativeSettings()`).
 * - Level 2: Secondary native Settings screen (`设置与连接`) with single TopAppBar + Back button,
 *   housing Server Connection management and the independent opt-in Device Bridge.
 */
@Composable
fun MimiMainScreen(
    showSettings: Boolean,
    settingsSection: MimiSettingsSection,
    onOpenSettings: (MimiSettingsSection) -> Unit,
    onCloseSettings: () -> Unit,
    onSelectSettingsSection: (MimiSettingsSection) -> Unit,
    darkMode: Boolean,
    colorTheme: MimiColorTheme,
    onToggleDarkMode: () -> Unit,
    onToggleColorTheme: () -> Unit,
    networkOnline: Boolean,
    remoteUiState: MimiRemoteUiState,
    workspaceRefreshNonce: Int,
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
    pairingState: LocalPairingManager.PairingState,
    handoverActive: Boolean,
    displayCapability: VirtualDisplayController.DisplayCapability,
    paymentReadbackPending: Boolean,
    onRequestPairing: () -> Unit,
    onToggleHandover: () -> Unit,
    onStopAndRevoke: () -> Unit,
) {
    val connectedBaseUrl = remoteUiState.connectedBaseUrl
    val activeAuth = remoteUiState.auth
    val isWorkspaceReady = connectedBaseUrl != null && activeAuth?.isAuthenticated == true

    Box(modifier = Modifier.fillMaxSize()) {
        // Level 0: Fullscreen edge-to-edge Workspace when connected, or sleek Welcome/Connect screen
        if (isWorkspaceReady) {
            Surface(
                modifier = Modifier.fillMaxSize(),
                color = MaterialTheme.colorScheme.background,
            ) {
                MimiWorkspaceWebView(
                    baseUrl = connectedBaseUrl!!,
                    auth = activeAuth!!,
                    selectedSessionId = remoteUiState.selectedSessionId,
                    darkMode = darkMode,
                    colorTheme = colorTheme,
                    networkOnline = networkOnline,
                    refreshNonce = workspaceRefreshNonce,
                    onRequestReconnect = onReconnect,
                    onOpenSettings = { onOpenSettings(MimiSettingsSection.CONNECTION) },
                    isHidden = showSettings,
                    modifier = Modifier
                        .fillMaxSize()
                        .statusBarsPadding()
                        .navigationBarsPadding()
                        .imePadding(),
                )
            }
        } else if (!showSettings) {
            MimiWelcomeConnectScreen(
                uiState = remoteUiState,
                onServerUrlChanged = onServerUrlChanged,
                onConnect = onConnect,
                onOpenSettings = { onOpenSettings(MimiSettingsSection.CONNECTION) },
                onOpenDeviceBridge = { onOpenSettings(MimiSettingsSection.DEVICE_BRIDGE) },
            )
        }

        // Level 2: Secondary native Settings modal/screen ("设置与连接")
        if (showSettings) {
            MimiSettingsScreen(
                section = settingsSection,
                onSelectSection = onSelectSettingsSection,
                onClose = onCloseSettings,
                darkMode = darkMode,
                colorTheme = colorTheme,
                onToggleDarkMode = onToggleDarkMode,
                onToggleColorTheme = onToggleColorTheme,
                remoteUiState = remoteUiState,
                onServerUrlChanged = onServerUrlChanged,
                onConnect = onConnect,
                onReconnect = onReconnect,
                onDisconnect = onDisconnect,
                onRevokeCurrentDevice = onRevokeCurrentDevice,
                onRevokeDevice = onRevokeDevice,
                onOpenSessionInWorkspace = onOpenSessionInWorkspace,
                onCreateSession = onCreateSession,
                onReturnToWorkspace = onReturnToWorkspace,
                onBiometricVaultProbe = onBiometricVaultProbe,
                biometricVaultStatus = biometricVaultStatus,
                pairingState = pairingState,
                handoverActive = handoverActive,
                displayCapability = displayCapability,
                paymentReadbackPending = paymentReadbackPending,
                onRequestPairing = onRequestPairing,
                onToggleHandover = onToggleHandover,
                onStopAndRevoke = onStopAndRevoke,
            )
        }
    }
}

/**
 * Sleek unauthenticated Welcome / Connect screen shown only when not yet connected.
 * Provides a direct sign-in card and a subtle top-right Settings entry.
 */
@Composable
private fun MimiWelcomeConnectScreen(
    uiState: MimiRemoteUiState,
    onServerUrlChanged: (String) -> Unit,
    onConnect: (serverUrl: String, password: String) -> Unit,
    onOpenSettings: () -> Unit,
    onOpenDeviceBridge: () -> Unit,
) {
    var passwordInput by rememberSaveable { mutableStateOf("") }

    Surface(
        modifier = Modifier.fillMaxSize(),
        color = MaterialTheme.colorScheme.background,
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding(),
        ) {
            // Subtle top-right settings button only when disconnected
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(
                    onClick = onOpenSettings,
                    modifier = Modifier.semantics { contentDescription = "打开设置与连接" },
                ) {
                    Icon(
                        imageVector = Icons.Filled.Settings,
                        contentDescription = "设置与连接",
                        tint = MaterialTheme.colorScheme.onBackground.copy(alpha = 0.78f),
                    )
                }
            }

            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 24.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(
                    text = "Mimi",
                    style = MaterialTheme.typography.displaySmall,
                    fontWeight = FontWeight.Bold,
                    color = MaterialTheme.colorScheme.onBackground,
                )
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    text = "连接你的 Mimi Core，在手机上无缝继续对话与工作区",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onBackground.copy(alpha = 0.72f),
                    textAlign = TextAlign.Center,
                )

                Spacer(modifier = Modifier.height(28.dp))

                Card(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(20.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                ) {
                    Column(
                        modifier = Modifier.padding(20.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        OutlinedTextField(
                            value = uiState.serverUrlInput,
                            onValueChange = onServerUrlChanged,
                            label = { Text("服务器地址") },
                            placeholder = { Text("https://mimi.example:8443") },
                            singleLine = true,
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .semantics { contentDescription = "Mimi Server URL Input" },
                        )

                        OutlinedTextField(
                            value = passwordInput,
                            onValueChange = { passwordInput = it },
                            label = { Text("访问密码") },
                            singleLine = true,
                            shape = RoundedCornerShape(14.dp),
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

                        Button(
                            onClick = {
                                val pw = passwordInput
                                passwordInput = ""
                                onConnect(uiState.serverUrlInput, pw)
                            },
                            enabled = !uiState.isConnecting && uiState.serverUrlInput.isNotBlank(),
                            shape = RoundedCornerShape(24.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(48.dp)
                                .semantics { contentDescription = "Connect to Mimi Core Button" },
                        ) {
                            Text(if (uiState.isConnecting) "正在连接…" else "连接工作区")
                        }
                    }
                }

                Spacer(modifier = Modifier.height(16.dp))

                TextButton(onClick = onOpenDeviceBridge) {
                    Text(
                        text = "设备桥接与更多设置",
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.onBackground.copy(alpha = 0.72f),
                    )
                }
            }
        }
    }
}

/**
 * Level 2 secondary native Settings screen (`设置与连接`) with a single TopAppBar + Back button
 * and zero bottom NavigationBar.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun MimiSettingsScreen(
    section: MimiSettingsSection,
    onSelectSection: (MimiSettingsSection) -> Unit,
    onClose: () -> Unit,
    darkMode: Boolean,
    colorTheme: MimiColorTheme,
    onToggleDarkMode: () -> Unit,
    onToggleColorTheme: () -> Unit,
    remoteUiState: MimiRemoteUiState,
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
    pairingState: LocalPairingManager.PairingState,
    handoverActive: Boolean,
    displayCapability: VirtualDisplayController.DisplayCapability,
    paymentReadbackPending: Boolean,
    onRequestPairing: () -> Unit,
    onToggleHandover: () -> Unit,
    onStopAndRevoke: () -> Unit,
) {
    BackHandler(enabled = true) {
        onClose()
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        text = "设置与连接",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                },
                navigationIcon = {
                    IconButton(
                        onClick = onClose,
                        modifier = Modifier.semantics { contentDescription = "返回工作区" },
                    ) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.ArrowBack,
                            contentDescription = "返回",
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.background,
                    titleContentColor = MaterialTheme.colorScheme.onBackground,
                    navigationIconContentColor = MaterialTheme.colorScheme.onBackground,
                ),
            )
        },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .navigationBarsPadding()
                .imePadding(),
        ) {
            SingleChoiceSegmentedButtonRow(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 8.dp),
            ) {
                MimiSettingsSection.entries.forEachIndexed { index, item ->
                    SegmentedButton(
                        selected = section == item,
                        onClick = { onSelectSection(item) },
                        shape = SegmentedButtonDefaults.itemShape(
                            index = index,
                            count = MimiSettingsSection.entries.size,
                        ),
                        label = { Text(item.label) },
                    )
                }
            }

            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
            ) {
                when (section) {
                    MimiSettingsSection.CONNECTION -> {
                        MimiRemoteSessionsScreen(
                            uiState = remoteUiState,
                            darkMode = darkMode,
                            colorTheme = colorTheme,
                            onToggleDarkMode = onToggleDarkMode,
                            onToggleColorTheme = onToggleColorTheme,
                            onServerUrlChanged = onServerUrlChanged,
                            onConnect = onConnect,
                            onReconnect = onReconnect,
                            onDisconnect = onDisconnect,
                            onRevokeCurrentDevice = onRevokeCurrentDevice,
                            onRevokeDevice = onRevokeDevice,
                            onOpenSessionInWorkspace = onOpenSessionInWorkspace,
                            onCreateSession = onCreateSession,
                            onReturnToWorkspace = onReturnToWorkspace,
                            onBiometricVaultProbe = onBiometricVaultProbe,
                            biometricVaultStatus = biometricVaultStatus,
                        )
                    }

                    MimiSettingsSection.DEVICE_BRIDGE -> {
                        MimiDeviceBridgePanel(
                            pairingState = pairingState,
                            handoverActive = handoverActive,
                            displayCapability = displayCapability,
                            paymentReadbackPending = paymentReadbackPending,
                            onRequestPairing = onRequestPairing,
                            onToggleHandover = onToggleHandover,
                            onStopAndRevoke = onStopAndRevoke,
                        )
                    }
                }
            }
        }
    }
}

/**
 * Clean container for the independent opt-in Device Bridge inside Level 2 Settings.
 * Preserves all real on-device `DevicePolicyEnforcer` & `VirtualDisplayController` checks while
 * tucking technical diagnostics inside a collapsed expandable section.
 */
@Composable
private fun MimiDeviceBridgePanel(
    pairingState: LocalPairingManager.PairingState,
    handoverActive: Boolean,
    displayCapability: VirtualDisplayController.DisplayCapability,
    paymentReadbackPending: Boolean,
    onRequestPairing: () -> Unit,
    onToggleHandover: () -> Unit,
    onStopAndRevoke: () -> Unit,
) {
    val qqHardDenied = !DevicePolicyEnforcer.checkPackageHardDenial("com.tencent.mobileqq").allowed
    val weChatHardDenied = !DevicePolicyEnforcer.checkPackageHardDenial("com.tencent.mm").allowed
    var showDiagnostics by rememberSaveable { mutableStateOf(false) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        MimiDeviceAgentScreen(
            pairingState = pairingState,
            handoverActive = handoverActive,
            paymentReadbackPending = paymentReadbackPending,
            onRequestPairing = onRequestPairing,
            onToggleHandover = onToggleHandover,
            onStopAndRevoke = onStopAndRevoke,
            embedded = true,
        )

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
                        .semantics { contentDescription = "展开或收起设备桥接安全与诊断详情" },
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
                                text = "本地隐私保护策略与设备能力",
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
                            .padding(start = 16.dp, end = 16.dp, bottom = 14.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        HorizontalDivider(color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.08f))
                        Text(
                            text = "模块隔离：独立于主工作区运行，未手动配对前默认停用，不启用第二套对话循环或本地记忆库。",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.78f),
                        )
                        Text(
                            text = "隐私与安全拦截：QQ 硬拦截=$qqHardDenied • 微信硬拦截=$weChatHardDenied • 受保护界面 (FLAG_SECURE) 拒录已启用",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.72f),
                        )
                        Text(
                            text = "虚拟显示支持：API ${displayCapability.apiLevel}（supported=${displayCapability.virtualDisplaySupported}, recommendedTier=${displayCapability.recommendedTier}）",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.72f),
                        )
                        Text(
                            text = "当前配对纪元：Epoch ${pairingState.pairingEpoch}",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.72f),
                        )
                    }
                }
            }
        }
    }
}

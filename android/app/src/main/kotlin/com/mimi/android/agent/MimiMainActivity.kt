package com.mimi.android.agent

import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.view.KeyEvent
import android.webkit.CookieManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.view.WindowCompat
import androidx.lifecycle.lifecycleScope
import com.mimi.android.agent.display.VirtualDisplayController
import com.mimi.android.agent.pairing.LocalPairingManager
import com.mimi.android.agent.remote.AndroidKeystoreCredentialStore
import com.mimi.android.agent.remote.MimiRemoteClient
import com.mimi.android.agent.remote.MimiRemoteException
import com.mimi.android.agent.remote.MimiRemoteUiState
import com.mimi.android.agent.remote.MimiRemoteUrlPolicy
import com.mimi.android.agent.security.MimiKeystoreVault
import com.mimi.android.agent.theme.MimiColorTheme
import com.mimi.android.agent.theme.MimiDeviceAgentTheme
import com.mimi.android.agent.ui.MimiMainScreen
import com.mimi.android.agent.ui.MimiSettingsSection
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Primary LAUNCHER entry for the Mimi Android Client.
 *
 * Follows the 3-level ChatGPT Mobile hierarchy:
 * - Level 0: Fullscreen edge-to-edge Mimi Web Workspace (`MimiWorkspaceWebView`) when connected,
 *   or a sleek unauthenticated Welcome/Connect screen when disconnected.
 * - Level 1: Web's 82% slide drawer (`☰`) with native connection settings trigger via JS bridge.
 * - Level 2: Clean secondary native Settings sheet (`设置与连接`) hosting Server Connection
 *   management and the independent opt-in Device Bridge without any bottom NavigationBar.
 */
class MimiMainActivity : ComponentActivity() {

    private val credentialStore by lazy { AndroidKeystoreCredentialStore(applicationContext) }
    private val remoteClient by lazy { MimiRemoteClient(store = credentialStore) }
    private val pairingManager = LocalPairingManager()
    private val displayController = VirtualDisplayController()
    private val keystoreVault by lazy { MimiKeystoreVault(this) }

    private var showSettings by mutableStateOf(false)
    private var settingsSection by mutableStateOf(MimiSettingsSection.CONNECTION)
    private var darkMode by mutableStateOf(true)
    private var colorTheme by mutableStateOf(MimiColorTheme.MIST_BLUE)
    private var networkOnline by mutableStateOf(true)
    private var workspaceRefreshNonce by mutableIntStateOf(0)
    private var biometricVaultStatus by mutableStateOf<String?>(null)

    private var pairingState by mutableStateOf(pairingManager.state)
    private var handoverActive by mutableStateOf(displayController.handoverActive)
    private var remoteUiState by mutableStateOf(MimiRemoteUiState())

    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)

        val savedUrl = remoteClient.loadPersistedBaseUrl().orEmpty()
        val savedAuth = remoteClient.loadPersistedAuth()
        remoteUiState = MimiRemoteUiState(
            serverUrlInput = savedUrl,
            connectedBaseUrl = savedAuth?.baseUrl,
            auth = savedAuth,
            storageProtectionLabel = credentialStore.protectionDescription,
        )

        registerNetworkObserver()
        val handledLaunch = handleLaunchIntent(intent)
        if (!handledLaunch && savedAuth?.isAuthenticated == true) {
            performReconnect(preferredSessionId = null)
        }

        val displayCapability = displayController.probeCapability()

        setContent {
            SideEffect {
                val controller = WindowCompat.getInsetsController(window, window.decorView)
                controller.isAppearanceLightStatusBars = !darkMode
                controller.isAppearanceLightNavigationBars = !darkMode
            }

            MimiDeviceAgentTheme(theme = colorTheme, darkMode = darkMode) {
                MimiMainScreen(
                    showSettings = showSettings,
                    settingsSection = settingsSection,
                    onOpenSettings = { section ->
                        settingsSection = section
                        showSettings = true
                    },
                    onCloseSettings = { showSettings = false },
                    onSelectSettingsSection = { settingsSection = it },
                    darkMode = darkMode,
                    colorTheme = colorTheme,
                    onToggleDarkMode = { darkMode = !darkMode },
                    onToggleColorTheme = {
                        colorTheme = if (colorTheme == MimiColorTheme.MIST_BLUE) {
                            MimiColorTheme.QUIET_VIOLET
                        } else {
                            MimiColorTheme.MIST_BLUE
                        }
                    },
                    networkOnline = networkOnline,
                    remoteUiState = remoteUiState,
                    workspaceRefreshNonce = workspaceRefreshNonce,
                    onServerUrlChanged = { updated ->
                        remoteUiState = remoteUiState.copy(serverUrlInput = updated, lastError = null)
                    },
                    onConnect = { url, password ->
                        performSignIn(
                            rawUrl = url,
                            password = password,
                            preferredSessionId = remoteUiState.selectedSessionId,
                            closeSettingsOnSuccess = true,
                        )
                    },
                    onReconnect = {
                        performReconnect(preferredSessionId = remoteUiState.selectedSessionId)
                    },
                    onDisconnect = { performLocalDisconnect() },
                    onRevokeCurrentDevice = {
                        val auth = remoteUiState.auth
                        performRevokeDevice(tokenId = auth?.tokenId, deviceId = auth?.deviceId)
                    },
                    onRevokeDevice = { tokenId, deviceId ->
                        performRevokeDevice(tokenId = tokenId, deviceId = deviceId)
                    },
                    onOpenSessionInWorkspace = { sessionId ->
                        remoteUiState = remoteUiState.copy(selectedSessionId = sessionId, lastError = null)
                        showSettings = false
                    },
                    onCreateSession = { createNewSessionAndOpenWorkspace() },
                    onReturnToWorkspace = {
                        workspaceRefreshNonce++
                        showSettings = false
                    },
                    onBiometricVaultProbe = { probeBiometricVault() },
                    biometricVaultStatus = biometricVaultStatus,
                    pairingState = pairingState,
                    handoverActive = handoverActive,
                    displayCapability = displayCapability,
                    paymentReadbackPending = false,
                    onRequestPairing = {
                        pairingManager.beginExplicitPairing(
                            ownerRef = remoteUiState.context?.principal ?: "local-owner",
                            deviceId = remoteClient.deviceId(),
                        )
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

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleLaunchIntent(intent)
    }

    override fun onKeyUp(keyCode: Int, event: KeyEvent?): Boolean {
        if (keyCode == KeyEvent.KEYCODE_MENU) {
            showSettings = !showSettings
            return true
        }
        return super.onKeyUp(keyCode, event)
    }

    override fun onDestroy() {
        unregisterNetworkObserver()
        super.onDestroy()
    }

    /**
     * Supports deterministic launch configuration via intent extras while immediately clearing
     * sensitive extras from the retained Activity intent.
     */
    private fun handleLaunchIntent(launchIntent: Intent?): Boolean {
        if (launchIntent == null) return false
        val extraUrl = launchIntent.getStringExtra(EXTRA_REMOTE_URL)
        val extraPassword = launchIntent.getStringExtra(EXTRA_REMOTE_PASSWORD)
        val extraSessionId = launchIntent.getStringExtra(EXTRA_SESSION_ID)
        val extraTab = launchIntent.getStringExtra(EXTRA_INITIAL_TAB)
        val hasDarkMode = launchIntent.hasExtra(EXTRA_DARK_MODE)
        val extraDarkMode = launchIntent.getBooleanExtra(EXTRA_DARK_MODE, darkMode)

        // Immediately strip sensitive launch extras from the retained Activity intent.
        if (extraUrl != null || extraPassword != null || extraSessionId != null || extraTab != null || hasDarkMode) {
            setIntent(Intent(this, MimiMainActivity::class.java))
        } else {
            return false
        }

        if (hasDarkMode) {
            darkMode = extraDarkMode
        }

        val normalizedTab = extraTab?.trim()?.lowercase()
        val stayInSettings = when (normalizedTab) {
            "workspace" -> {
                showSettings = false
                false
            }
            "remote", "settings" -> {
                settingsSection = MimiSettingsSection.CONNECTION
                showSettings = true
                true
            }
            "bridge", "device_bridge" -> {
                settingsSection = MimiSettingsSection.DEVICE_BRIDGE
                showSettings = true
                true
            }
            else -> false
        }

        val cleanUrl = MimiRemoteUrlPolicy.sanitizeBaseUrl(extraUrl)
        if (cleanUrl != null) {
            remoteUiState = remoteUiState.copy(
                serverUrlInput = cleanUrl,
                selectedSessionId = extraSessionId ?: remoteUiState.selectedSessionId,
                lastError = null,
            )
            if (!extraPassword.isNullOrBlank()) {
                performSignIn(
                    rawUrl = cleanUrl,
                    password = extraPassword,
                    preferredSessionId = extraSessionId,
                    closeSettingsOnSuccess = !stayInSettings,
                )
                return true
            }
        } else if (!extraSessionId.isNullOrBlank()) {
            remoteUiState = remoteUiState.copy(selectedSessionId = extraSessionId)
        }
        return false
    }

    private fun performSignIn(
        rawUrl: String,
        password: String,
        preferredSessionId: String?,
        closeSettingsOnSuccess: Boolean,
    ) {
        val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim().ifBlank { "Mimi Android" }
        remoteUiState = remoteUiState.copy(
            isConnecting = true,
            lastError = null,
            statusBanner = "正在连接 Mimi Core…",
        )
        lifecycleScope.launch {
            val signInResult = withContext(Dispatchers.IO) {
                remoteClient.connectAndAuthenticate(rawUrl, password, deviceName)
            }
            signInResult.onSuccess { auth ->
                val syncResult = withContext(Dispatchers.IO) {
                    remoteClient.reconnectWithRetry(auth.baseUrl, auth, preferredSessionId = preferredSessionId)
                }
                syncResult.onSuccess { snapshot ->
                    remoteUiState = remoteUiState.copy(
                        serverUrlInput = auth.baseUrl,
                        connectedBaseUrl = auth.baseUrl,
                        auth = auth.copy(
                            principal = snapshot.context.principal ?: auth.principal,
                            profile = snapshot.context.profile ?: auth.profile,
                        ),
                        context = snapshot.context,
                        sessions = snapshot.sessions,
                        selectedSessionId = snapshot.selectedSessionId,
                        messages = snapshot.messages,
                        devices = snapshot.devices,
                        isConnecting = false,
                        isSyncing = false,
                        connectionDegraded = false,
                        statusBanner = "已连接到 Mimi Core（已同步 ${snapshot.sessions.size} 个会话）",
                        lastError = null,
                    )
                    workspaceRefreshNonce++
                    if (closeSettingsOnSuccess) {
                        showSettings = false
                    }
                }.onFailure { err ->
                    remoteUiState = remoteUiState.copy(
                        connectedBaseUrl = auth.baseUrl,
                        auth = auth,
                        isConnecting = false,
                        isSyncing = false,
                        connectionDegraded = true,
                        statusBanner = null,
                        lastError = err.message ?: "已登录，但同步会话失败，请稍后重试。",
                    )
                }
            }.onFailure { err ->
                remoteUiState = remoteUiState.copy(
                    isConnecting = false,
                    isSyncing = false,
                    statusBanner = null,
                    lastError = err.message ?: "连接失败，请检查服务器地址或访问密码。",
                )
            }
        }
    }

    private fun performReconnect(preferredSessionId: String?) {
        val auth = remoteUiState.auth ?: remoteClient.loadPersistedAuth()
        if (auth == null || !auth.isAuthenticated) {
            remoteUiState = remoteUiState.copy(lastError = "请先连接到 Mimi Core。")
            return
        }
        remoteUiState = remoteUiState.copy(
            isSyncing = true,
            lastError = null,
            statusBanner = "正在重新连接并同步会话…",
        )
        lifecycleScope.launch {
            val result = withContext(Dispatchers.IO) {
                remoteClient.reconnectWithRetry(
                    baseUrl = auth.baseUrl,
                    auth = auth,
                    preferredSessionId = preferredSessionId ?: remoteUiState.selectedSessionId,
                )
            }
            result.onSuccess { snapshot ->
                remoteUiState = remoteUiState.copy(
                    connectedBaseUrl = auth.baseUrl,
                    auth = auth.copy(
                        principal = snapshot.context.principal ?: auth.principal,
                        profile = snapshot.context.profile ?: auth.profile,
                    ),
                    context = snapshot.context,
                    sessions = snapshot.sessions,
                    selectedSessionId = snapshot.selectedSessionId,
                    messages = snapshot.messages,
                    devices = snapshot.devices,
                    isSyncing = false,
                    connectionDegraded = false,
                    statusBanner = "已同步 ${snapshot.sessions.size} 个会话",
                    lastError = null,
                )
                workspaceRefreshNonce++
            }.onFailure { err ->
                val unauthorized = (err as? MimiRemoteException)?.statusCode == 401
                if (unauthorized) {
                    clearWebViewSessionCookies()
                    remoteUiState = remoteUiState.copy(
                        connectedBaseUrl = null,
                        auth = null,
                        context = null,
                        sessions = emptyList(),
                        selectedSessionId = null,
                        messages = emptyList(),
                        devices = emptyList(),
                        isSyncing = false,
                        connectionDegraded = true,
                        statusBanner = null,
                        lastError = "登录状态已失效或已被撤销，请重新登录。",
                    )
                } else {
                    remoteUiState = remoteUiState.copy(
                        isSyncing = false,
                        connectionDegraded = true,
                        statusBanner = null,
                        lastError = err.message ?: "重新连接失败，请检查网络。",
                    )
                }
            }
        }
    }

    private fun createNewSessionAndOpenWorkspace() {
        val baseUrl = remoteUiState.connectedBaseUrl ?: return
        val auth = remoteUiState.auth ?: return
        remoteUiState = remoteUiState.copy(isSyncing = true, lastError = null)
        lifecycleScope.launch {
            val created = withContext(Dispatchers.IO) {
                remoteClient.createSession(baseUrl, auth, title = "新对话")
            }
            created.onSuccess { session ->
                performReconnect(preferredSessionId = session.id)
                showSettings = false
            }.onFailure { err ->
                remoteUiState = remoteUiState.copy(
                    isSyncing = false,
                    lastError = err.message ?: "新建会话失败。",
                )
            }
        }
    }

    private fun performRevokeDevice(tokenId: String?, deviceId: String?) {
        val baseUrl = remoteUiState.connectedBaseUrl ?: return
        val auth = remoteUiState.auth ?: return
        remoteUiState = remoteUiState.copy(isSyncing = true, lastError = null)
        lifecycleScope.launch {
            val result = withContext(Dispatchers.IO) {
                remoteClient.revokeDevice(baseUrl, auth, tokenId = tokenId, deviceId = deviceId)
            }
            result.onSuccess {
                val revokedSelf = (tokenId != null && tokenId == auth.tokenId) ||
                    (deviceId != null && deviceId == auth.deviceId) ||
                    (tokenId == null && deviceId == null)
                if (revokedSelf) {
                    clearWebViewSessionCookies()
                    remoteUiState = remoteUiState.copy(
                        connectedBaseUrl = null,
                        auth = null,
                        context = null,
                        sessions = emptyList(),
                        selectedSessionId = null,
                        messages = emptyList(),
                        devices = emptyList(),
                        isSyncing = false,
                        statusBanner = "已撤销当前设备授权并退出登录。",
                        lastError = null,
                    )
                } else {
                    performReconnect(preferredSessionId = remoteUiState.selectedSessionId)
                }
            }.onFailure { err ->
                remoteUiState = remoteUiState.copy(
                    isSyncing = false,
                    lastError = err.message ?: "撤销设备授权失败。",
                )
            }
        }
    }

    private fun performLocalDisconnect() {
        remoteClient.signOutLocal()
        clearWebViewSessionCookies()
        remoteUiState = MimiRemoteUiState(
            serverUrlInput = remoteUiState.serverUrlInput,
            storageProtectionLabel = credentialStore.protectionDescription,
            statusBanner = "已断开连接并清除本地凭证。",
        )
    }

    private fun clearWebViewSessionCookies() {
        runCatching {
            val cm = CookieManager.getInstance()
            cm.removeAllCookies(null)
            cm.flush()
        }
    }

    private fun probeBiometricVault() {
        val signal = CancellationSignal()
        keystoreVault.encrypt("mimi-vault-probe".toByteArray(), signal) { result ->
            biometricVaultStatus = result.fold(
                onSuccess = { "硬件生物识别保险库验证通过（已加密 ${it.size} 字节）。" },
                onFailure = { "需要设备已录入强生物识别信息后才可使用硬件保险库（${it.message ?: "当前不可用"}）。" },
            )
        }
    }

    private fun registerNetworkObserver() {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        val active = cm.activeNetwork?.let { cm.getNetworkCapabilities(it) }
        networkOnline = active?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                runOnUiThread { networkOnline = true }
            }

            override fun onLost(network: Network) {
                runOnUiThread { networkOnline = false }
            }
        }
        networkCallback = callback
        runCatching { cm.registerDefaultNetworkCallback(callback) }
    }

    private fun unregisterNetworkObserver() {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        networkCallback?.let { cb ->
            runCatching { cm.unregisterNetworkCallback(cb) }
        }
        networkCallback = null
    }

    companion object {
        const val EXTRA_REMOTE_URL = "com.mimi.android.extra.REMOTE_URL"
        const val EXTRA_REMOTE_PASSWORD = "com.mimi.android.extra.REMOTE_PASSWORD"
        const val EXTRA_SESSION_ID = "com.mimi.android.extra.SESSION_ID"
        const val EXTRA_INITIAL_TAB = "com.mimi.android.extra.INITIAL_TAB"
        const val EXTRA_DARK_MODE = "com.mimi.android.extra.DARK_MODE"
    }
}

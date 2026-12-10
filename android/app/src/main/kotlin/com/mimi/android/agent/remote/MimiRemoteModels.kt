package com.mimi.android.agent.remote

/**
 * Models for the Mimi Android full client talking to the existing Mimi Core / Remote API.
 * All credential fields are redacted in [toString] so tokens and cookies never leak into logs.
 */
enum class RemoteAuthMode {
    NONE,
    REMOTE_SESSION_TOKEN,
    LOCAL_LOGIN_COOKIE,
}

data class RemoteSessionAuth(
    val baseUrl: String,
    val authMode: RemoteAuthMode,
    val token: String? = null,
    val tokenId: String? = null,
    val cookiePair: String? = null,
    val principal: String? = null,
    val profile: String? = null,
    val deviceId: String = "android-client",
    val deviceName: String = "Mimi Android",
    val expiresAt: Double? = null,
) {
    val isAuthenticated: Boolean
        get() = when (authMode) {
            RemoteAuthMode.REMOTE_SESSION_TOKEN -> !token.isNullOrBlank()
            RemoteAuthMode.LOCAL_LOGIN_COOKIE -> !cookiePair.isNullOrBlank()
            RemoteAuthMode.NONE -> false
        }

    fun maskedCredentialPreview(): String = when (authMode) {
        RemoteAuthMode.REMOTE_SESSION_TOKEN -> {
            val prefix = token?.take(8)?.takeIf { it.startsWith("mimi_rt_") } ?: "token"
            "$prefix•••• (Keystore-sealed)"
        }
        RemoteAuthMode.LOCAL_LOGIN_COOKIE -> "ui26_session=•••• (Keystore-sealed)"
        RemoteAuthMode.NONE -> "Not signed in"
    }

    override fun toString(): String =
        "RemoteSessionAuth(baseUrl=$baseUrl, authMode=$authMode, tokenId=$tokenId, " +
            "principal=$principal, profile=$profile, deviceId=$deviceId, hasSecret=$isAuthenticated)"
}

data class MimiContextSnapshot(
    val authenticated: Boolean,
    val principal: String?,
    val profile: String?,
    val fixture: Boolean,
    val remoteEnabled: Boolean,
    val features: List<String>,
    val allowedSessions: List<String>,
)

data class MimiSessionSummary(
    val id: String,
    val title: String,
    val conversationKind: String = "ordinary",
    val updatedAt: String? = null,
)

data class MimiChatMessage(
    val id: String,
    val role: String,
    val content: String,
    val runId: String? = null,
    val createdAt: String? = null,
)

data class MimiRemoteDevice(
    val tokenId: String,
    val deviceId: String,
    val deviceName: String,
    val profile: String?,
    val revoked: Boolean,
)

data class MimiSendReplyResult(
    val sessionId: String,
    val runId: String?,
    val assistantReply: String,
    val eventsReceived: Int,
    val completed: Boolean,
    val errorCode: String? = null,
)

data class MimiReconnectSnapshot(
    val context: MimiContextSnapshot,
    val sessions: List<MimiSessionSummary>,
    val selectedSessionId: String?,
    val messages: List<MimiChatMessage>,
    val devices: List<MimiRemoteDevice>,
    val attemptsUsed: Int,
)

data class MimiRemoteUiState(
    val serverUrlInput: String = "",
    val connectedBaseUrl: String? = null,
    val auth: RemoteSessionAuth? = null,
    val context: MimiContextSnapshot? = null,
    val sessions: List<MimiSessionSummary> = emptyList(),
    val selectedSessionId: String? = null,
    val messages: List<MimiChatMessage> = emptyList(),
    val devices: List<MimiRemoteDevice> = emptyList(),
    val isConnecting: Boolean = false,
    val isSyncing: Boolean = false,
    val isSending: Boolean = false,
    val connectionDegraded: Boolean = false,
    val statusBanner: String? = null,
    val lastError: String? = null,
    val storageProtectionLabel: String = "AndroidKeyStore AES-256-GCM",
) {
    val isConnected: Boolean
        get() = connectedBaseUrl != null && auth?.isAuthenticated == true && context?.authenticated == true
}

package com.mimi.android.agent.remote

import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.IOException
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets

/**
 * Low-level HTTP transport abstraction so [MimiRemoteClient] can be unit-tested on JVM
 * without live sockets while using non-redirecting [HttpURLConnection] on Android.
 */
interface RemoteHttpTransport {
    data class HttpResponse(
        val statusCode: Int,
        val headers: Map<String, List<String>>,
        val body: String,
    ) {
        fun firstHeader(name: String): String? =
            headers.entries.firstOrNull { it.key.equals(name, ignoreCase = true) }?.value?.firstOrNull()

        fun allHeaders(name: String): List<String> =
            headers.entries
                .filter { it.key.equals(name, ignoreCase = true) }
                .flatMap { it.value }
    }

    @Throws(IOException::class)
    fun execute(
        method: String,
        url: String,
        headers: Map<String, String>,
        body: String? = null,
        readTimeoutMs: Int = 30_000,
    ): HttpResponse
}

/**
 * Production transport using [HttpURLConnection] with redirects strictly disabled
 * (`instanceFollowRedirects = false`) so passwords and Bearer tokens are never replayed.
 */
class HttpURLConnectionRemoteTransport(
    private val connectTimeoutMs: Int = 10_000,
) : RemoteHttpTransport {
    override fun execute(
        method: String,
        url: String,
        headers: Map<String, String>,
        body: String?,
        readTimeoutMs: Int,
    ): RemoteHttpTransport.HttpResponse {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            instanceFollowRedirects = false
            useCaches = false
            connectTimeout = connectTimeoutMs
            readTimeout = readTimeoutMs
            doInput = true
            headers.forEach { (k, v) -> setRequestProperty(k, v) }
            if (body != null) {
                val payload = body.toByteArray(StandardCharsets.UTF_8)
                doOutput = true
                setFixedLengthStreamingMode(payload.size)
                outputStream.use { it.write(payload) }
            }
        }
        return try {
            val status = conn.responseCode
            val stream = if (status in 200..399) conn.inputStream else conn.errorStream
            val text = if (stream != null) {
                BufferedReader(InputStreamReader(stream, StandardCharsets.UTF_8)).use { reader ->
                    val sb = StringBuilder()
                    val buf = CharArray(4096)
                    var total = 0
                    while (true) {
                        val read = reader.read(buf)
                        if (read <= 0) break
                        total += read
                        if (total > MAX_RESPONSE_CHARS) {
                            throw IOException("Response body exceeds safety limit")
                        }
                        sb.append(buf, 0, read)
                    }
                    sb.toString()
                }
            } else {
                ""
            }
            val normalizedHeaders = linkedMapOf<String, List<String>>()
            conn.headerFields.forEach { (k, v) ->
                if (k != null && v != null) {
                    normalizedHeaders[k] = v
                }
            }
            RemoteHttpTransport.HttpResponse(status, normalizedHeaders, text)
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        private const val MAX_RESPONSE_CHARS = 8 * 1024 * 1024
    }
}

class MimiRemoteException(
    val statusCode: Int?,
    val errorCode: String,
    override val message: String,
) : Exception(message)

/**
 * Native client for the EXISTING Mimi Core / Remote HTTP API:
 * - `POST /api/remote/session`
 * - `POST /api/local-login` (loopback fallback)
 * - `GET  /api/context`
 * - `GET/POST /api/features/target_role/sessions`
 * - `GET  /api/features/target_role/sessions/<id>/messages`
 * - `POST /api/features/target_role/sessions/<id>/chat/stream`
 * - `GET  /api/remote/devices`
 * - `POST /api/remote/devices/revoke`
 */
class MimiRemoteClient(
    private val transport: RemoteHttpTransport = HttpURLConnectionRemoteTransport(),
    private val store: MimiCredentialStore = InMemoryCredentialStore(),
    private val retryDelayMillis: (Int) -> Unit = { ms -> Thread.sleep(ms.toLong()) },
) {
    val credentialStore: MimiCredentialStore get() = store

    fun loadPersistedBaseUrl(): String? = store.loadSavedBaseUrl()
    fun loadPersistedAuth(): RemoteSessionAuth? = store.loadAuth()
    fun deviceId(): String = store.getOrCreateDeviceId()

    fun signOutLocal() {
        store.clearAllForAccountSwitch()
    }

    /**
     * Authenticates with Mimi Core. Tries `/api/remote/session` first; if remote session
     * mode is disabled (`404`/`503`) on a loopback/emulator origin, falls back to `/api/local-login`.
     * Never falls back on `401` (wrong credential) or non-loopback hosts.
     */
    fun connectAndAuthenticate(
        rawBaseUrl: String,
        password: String,
        deviceName: String = "Mimi Android",
    ): Result<RemoteSessionAuth> {
        val baseUrl = MimiRemoteUrlPolicy.sanitizeBaseUrl(rawBaseUrl)
            ?: return Result.failure(
                MimiRemoteException(
                    null,
                    "INVALID_URL",
                    "Use an HTTPS Mimi server URL (cleartext HTTP is allowed only for 10.0.2.2, 127.0.0.1, or localhost).",
                ),
            )
        if (password.isBlank()) {
            return Result.failure(MimiRemoteException(null, "PASSWORD_REQUIRED", "Access password is required."))
        }

        // State isolation: changing target server clears any previous account credentials immediately.
        store.saveBaseUrl(baseUrl)

        val remoteResult = signInRemoteSession(baseUrl, password, deviceId(), deviceName)
        if (remoteResult.isSuccess) {
            return remoteResult
        }
        val err = remoteResult.exceptionOrNull() as? MimiRemoteException
        val host = runCatching { java.net.URI(baseUrl).host }.getOrNull()
        val canFallbackLoopback = err != null &&
            (err.statusCode == 404 || err.statusCode == 503) &&
            MimiRemoteUrlPolicy.isLoopbackCleartextHost(host)
        if (canFallbackLoopback) {
            return signInLocalLogin(baseUrl, password, deviceId(), deviceName)
        }
        return remoteResult
    }

    fun signInRemoteSession(
        rawBaseUrl: String,
        password: String,
        deviceId: String = this.deviceId(),
        deviceName: String = "Mimi Android",
    ): Result<RemoteSessionAuth> = runCatching {
        val baseUrl = MimiRemoteUrlPolicy.sanitizeBaseUrl(rawBaseUrl)
            ?: throw MimiRemoteException(null, "INVALID_URL", "Invalid Mimi server URL.")
        val payload = JSONObject()
            .put("password", password)
            .put("device_id", deviceId)
            .put("device_name", deviceName.take(64).ifBlank { "Mimi Android" })
            .toString()
        val resp = transport.execute(
            method = "POST",
            url = "$baseUrl/api/remote/session",
            headers = mapOf(
                "Content-Type" to "application/json",
                "Accept" to "application/json",
                "Origin" to baseUrl,
                "X-Mimi-CSRF" to "1",
            ),
            body = payload,
        )
        if (resp.statusCode != 200) {
            throw parseApiError(resp, "Remote sign-in rejected (HTTP ${resp.statusCode}).")
        }
        val json = JSONObject(resp.body)
        val token = json.optString("token", "")
        if (!token.startsWith("mimi_rt_") || !MimiRemoteUrlPolicy.isValidHeaderSecret(token)) {
            throw MimiRemoteException(200, "INVALID_TOKEN", "Server did not issue a valid remote session token.")
        }
        val auth = RemoteSessionAuth(
            baseUrl = baseUrl,
            authMode = RemoteAuthMode.REMOTE_SESSION_TOKEN,
            token = token,
            tokenId = json.optString("token_id", "").ifBlank { null },
            principal = json.optString("principal", "").ifBlank { null },
            profile = json.optString("profile", "").ifBlank { null },
            deviceId = json.optString("device_id", deviceId),
            deviceName = json.optString("device_name", deviceName),
            expiresAt = if (json.has("expires_at") && !json.isNull("expires_at")) json.optDouble("expires_at") else null,
        )
        store.saveAuth(auth)
        auth
    }

    fun signInLocalLogin(
        rawBaseUrl: String,
        password: String,
        deviceId: String = this.deviceId(),
        deviceName: String = "Mimi Android",
    ): Result<RemoteSessionAuth> = runCatching {
        val baseUrl = MimiRemoteUrlPolicy.sanitizeBaseUrl(rawBaseUrl)
            ?: throw MimiRemoteException(null, "INVALID_URL", "Invalid Mimi server URL.")
        val payload = JSONObject().put("password", password).toString()
        val resp = transport.execute(
            method = "POST",
            url = "$baseUrl/api/local-login",
            headers = mapOf(
                "Content-Type" to "application/json",
                "Accept" to "application/json",
                "Origin" to baseUrl,
            ),
            body = payload,
        )
        if (resp.statusCode != 200) {
            throw parseApiError(resp, "Local sign-in rejected (HTTP ${resp.statusCode}).")
        }
        val cookiePair = extractSessionCookie(resp.allHeaders("Set-Cookie"), "ui26_session")
            ?: throw MimiRemoteException(200, "MISSING_SESSION_COOKIE", "Server did not set ui26_session cookie.")
        val provisional = RemoteSessionAuth(
            baseUrl = baseUrl,
            authMode = RemoteAuthMode.LOCAL_LOGIN_COOKIE,
            cookiePair = cookiePair,
            deviceId = deviceId,
            deviceName = deviceName,
        )
        val ctx = fetchContext(baseUrl, provisional).getOrThrow()
        if (!ctx.authenticated) {
            throw MimiRemoteException(401, "AUTH_REQUIRED", "Local session cookie was not authenticated by /api/context.")
        }
        val verified = provisional.copy(principal = ctx.principal, profile = ctx.profile)
        store.saveAuth(verified)
        verified
    }

    fun fetchContext(baseUrl: String, auth: RemoteSessionAuth?): Result<MimiContextSnapshot> = runCatching {
        val cleanBase = MimiRemoteUrlPolicy.sanitizeBaseUrl(baseUrl)
            ?: throw MimiRemoteException(null, "INVALID_URL", "Invalid Mimi server URL.")
        val resp = transport.execute(
            method = "GET",
            url = "$cleanBase/api/context",
            headers = buildHeaders(cleanBase, auth, write = false),
        )
        if (resp.statusCode != 200) {
            if (resp.statusCode == 401) store.clearAuth()
            throw parseApiError(resp, "Failed to fetch /api/context (HTTP ${resp.statusCode}).")
        }
        parseContextJson(resp.body)
    }

    fun listSessions(baseUrl: String, auth: RemoteSessionAuth): Result<List<MimiSessionSummary>> = runCatching {
        val cleanBase = requireMatchingOrigin(baseUrl, auth)
        val resp = transport.execute(
            method = "GET",
            url = "$cleanBase/api/features/target_role/sessions",
            headers = buildHeaders(cleanBase, auth, write = false),
        )
        if (resp.statusCode != 200) {
            if (resp.statusCode == 401) store.clearAuth()
            throw parseApiError(resp, "Failed to list sessions (HTTP ${resp.statusCode}).")
        }
        parseSessionsJson(resp.body)
    }

    fun createSession(baseUrl: String, auth: RemoteSessionAuth, title: String? = null): Result<MimiSessionSummary> =
        runCatching {
            val cleanBase = requireMatchingOrigin(baseUrl, auth)
            val body = JSONObject().apply {
                if (!title.isNullOrBlank()) put("title", title.trim())
            }.toString()
            val resp = transport.execute(
                method = "POST",
                url = "$cleanBase/api/features/target_role/sessions",
                headers = buildHeaders(cleanBase, auth, write = true),
                body = body,
            )
            if (resp.statusCode !in 200..299) {
                if (resp.statusCode == 401) store.clearAuth()
                throw parseApiError(resp, "Failed to create session (HTTP ${resp.statusCode}).")
            }
            parseCreatedSessionJson(resp.body)
        }

    fun fetchMessages(
        baseUrl: String,
        auth: RemoteSessionAuth,
        sessionId: String,
    ): Result<List<MimiChatMessage>> = runCatching {
        val cleanBase = requireMatchingOrigin(baseUrl, auth)
        val encodedId = MimiRemoteUrlPolicy.encodePathSegment(sessionId)
        val resp = transport.execute(
            method = "GET",
            url = "$cleanBase/api/features/target_role/sessions/$encodedId/messages",
            headers = buildHeaders(cleanBase, auth, write = false),
        )
        if (resp.statusCode != 200) {
            if (resp.statusCode == 401) store.clearAuth()
            throw parseApiError(resp, "Failed to fetch messages (HTTP ${resp.statusCode}).")
        }
        parseMessagesJson(resp.body)
    }

    fun sendMessageStream(
        baseUrl: String,
        auth: RemoteSessionAuth,
        sessionId: String,
        message: String,
    ): Result<MimiSendReplyResult> = runCatching {
        val cleanBase = requireMatchingOrigin(baseUrl, auth)
        val trimmed = message.trim()
        if (trimmed.isEmpty()) {
            throw MimiRemoteException(null, "EMPTY_MESSAGE", "Message cannot be empty.")
        }
        val encodedId = MimiRemoteUrlPolicy.encodePathSegment(sessionId)
        val payload = JSONObject().put("message", trimmed).toString()
        val resp = transport.execute(
            method = "POST",
            url = "$cleanBase/api/features/target_role/sessions/$encodedId/chat/stream",
            headers = buildHeaders(cleanBase, auth, write = true, accept = "text/event-stream"),
            body = payload,
            readTimeoutMs = 90_000,
        )
        if (resp.statusCode !in 200..299) {
            if (resp.statusCode == 401) store.clearAuth()
            throw parseApiError(resp, "Send failed (HTTP ${resp.statusCode}).")
        }
        parseSseStream(sessionId, resp.body)
    }

    fun listDevices(baseUrl: String, auth: RemoteSessionAuth): Result<List<MimiRemoteDevice>> = runCatching {
        val cleanBase = requireMatchingOrigin(baseUrl, auth)
        val resp = transport.execute(
            method = "GET",
            url = "$cleanBase/api/remote/devices",
            headers = buildHeaders(cleanBase, auth, write = false),
        )
        if (resp.statusCode == 404 || resp.statusCode == 503) {
            return@runCatching emptyList()
        }
        if (resp.statusCode != 200) {
            if (resp.statusCode == 401) store.clearAuth()
            throw parseApiError(resp, "Failed to list remote devices (HTTP ${resp.statusCode}).")
        }
        parseDevicesJson(resp.body)
    }

    fun revokeDevice(
        baseUrl: String,
        auth: RemoteSessionAuth,
        tokenId: String? = null,
        deviceId: String? = null,
        reason: String = "android_user_revoked",
    ): Result<List<String>> = runCatching {
        val cleanBase = requireMatchingOrigin(baseUrl, auth)
        val payload = JSONObject().apply {
            put("reason", reason)
            if (!tokenId.isNullOrBlank()) put("token_id", tokenId)
            if (!deviceId.isNullOrBlank()) put("device_id", deviceId)
        }.toString()
        val resp = transport.execute(
            method = "POST",
            url = "$cleanBase/api/remote/devices/revoke",
            headers = buildHeaders(cleanBase, auth, write = true),
            body = payload,
        )
        if (resp.statusCode !in 200..299) {
            if (resp.statusCode == 401) store.clearAuth()
            throw parseApiError(resp, "Device revoke failed (HTTP ${resp.statusCode}).")
        }
        val revokedIds = mutableListOf<String>()
        val arr = JSONObject(resp.body).optJSONArray("revoked_token_ids")
        if (arr != null) {
            for (i in 0 until arr.length()) {
                revokedIds.add(arr.optString(i))
            }
        }
        val revokedSelf = (tokenId != null && tokenId == auth.tokenId) ||
            (deviceId != null && deviceId == auth.deviceId) ||
            (tokenId == null && deviceId == null)
        if (revokedSelf) {
            store.clearAllForAccountSwitch()
        }
        revokedIds
    }

    /**
     * Verifies `/api/context`, fetches same-Core sessions, refreshes active session messages,
     * and reloads remote devices with bounded retry on transient transport errors.
     * Immediately fails closed and wipes local credentials on HTTP 401 (`AUTH_RETIRED` / `AUTH_REQUIRED`).
     */
    fun reconnectWithRetry(
        baseUrl: String,
        auth: RemoteSessionAuth,
        preferredSessionId: String? = null,
        maxAttempts: Int = 3,
    ): Result<MimiReconnectSnapshot> {
        var lastFailure: Throwable? = null
        val boundedMax = maxAttempts.coerceIn(1, 5)
        for (attempt in 1..boundedMax) {
            val ctxResult = fetchContext(baseUrl, auth)
            if (ctxResult.isFailure) {
                val err = ctxResult.exceptionOrNull()
                lastFailure = err
                if (err is MimiRemoteException && err.statusCode == 401) {
                    store.clearAllForAccountSwitch()
                    return Result.failure(err)
                }
                if (attempt < boundedMax) {
                    retryDelayMillis(attempt * 250)
                    continue
                }
                return Result.failure(err ?: IOException("Reconnect failed"))
            }
            val ctx = ctxResult.getOrThrow()
            if (!ctx.authenticated) {
                store.clearAllForAccountSwitch()
                return Result.failure(
                    MimiRemoteException(401, "AUTH_REQUIRED", "Session is no longer authenticated by Mimi Core."),
                )
            }
            val sessionsResult = listSessions(baseUrl, auth)
            if (sessionsResult.isFailure) {
                val err = sessionsResult.exceptionOrNull()
                lastFailure = err
                if (err is MimiRemoteException && err.statusCode == 401) {
                    store.clearAllForAccountSwitch()
                    return Result.failure(err)
                }
                if (attempt < boundedMax) {
                    retryDelayMillis(attempt * 250)
                    continue
                }
                return Result.failure(err ?: IOException("Failed to list sessions"))
            }
            val sessions = sessionsResult.getOrThrow()
            val activeSessionId = when {
                preferredSessionId != null && sessions.any { it.id == preferredSessionId } -> preferredSessionId
                else -> sessions.firstOrNull()?.id
            }
            val messages = if (activeSessionId != null) {
                fetchMessages(baseUrl, auth, activeSessionId).getOrElse { emptyList() }
            } else {
                emptyList()
            }
            val devices = if (ctx.remoteEnabled) {
                listDevices(baseUrl, auth).getOrElse { emptyList() }
            } else {
                emptyList()
            }
            return Result.success(
                MimiReconnectSnapshot(
                    context = ctx,
                    sessions = sessions,
                    selectedSessionId = activeSessionId,
                    messages = messages,
                    devices = devices,
                    attemptsUsed = attempt,
                ),
            )
        }
        return Result.failure(lastFailure ?: IOException("Reconnect failed"))
    }

    private fun requireMatchingOrigin(baseUrl: String, auth: RemoteSessionAuth): String {
        val cleanBase = MimiRemoteUrlPolicy.sanitizeBaseUrl(baseUrl)
            ?: throw MimiRemoteException(null, "INVALID_URL", "Invalid Mimi server URL.")
        if (!MimiRemoteUrlPolicy.isAuthorizedOrigin(cleanBase, auth.baseUrl)) {
            throw MimiRemoteException(null, "ORIGIN_MISMATCH", "Credential origin does not match target Mimi Core URL.")
        }
        if (!auth.isAuthenticated) {
            throw MimiRemoteException(401, "AUTH_REQUIRED", "Not authenticated.")
        }
        return cleanBase
    }

    private fun buildHeaders(
        cleanBase: String,
        auth: RemoteSessionAuth?,
        write: Boolean,
        accept: String = "application/json",
    ): Map<String, String> {
        val headers = linkedMapOf(
            "Accept" to accept,
            "Origin" to cleanBase,
        )
        if (write) {
            headers["Content-Type"] = "application/json"
            headers["X-Mimi-CSRF"] = "1"
        }
        if (auth != null) {
            when (auth.authMode) {
                RemoteAuthMode.REMOTE_SESSION_TOKEN -> {
                    val token = auth.token
                    if (!token.isNullOrBlank() && MimiRemoteUrlPolicy.isValidHeaderSecret(token)) {
                        headers["Authorization"] = "Bearer $token"
                    }
                }
                RemoteAuthMode.LOCAL_LOGIN_COOKIE -> {
                    val cookie = auth.cookiePair
                    if (!cookie.isNullOrBlank() && MimiRemoteUrlPolicy.isValidHeaderSecret(cookie)) {
                        headers["Cookie"] = cookie
                    }
                }
                RemoteAuthMode.NONE -> Unit
            }
        }
        return headers
    }

    private fun parseApiError(resp: RemoteHttpTransport.HttpResponse, fallbackMessage: String): MimiRemoteException {
        val parsed = runCatching {
            val root = JSONObject(resp.body)
            val errObj = root.optJSONObject("error")
            val code = errObj?.optString("code", "")?.ifBlank { null }
                ?: root.optString("code", "").ifBlank { null }
            val msg = errObj?.optString("message", "")?.ifBlank { null }
                ?: root.optString("message", "").ifBlank { null }
            code to msg
        }.getOrNull()
        return MimiRemoteException(
            statusCode = resp.statusCode,
            errorCode = parsed?.first ?: "HTTP_${resp.statusCode}",
            message = parsed?.second ?: fallbackMessage,
        )
    }

    companion object {
        internal fun extractSessionCookie(setCookieHeaders: List<String>, cookieName: String): String? {
            for (header in setCookieHeaders) {
                val firstSegment = header.substringBefore(';').trim()
                val eq = firstSegment.indexOf('=')
                if (eq > 0 && firstSegment.substring(0, eq).trim() == cookieName) {
                    val value = firstSegment.substring(eq + 1).trim()
                    if (value.isNotEmpty() && MimiRemoteUrlPolicy.isValidHeaderSecret(value)) {
                        return "$cookieName=$value"
                    }
                }
            }
            return null
        }

        internal fun parseContextJson(raw: String): MimiContextSnapshot {
            val root = JSONObject(raw)
            val authObj = root.optJSONObject("auth") ?: JSONObject()
            return MimiContextSnapshot(
                authenticated = authObj.optBoolean("authenticated", false),
                principal = authObj.optString("principal", "").ifBlank { null },
                profile = authObj.optString("profile", "").ifBlank { null },
                fixture = root.optBoolean("fixture", false),
                remoteEnabled = root.optBoolean("remote_enabled", false),
                features = jsonStringList(root.optJSONArray("features")),
                allowedSessions = jsonStringList(authObj.optJSONArray("allowed_sessions")),
            )
        }

        internal fun parseSessionsJson(raw: String): List<MimiSessionSummary> {
            val root = JSONObject(raw)
            val arr = root.optJSONArray("data") ?: return emptyList()
            val out = mutableListOf<MimiSessionSummary>()
            for (i in 0 until arr.length()) {
                val item = arr.optJSONObject(i) ?: continue
                val id = item.optString("id", "").ifBlank { item.optString("session_id", "") }
                if (id.isBlank()) continue
                val title = item.optString("title", "").ifBlank { "Session $id" }
                val kind = item.optString("conversation_kind", "ordinary")
                val updatedAt = item.optString("updated_at", "").ifBlank { null }
                out.add(MimiSessionSummary(id = id, title = title, conversationKind = kind, updatedAt = updatedAt))
            }
            return out
        }

        internal fun parseCreatedSessionJson(raw: String): MimiSessionSummary {
            val root = JSONObject(raw)
            val session = root.optJSONObject("session") ?: root
            val id = session.optString("id", "").ifBlank { session.optString("session_id", "") }
            if (id.isBlank()) {
                throw MimiRemoteException(200, "INVALID_RESPONSE", "Created session payload missing id.")
            }
            val title = session.optString("title", "").ifBlank { "Session $id" }
            return MimiSessionSummary(id = id, title = title)
        }

        internal fun parseMessagesJson(raw: String): List<MimiChatMessage> {
            val root = JSONObject(raw)
            val arr = root.optJSONArray("data") ?: return emptyList()
            val out = mutableListOf<MimiChatMessage>()
            for (i in 0 until arr.length()) {
                val row = arr.optJSONObject(i) ?: continue
                val role = row.optString("role", "")
                if (role.isBlank()) continue
                if (row.optString("display_kind", "") == "hidden") continue
                val id = row.opt("id")?.toString()?.takeIf { it.isNotBlank() } ?: "msg-$i"
                val contentText = extractMessageText(row)
                val runId = row.optString("run_id", "").ifBlank {
                    row.optJSONObject("native_message_identity")?.optString("run_id", "")?.ifBlank { null }
                }
                val createdAt = row.optString("created_at", "").ifBlank { null }
                out.add(
                    MimiChatMessage(
                        id = id,
                        role = role,
                        content = contentText,
                        runId = runId,
                        createdAt = createdAt,
                    ),
                )
            }
            return out
        }

        internal fun parseDevicesJson(raw: String): List<MimiRemoteDevice> {
            val root = JSONObject(raw)
            val arr = root.optJSONArray("devices") ?: return emptyList()
            val out = mutableListOf<MimiRemoteDevice>()
            for (i in 0 until arr.length()) {
                val item = arr.optJSONObject(i) ?: continue
                val tokenId = item.optString("token_id", "")
                val deviceId = item.optString("device_id", "")
                if (tokenId.isBlank() && deviceId.isBlank()) continue
                out.add(
                    MimiRemoteDevice(
                        tokenId = tokenId,
                        deviceId = deviceId,
                        deviceName = item.optString("device_name", "Mimi Client"),
                        profile = item.optString("profile", "").ifBlank { null },
                        revoked = item.optBoolean("revoked", false),
                    ),
                )
            }
            return out
        }

        /**
         * Parses blank-line-terminated SSE frames from `/api/features/target_role/sessions/<id>/chat/stream`.
         */
        internal fun parseSseStream(sessionId: String, rawStream: String): MimiSendReplyResult {
            var eventName = "message"
            val dataLines = mutableListOf<String>()
            var runId: String? = null
            val deltaBuilder = StringBuilder()
            var finalContent: String? = null
            var eventsCount = 0
            var completed = false
            var errorCode: String? = null

            fun dispatchFrame() {
                if (dataLines.isEmpty()) {
                    eventName = "message"
                    return
                }
                val payloadText = dataLines.joinToString("\n")
                dataLines.clear()
                val obj = runCatching { JSONObject(payloadText) }.getOrNull()
                eventsCount++
                if (obj != null) {
                    val frameRunId = obj.optString("run_id", "").ifBlank { null }
                    if (frameRunId != null) runId = frameRunId
                    when (eventName) {
                        "assistant.delta", "message.delta", "delta" -> {
                            val chunk = obj.optString("delta", "")
                                .ifEmpty { obj.optString("text", "") }
                                .ifEmpty { obj.optString("content", "") }
                            deltaBuilder.append(chunk)
                        }
                        "assistant.completed", "message.completed" -> {
                            val text = obj.optString("content", "")
                                .ifEmpty { obj.optJSONObject("message")?.optString("content", "") ?: "" }
                            if (text.isNotEmpty()) finalContent = text
                            completed = true
                        }
                        "run.completed", "done" -> {
                            val text = obj.optString("content", "")
                                .ifEmpty { obj.optJSONObject("message")?.optString("content", "") ?: "" }
                            if (text.isNotEmpty() && finalContent == null) finalContent = text
                            completed = true
                        }
                        "error", "run.failed", "run.cancelled" -> {
                            errorCode = obj.optString("code", eventName)
                        }
                    }
                }
                eventName = "message"
            }

            val normalized = rawStream.replace("\r\n", "\n").replace("\r", "\n")
            for (line in normalized.split("\n")) {
                if (line.isEmpty()) {
                    dispatchFrame()
                    continue
                }
                if (line.startsWith(":")) continue
                val colon = line.indexOf(':')
                val field = if (colon >= 0) line.substring(0, colon) else line
                var value = if (colon >= 0) line.substring(colon + 1) else ""
                if (value.startsWith(" ")) value = value.substring(1)
                when (field) {
                    "event" -> eventName = value
                    "data" -> dataLines.add(value)
                }
            }
            if (dataLines.isNotEmpty()) {
                dispatchFrame()
            }

            val reply = finalContent ?: deltaBuilder.toString()
            return MimiSendReplyResult(
                sessionId = sessionId,
                runId = runId,
                assistantReply = reply,
                eventsReceived = eventsCount,
                completed = completed,
                errorCode = errorCode,
            )
        }

        private fun extractMessageText(row: JSONObject): String {
            val uiText = row.optJSONObject("ui")?.optJSONObject("record")?.optString("text", "")
            if (!uiText.isNullOrBlank()) return uiText

            val rawContent = row.opt("content")
            if (rawContent is String) return rawContent
            if (rawContent is JSONArray) {
                val sb = StringBuilder()
                for (i in 0 until rawContent.length()) {
                    val block = rawContent.optJSONObject(i) ?: continue
                    if (block.optString("type") == "text") {
                        sb.append(block.optString("text", ""))
                    }
                }
                return sb.toString()
            }
            return row.optString("text", "")
        }

        private fun jsonStringList(arr: JSONArray?): List<String> {
            if (arr == null) return emptyList()
            val out = mutableListOf<String>()
            for (i in 0 until arr.length()) {
                val value = arr.optString(i, "")
                if (value.isNotEmpty()) out.add(value)
            }
            return out
        }
    }
}

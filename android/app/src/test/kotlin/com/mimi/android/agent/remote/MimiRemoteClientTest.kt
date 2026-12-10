package com.mimi.android.agent.remote

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

/**
 * JVM unit tests for [MimiRemoteUrlPolicy], [MimiRemoteClient], SSE stream parsing,
 * reconnect/retry behavior, credential redaction, and account/server state isolation.
 */
class MimiRemoteClientTest {

    private class FakeTransport(
        private val handler: (method: String, url: String, headers: Map<String, String>, body: String?) -> RemoteHttpTransport.HttpResponse,
    ) : RemoteHttpTransport {
        val recorded = mutableListOf<Triple<String, String, Map<String, String>>>()

        override fun execute(
            method: String,
            url: String,
            headers: Map<String, String>,
            body: String?,
            readTimeoutMs: Int,
        ): RemoteHttpTransport.HttpResponse {
            recorded.add(Triple(method, url, headers))
            return handler(method, url, headers, body)
        }
    }

    @Test
    fun baseUrlValidationEnforcesHttpsExceptScopedLoopbackHosts() {
        assertEquals("https://mimi.example", MimiRemoteUrlPolicy.sanitizeBaseUrl("https://Mimi.Example:443/"))
        assertEquals("https://mimi.example:8443", MimiRemoteUrlPolicy.sanitizeBaseUrl(" https://mimi.example:8443 "))
        assertEquals("http://10.0.2.2:18321", MimiRemoteUrlPolicy.sanitizeBaseUrl("http://10.0.2.2:18321/"))
        assertEquals("http://127.0.0.1:18321", MimiRemoteUrlPolicy.sanitizeBaseUrl("http://127.0.0.1:18321"))
        assertEquals("http://localhost:18321", MimiRemoteUrlPolicy.sanitizeBaseUrl("http://LOCALHOST:18321"))

        val rejected = listOf(
            "",
            "   ",
            "http://mimi.example",
            "http://192.168.1.50:18260",
            "http://10.0.2.3:18260",
            "https://user:pass@mimi.example:8443",
            "https://mimi.example:8443/extra/path",
            "https://mimi.example:8443?foo=bar",
            "https://mimi.example:8443#frag",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "ftp://mimi.example",
        )
        rejected.forEach { raw ->
            assertNull("Expected rejection for: $raw", MimiRemoteUrlPolicy.sanitizeBaseUrl(raw))
        }
    }

    @Test
    fun authorizedOriginCheckRejectsDowngradesSpoofingAndUnsafeSchemes() {
        val base = "https://mimi.example:8443"
        assertTrue(MimiRemoteUrlPolicy.isAuthorizedOrigin("https://mimi.example:8443/", base))
        assertTrue(MimiRemoteUrlPolicy.isAuthorizedOrigin("https://mimi.example:8443/api/context?x=1", base))
        assertTrue(MimiRemoteUrlPolicy.isAuthorizedOrigin("https://mimi.example:443/chat", "https://mimi.example"))
        assertTrue(MimiRemoteUrlPolicy.isAuthorizedOrigin("http://10.0.2.2:18999/web/shell/main.js", "http://10.0.2.2:18999"))

        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("http://mimi.example:8443/", base))
        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("https://mimi.example:9443/", base))
        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("https://evil.mimi.example:8443/", base))
        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("https://user@mimi.example:8443/", base))
        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("javascript:alert(1)", base))
        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("file:///sdcard/index.html", base))
        assertFalse(MimiRemoteUrlPolicy.isAuthorizedOrigin("intent://scan/#Intent;end", base))
    }

    @Test
    fun remoteSignInStoresTokenRedactsToStringAndParsesSessionsAndMessages() {
        val store = InMemoryCredentialStore(initialDeviceId = "android-unit-1")
        val transport = FakeTransport { method, url, headers, _ ->
            when {
                method == "POST" && url.endsWith("/api/remote/session") -> {
                    assertEquals("1", headers["X-Mimi-CSRF"])
                    assertEquals("https://mimi.example:8443", headers["Origin"])
                    RemoteHttpTransport.HttpResponse(
                        200,
                        emptyMap(),
                        """{"ok":true,"token":"mimi_rt_secret_token_value","token_id":"rsess_01","device_id":"android-unit-1","device_name":"Pixel Test","principal":"owner-alice","profile":"default","expires_at":1899999999.0}""",
                    )
                }
                method == "GET" && url.endsWith("/api/features/target_role/sessions") -> {
                    assertEquals("Bearer mimi_rt_secret_token_value", headers["Authorization"])
                    RemoteHttpTransport.HttpResponse(
                        200,
                        emptyMap(),
                        """{"data":[{"id":"sess-mac-1","title":"Mac Seeded Session","conversation_kind":"ordinary"}]}""",
                    )
                }
                method == "GET" && url.endsWith("/api/features/target_role/sessions/sess-mac-1/messages") -> {
                    RemoteHttpTransport.HttpResponse(
                        200,
                        emptyMap(),
                        """{"session_id":"sess-mac-1","data":[{"id":1,"role":"user","content":"Hello from Mac"},{"id":2,"role":"assistant","content":[{"type":"text","text":"Reply from Core"}]},{"id":3,"role":"assistant","display_kind":"hidden","content":"internal"}]}""",
                    )
                }
                else -> RemoteHttpTransport.HttpResponse(404, emptyMap(), """{"error":{"code":"NOT_FOUND"}}""")
            }
        }
        val client = MimiRemoteClient(transport = transport, store = store)

        val auth = client.connectAndAuthenticate("https://mimi.example:8443", "pw-123", "Pixel Test").getOrThrow()
        assertEquals(RemoteAuthMode.REMOTE_SESSION_TOKEN, auth.authMode)
        assertEquals("owner-alice", auth.principal)
        assertFalse("toString must never leak raw bearer token", auth.toString().contains("mimi_rt_secret_token_value"))
        assertFalse("masked preview must not leak full token", auth.maskedCredentialPreview().contains("secret_token_value"))

        val sessions = client.listSessions("https://mimi.example:8443", auth).getOrThrow()
        assertEquals(1, sessions.size)
        assertEquals("sess-mac-1", sessions[0].id)
        assertEquals("Mac Seeded Session", sessions[0].title)

        val messages = client.fetchMessages("https://mimi.example:8443", auth, "sess-mac-1").getOrThrow()
        assertEquals(2, messages.size)
        assertEquals("Hello from Mac", messages[0].content)
        assertEquals("Reply from Core", messages[1].content)
    }

    @Test
    fun loopbackLocalLoginFallbackWorksWhenRemoteModeIsDisabledAndBlocksWrongPassword() {
        val store = InMemoryCredentialStore()
        val transport = FakeTransport { method, url, headers, _ ->
            when {
                method == "POST" && url.endsWith("/api/remote/session") ->
                    RemoteHttpTransport.HttpResponse(404, emptyMap(), """{"error":{"code":"NOT_FOUND"}}""")
                method == "POST" && url.endsWith("/api/local-login") -> {
                    assertEquals("http://10.0.2.2:18400", headers["Origin"])
                    RemoteHttpTransport.HttpResponse(
                        200,
                        mapOf("Set-Cookie" to listOf("ui26_session=dev_cookie_token; Path=/; HttpOnly; SameSite=Strict")),
                        """{"ok":true}""",
                    )
                }
                method == "GET" && url.endsWith("/api/context") -> {
                    assertEquals("ui26_session=dev_cookie_token", headers["Cookie"])
                    RemoteHttpTransport.HttpResponse(
                        200,
                        emptyMap(),
                        """{"auth":{"authenticated":true,"principal":"mac-owner","profile":"default","allowed_sessions":["s1"]},"fixture":false,"remote_enabled":false,"features":["target_role"]}""",
                    )
                }
                else -> RemoteHttpTransport.HttpResponse(404, emptyMap(), "")
            }
        }
        val client = MimiRemoteClient(transport = transport, store = store)
        val auth = client.connectAndAuthenticate("http://10.0.2.2:18400", "dev_cookie_token").getOrThrow()
        assertEquals(RemoteAuthMode.LOCAL_LOGIN_COOKIE, auth.authMode)
        assertEquals("mac-owner", auth.principal)
        assertFalse(auth.toString().contains("dev_cookie_token"))

        // Wrong password (401) on remote session MUST NOT fall back to /api/local-login.
        var localLoginCalled = false
        val authFailClient = MimiRemoteClient(
            transport = FakeTransport { _, url, _, _ ->
                if (url.endsWith("/api/local-login")) localLoginCalled = true
                RemoteHttpTransport.HttpResponse(401, emptyMap(), """{"error":{"code":"LOGIN_FAILED","message":"Incorrect"}}""")
            },
            store = InMemoryCredentialStore(),
        )
        val failed = authFailClient.connectAndAuthenticate("http://10.0.2.2:18400", "bad-pw")
        assertTrue(failed.isFailure)
        assertFalse(localLoginCalled)
    }

    @Test
    fun sseStreamParserHandlesDeltasAndCompletion() {
        val stream = buildString {
            append("event: dispatch.accepted\n")
            append("""data: {"session_id":"s1","op_id":"op-1"}""" + "\n\n")
            append("event: run.started\n")
            append("""data: {"run_id":"run-42","session_id":"s1"}""" + "\n\n")
            append("event: assistant.delta\n")
            append("""data: {"run_id":"run-42","delta":"Hello "}""" + "\n\n")
            append("event: assistant.delta\n")
            append("""data: {"run_id":"run-42","delta":"Android"}""" + "\n\n")
            append("event: assistant.completed\n")
            append("""data: {"run_id":"run-42","content":"Hello Android from Core"}""" + "\n\n")
            append("event: run.completed\n")
            append("""data: {"run_id":"run-42","status":"completed"}""" + "\n\n")
        }
        val parsed = MimiRemoteClient.parseSseStream("s1", stream)
        assertEquals("s1", parsed.sessionId)
        assertEquals("run-42", parsed.runId)
        assertEquals("Hello Android from Core", parsed.assistantReply)
        assertTrue(parsed.completed)
        assertEquals(6, parsed.eventsReceived)
        assertNull(parsed.errorCode)
    }

    @Test
    fun reconnectRetriesTransientErrorsAndFailsClosedOnAuthRetired() {
        val store = InMemoryCredentialStore(initialDeviceId = "android-retry")
        val auth = RemoteSessionAuth(
            baseUrl = "http://10.0.2.2:18555",
            authMode = RemoteAuthMode.REMOTE_SESSION_TOKEN,
            token = "mimi_rt_valid_123",
            tokenId = "rsess_retry",
            principal = "owner",
            profile = "default",
            deviceId = "android-retry",
        )
        store.saveAuth(auth)

        var contextCalls = 0
        val retryClient = MimiRemoteClient(
            transport = FakeTransport { _, url, _, _ ->
                when {
                    url.endsWith("/api/context") -> {
                        contextCalls++
                        if (contextCalls == 1) throw IOException("Simulated transient disconnect")
                        RemoteHttpTransport.HttpResponse(
                            200,
                            emptyMap(),
                            """{"auth":{"authenticated":true,"principal":"owner","profile":"default","allowed_sessions":["s1"]},"fixture":false,"remote_enabled":true,"features":["target_role"]}""",
                        )
                    }
                    url.endsWith("/api/features/target_role/sessions") ->
                        RemoteHttpTransport.HttpResponse(200, emptyMap(), """{"data":[{"id":"s1","title":"Shared"}]}""")
                    url.endsWith("/api/features/target_role/sessions/s1/messages") ->
                        RemoteHttpTransport.HttpResponse(
                            200,
                            emptyMap(),
                            """{"session_id":"s1","data":[{"id":"m1","role":"user","content":"Seed"},{"id":"m2","role":"user","content":"From Android"}]}""",
                        )
                    url.endsWith("/api/remote/devices") ->
                        RemoteHttpTransport.HttpResponse(
                            200,
                            emptyMap(),
                            """{"devices":[{"token_id":"rsess_retry","device_id":"android-retry","device_name":"Emulator","profile":"default","revoked":false}]}""",
                        )
                    else -> RemoteHttpTransport.HttpResponse(404, emptyMap(), "")
                }
            },
            store = store,
            retryDelayMillis = { /* no-op for fast unit test */ },
        )

        val snapshot = retryClient.reconnectWithRetry("http://10.0.2.2:18555", auth, preferredSessionId = "s1").getOrThrow()
        assertEquals(2, snapshot.attemptsUsed)
        assertEquals("s1", snapshot.selectedSessionId)
        assertEquals(2, snapshot.messages.size)
        assertEquals(1, snapshot.devices.size)

        // Now verify HTTP 401 AUTH_RETIRED fails closed immediately (no retry) and wipes stored auth.
        var retiredCalls = 0
        val retiredClient = MimiRemoteClient(
            transport = FakeTransport { _, _, _, _ ->
                retiredCalls++
                RemoteHttpTransport.HttpResponse(
                    401,
                    emptyMap(),
                    """{"error":{"code":"AUTH_RETIRED","message":"Remote device session has been revoked"}}""",
                )
            },
            store = store,
            retryDelayMillis = {},
        )
        val retiredResult = retiredClient.reconnectWithRetry("http://10.0.2.2:18555", auth)
        assertTrue(retiredResult.isFailure)
        assertEquals(1, retiredCalls)
        assertEquals("AUTH_RETIRED", (retiredResult.exceptionOrNull() as MimiRemoteException).errorCode)
        assertNull("Revoked credentials must be wiped from store", store.loadAuth())
    }

    @Test
    fun stateIsolationClearsCredentialsOnServerSwitchAndOriginMismatchAndRevoke() {
        val store = InMemoryCredentialStore(initialDeviceId = "android-iso")
        val authA = RemoteSessionAuth(
            baseUrl = "https://server-a.example:8443",
            authMode = RemoteAuthMode.REMOTE_SESSION_TOKEN,
            token = "mimi_rt_server_a",
            tokenId = "rsess_a",
            principal = "alice",
            profile = "default",
            deviceId = "android-iso",
        )
        store.saveAuth(authA)
        assertNotNull(store.loadAuth())

        // Cross-origin credential replay must be refused before any network request is made.
        var networkTouched = false
        val client = MimiRemoteClient(
            transport = FakeTransport { method, url, _, _ ->
                if (method == "POST" && url.endsWith("/api/remote/devices/revoke")) {
                    return@FakeTransport RemoteHttpTransport.HttpResponse(200, emptyMap(), """{"revoked_token_ids":["rsess_a"]}""")
                }
                networkTouched = true
                RemoteHttpTransport.HttpResponse(200, emptyMap(), """{"data":[]}""")
            },
            store = store,
        )
        val crossOrigin = client.listSessions("https://server-b.example:8443", authA)
        assertTrue(crossOrigin.isFailure)
        assertFalse(networkTouched)
        assertEquals("ORIGIN_MISMATCH", (crossOrigin.exceptionOrNull() as MimiRemoteException).errorCode)

        // Revoking self clears local store cleanly.
        val revoked = client.revokeDevice("https://server-a.example:8443", authA, tokenId = "rsess_a").getOrThrow()
        assertEquals(listOf("rsess_a"), revoked)
        assertNull(store.loadAuth())

        // Switching saved base URL wipes prior credentials automatically.
        store.saveAuth(authA)
        assertNotNull(store.loadAuth())
        store.saveBaseUrl("https://server-b.example:8443")
        assertNull(store.loadAuth())
        assertEquals("https://server-b.example:8443", store.loadSavedBaseUrl())
    }
}

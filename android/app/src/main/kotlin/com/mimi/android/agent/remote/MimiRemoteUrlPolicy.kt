package com.mimi.android.agent.remote

import java.net.URI
import java.net.URLEncoder
import java.nio.charset.StandardCharsets

/**
 * Strict URL, origin, token, and path validation for the Mimi Android client.
 *
 * Security invariants:
 * - HTTPS is mandatory for all non-loopback hosts.
 * - Cleartext HTTP is permitted ONLY for loopback / emulator host-bridge addresses
 *   (`10.0.2.2`, `127.0.0.1`, `localhost`), matching `res/xml/network_security_config.xml`.
 * - Embedded credentials (`user:pass@`), query strings, fragments, non-root paths, and
 *   dangerous schemes (`javascript:`, `file:`, `data:`, `content:`, `intent:`) are rejected.
 */
object MimiRemoteUrlPolicy {

    val LOOPBACK_CLEARTEXT_HOSTS: Set<String> = setOf(
        "10.0.2.2",
        "127.0.0.1",
        "localhost",
    )

    fun isLoopbackCleartextHost(host: String?): Boolean {
        val norm = host?.trim()?.lowercase() ?: return false
        return norm in LOOPBACK_CLEARTEXT_HOSTS
    }

    /**
     * Validates and normalizes a Mimi Core / Remote base URL into `scheme://host[:port]`.
     * Returns `null` if the URL violates transport security or formatting rules.
     */
    fun sanitizeBaseUrl(raw: String?): String? {
        if (raw == null) return null
        val trimmed = raw.trim()
        if (trimmed.isEmpty() || trimmed.any { it.isWhitespace() || it.code < 0x20 || it.code == 0x7F }) {
            return null
        }
        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return null
        }
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "https" && scheme != "http") return null
        if (uri.rawUserInfo != null || uri.rawQuery != null || uri.rawFragment != null) return null
        val path = uri.rawPath.orEmpty()
        if (path.isNotEmpty() && path != "/") return null

        val host = uri.host?.lowercase()?.takeIf { it.isNotEmpty() } ?: return null
        if (scheme == "http" && !isLoopbackCleartextHost(host)) {
            return null
        }
        val port = uri.port
        if (port != -1 && port !in 1..65535) return null

        val defaultPort = defaultPortForScheme(scheme)
        val portSuffix = if (port != -1 && port != defaultPort) ":$port" else ""
        return "$scheme://$host$portSuffix"
    }

    /**
     * Verifies that [candidateUrl] shares the exact normalized origin (scheme, host, effective port)
     * with [expectedBaseUrl] and contains no embedded credentials.
     */
    fun isAuthorizedOrigin(candidateUrl: String?, expectedBaseUrl: String?): Boolean {
        val cleanBase = sanitizeBaseUrl(expectedBaseUrl) ?: return false
        if (candidateUrl.isNullOrBlank()) return false
        if (candidateUrl.any { it.isWhitespace() || it.code < 0x20 || it.code == 0x7F }) return false
        val candidate = try {
            URI(candidateUrl)
        } catch (_: Exception) {
            return false
        }
        val base = try {
            URI(cleanBase)
        } catch (_: Exception) {
            return false
        }
        val candScheme = candidate.scheme?.lowercase() ?: return false
        if (candScheme != "https" && candScheme != "http") return false
        if (candidate.rawUserInfo != null) return false
        val candHost = candidate.host?.lowercase()?.takeIf { it.isNotEmpty() } ?: return false
        val baseScheme = base.scheme?.lowercase() ?: return false
        val baseHost = base.host?.lowercase() ?: return false
        if (candScheme != baseScheme || candHost != baseHost) return false

        val candPort = if (candidate.port > 0) candidate.port else defaultPortForScheme(candScheme)
        val basePort = if (base.port > 0) base.port else defaultPortForScheme(baseScheme)
        return candPort == basePort && candPort > 0
    }

    fun isHttpsUrl(url: String?): Boolean {
        val clean = sanitizeBaseUrl(url) ?: return false
        return clean.startsWith("https://")
    }

    fun isValidHeaderSecret(secret: String?): Boolean {
        if (secret.isNullOrEmpty() || secret.toByteArray(StandardCharsets.UTF_8).size > 8192) {
            return false
        }
        return secret.all { ch -> ch.code in 33..126 }
    }

    fun encodePathSegment(segment: String): String {
        val clean = segment.trim()
        require(clean.isNotEmpty() && clean != "." && clean != ".." && !clean.contains('/') && !clean.contains('\\')) {
            "Invalid API path segment"
        }
        return URLEncoder.encode(clean, StandardCharsets.UTF_8.name()).replace("+", "%20")
    }

    fun defaultPortForScheme(scheme: String?): Int = when (scheme?.lowercase()) {
        "https" -> 443
        "http" -> 80
        else -> -1
    }
}

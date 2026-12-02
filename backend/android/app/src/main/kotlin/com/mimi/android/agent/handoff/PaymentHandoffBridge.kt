package com.mimi.android.agent.handoff

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.content.pm.Signature
import android.net.Uri
import android.os.Build
import java.net.URI
import java.security.MessageDigest
import java.util.Collections

/**
 * PAY03: Native Android Payment & Authentication Handoff Bridge.
 *
 * Security Invariants:
 * - Validates merchant origin before constructing or launching any external Intent / App Link.
 * - Verifies target app package name AND signing-certificate SHA-256 digest via PackageManager.
 * - Requires explicit host user approval (`userApproved == true`) before launch.
 * - CRITICAL: App Link / deep-link return Intent NEVER directly marks an order paid.
 *   It transitions strictly to `RETURNED_PENDING_MERCHANT_READBACK` and requires
 *   authoritative merchant order readback on the host.
 * - Automatically falls back to `FALLBACK_MANUAL_TAKEOVER` preserving `fallbackCashierUrl`
 *   and `rawMerchantQrPayload` when target app is missing, untrusted, or unreachable.
 */
enum class HandoffKind(val wireValue: String) {
    PAYMENT("payment"),
    AUTH("auth"),
}

enum class HandoffState(val wireValue: String) {
    CREATED("CREATED"),
    AWAITING_USER_APPROVAL("AWAITING_USER_APPROVAL"),
    DISPATCHED_TO_DEVICE("DISPATCHED_TO_DEVICE"),
    LOCAL_CASHIER_OR_QR("LOCAL_CASHIER_OR_QR"),
    DEVICE_LAUNCHED("DEVICE_LAUNCHED"),
    RETURNED_PENDING_MERCHANT_READBACK("RETURNED_PENDING_MERCHANT_READBACK"),
    CONFIRMED_PAID("CONFIRMED_PAID"),
    MERCHANT_FAILED("MERCHANT_FAILED"),
    RECONCILIATION_UNKNOWN("RECONCILIATION_UNKNOWN"),
    FALLBACK_MANUAL_TAKEOVER("FALLBACK_MANUAL_TAKEOVER"),
    CANCELLED("CANCELLED"),
}

data class TrustedTargetApp(
    val packageName: String,
    val allowedSha256CertDigests: Set<String>,
)

data class HandoffDispatchRequest(
    val handoffId: String,
    val orderId: String,
    val nonce: String,
    val authContextHash: String,
    val pairedDeviceId: String,
    val merchantOrigin: String,
    val targetUrl: String,
    val appLinkUrl: String? = null,
    val fallbackCashierUrl: String,
    val rawMerchantQrPayload: String? = null,
    val handoffKind: HandoffKind = HandoffKind.PAYMENT,
    val channelOrAuthType: String,
    val userApproved: Boolean,
    val expectedTargetApp: TrustedTargetApp? = null,
)

data class HandoffLaunchResult(
    val launched: Boolean,
    val state: HandoffState,
    val reasonCode: String,
    val fallbackCashierUrl: String,
    val rawMerchantQrPayload: String?,
    val verifiedPackage: String? = null,
)

data class HandoffReturnResult(
    val accepted: Boolean,
    val state: HandoffState,
    val handoffId: String,
    val orderId: String,
    val nonce: String,
    val authContextHash: String,
    val pairedDeviceId: String,
    val requiresMerchantReadback: Boolean = true,
    val canClaimPaid: Boolean = false,
    val callbackPaidClaimIgnored: Boolean = false,
    val reasonCode: String,
)

class PaymentHandoffBridge(
    private val context: Context,
    private val expectedReturnOrigin: String? = null,
    private val returnScheme: String = "mimi",
) {
    private val spentNonces: MutableSet<String> = Collections.synchronizedSet(mutableSetOf())

    fun normalizeOrigin(urlOrOrigin: String): String? {
        val trimmed = urlOrOrigin.trim()
        if (trimmed.isEmpty() || trimmed.any { it.isWhitespace() }) return null
        return try {
            val uri = URI(trimmed)
            val scheme = uri.scheme?.lowercase() ?: return null
            if (scheme != "https" && scheme != "http") return null
            if (uri.userInfo != null) return null
            val host = uri.host?.lowercase() ?: return null
            if (scheme == "http" && host !in setOf("127.0.0.1", "localhost", "::1")) return null
            val defaultPort = if (scheme == "https") 443 else 80
            val port = uri.port
            if (port <= 0 || port == defaultPort) {
                "$scheme://$host"
            } else {
                "$scheme://$host:$port"
            }
        } catch (_: Exception) {
            null
        }
    }

    fun isOriginMatching(urlString: String, expectedOrigin: String): Boolean {
        val normUrl = normalizeOrigin(urlString) ?: return false
        val normExpected = normalizeOrigin(expectedOrigin) ?: return false
        return normUrl == normExpected
    }

    fun verifyTargetPackageSigningCert(expectedApp: TrustedTargetApp): Boolean {
        val pkgName = expectedApp.packageName.trim()
        if (pkgName.isEmpty() || expectedApp.allowedSha256CertDigests.isEmpty()) return false
        val normalizedAllowed = expectedApp.allowedSha256CertDigests
            .map { it.replace(":", "").trim().lowercase() }
            .filter { it.length == 64 }
            .toSet()
        if (normalizedAllowed.isEmpty()) return false

        val pm = context.packageManager
        val signatures = readPackageSignatures(pm, pkgName)
        if (signatures.isEmpty()) return false
        return signatures.any { sig ->
            val digest = sha256Hex(sig.toByteArray())
            digest in normalizedAllowed
        }
    }

    @Suppress("DEPRECATION")
    private fun readPackageSignatures(pm: PackageManager, packageName: String): List<Signature> {
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                val info: PackageInfo = pm.getPackageInfo(
                    packageName,
                    PackageManager.GET_SIGNING_CERTIFICATES,
                )
                val signingInfo = info.signingInfo ?: return emptyList()
                val raw = if (signingInfo.hasMultipleSigners()) {
                    signingInfo.apkContentsSigners
                } else {
                    signingInfo.signingCertificateHistory
                }
                raw?.toList() ?: emptyList()
            } else {
                val info: PackageInfo = pm.getPackageInfo(packageName, PackageManager.GET_SIGNATURES)
                info.signatures?.toList() ?: emptyList()
            }
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun sha256Hex(bytes: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
        return digest.joinToString(separator = "") { "%02x".format(it) }
    }

    fun launchHandoff(request: HandoffDispatchRequest): HandoffLaunchResult {
        if (!request.userApproved) {
            return HandoffLaunchResult(
                launched = false,
                state = HandoffState.AWAITING_USER_APPROVAL,
                reasonCode = "MGRS_USER_APPROVAL_REQUIRED",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
            )
        }
        if (!isOriginMatching(request.targetUrl, request.merchantOrigin) ||
            !isOriginMatching(request.fallbackCashierUrl, request.merchantOrigin)
        ) {
            return HandoffLaunchResult(
                launched = false,
                state = HandoffState.CANCELLED,
                reasonCode = "UNTRUSTED_MERCHANT_ORIGIN",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
            )
        }

        val launchUrl = request.appLinkUrl?.takeIf { it.isNotBlank() } ?: request.targetUrl
        if (launchUrl.startsWith("http://", ignoreCase = true) ||
            launchUrl.startsWith("https://", ignoreCase = true)
        ) {
            if (!isOriginMatching(launchUrl, request.merchantOrigin)) {
                return HandoffLaunchResult(
                    launched = false,
                    state = HandoffState.CANCELLED,
                    reasonCode = "UNTRUSTED_APP_LINK_ORIGIN",
                    fallbackCashierUrl = request.fallbackCashierUrl,
                    rawMerchantQrPayload = request.rawMerchantQrPayload,
                )
            }
        }

        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(launchUrl)).apply {
            addCategory(Intent.CATEGORY_BROWSABLE)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }

        var verifiedPkg: String? = null
        val targetApp = request.expectedTargetApp
        if (targetApp != null) {
            if (!verifyTargetPackageSigningCert(targetApp)) {
                return HandoffLaunchResult(
                    launched = false,
                    state = HandoffState.FALLBACK_MANUAL_TAKEOVER,
                    reasonCode = "TARGET_APP_CERT_UNVERIFIED_OR_MISSING",
                    fallbackCashierUrl = request.fallbackCashierUrl,
                    rawMerchantQrPayload = request.rawMerchantQrPayload,
                )
            }
            intent.setPackage(targetApp.packageName)
            verifiedPkg = targetApp.packageName
        }

        val resolved = context.packageManager.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY)
        if (resolved == null) {
            return HandoffLaunchResult(
                launched = false,
                state = HandoffState.FALLBACK_MANUAL_TAKEOVER,
                reasonCode = "TARGET_APP_NOT_INSTALLED",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
            )
        }

        return try {
            context.startActivity(intent)
            HandoffLaunchResult(
                launched = true,
                state = HandoffState.DEVICE_LAUNCHED,
                reasonCode = "DEVICE_LAUNCHED",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
                verifiedPackage = verifiedPkg ?: resolved.activityInfo?.packageName,
            )
        } catch (_: ActivityNotFoundException) {
            HandoffLaunchResult(
                launched = false,
                state = HandoffState.FALLBACK_MANUAL_TAKEOVER,
                reasonCode = "ACTIVITY_NOT_FOUND",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
            )
        } catch (_: SecurityException) {
            HandoffLaunchResult(
                launched = false,
                state = HandoffState.FALLBACK_MANUAL_TAKEOVER,
                reasonCode = "LAUNCH_SECURITY_ERROR",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
            )
        }
    }

    /**
     * Parse App Link / deep-link return Intent.
     *
     * CRITICAL: NEVER marks the order paid on return; strictly transitions to
     * `RETURNED_PENDING_MERCHANT_READBACK` and sets `canClaimPaid = false`.
     */
    fun handleReturnIntent(
        intent: Intent,
        pendingRequest: HandoffDispatchRequest,
    ): HandoffReturnResult {
        val data = intent.data ?: return rejectedReturn(pendingRequest, "MISSING_RETURN_URI")
        val scheme = data.scheme?.lowercase() ?: ""
        if (scheme == "https" || scheme == "http") {
            val allowedOrigin = expectedReturnOrigin ?: pendingRequest.merchantOrigin
            if (!isOriginMatching(data.toString(), allowedOrigin)) {
                return rejectedReturn(pendingRequest, "UNTRUSTED_RETURN_ORIGIN")
            }
        } else if (scheme != returnScheme.lowercase()) {
            return rejectedReturn(pendingRequest, "UNTRUSTED_RETURN_SCHEME")
        }

        val handoffId = data.getQueryParameter("handoff_id").orEmpty()
        val orderId = data.getQueryParameter("order_id").orEmpty()
        val nonce = data.getQueryParameter("nonce").orEmpty()
        val authContextHash = data.getQueryParameter("auth_context_hash").orEmpty()
        val pairedDeviceId = data.getQueryParameter("paired_device_id").orEmpty()

        if (handoffId != pendingRequest.handoffId ||
            orderId != pendingRequest.orderId ||
            authContextHash != pendingRequest.authContextHash ||
            pairedDeviceId != pendingRequest.pairedDeviceId
        ) {
            return rejectedReturn(pendingRequest, "BINDING_MISMATCH")
        }
        if (nonce.isEmpty() || nonce != pendingRequest.nonce) {
            return rejectedReturn(pendingRequest, "INVALID_NONCE")
        }
        if (!spentNonces.add(nonce)) {
            return rejectedReturn(pendingRequest, "NONCE_REPLAY_DETECTED")
        }

        val hadPaidClaim = data.getQueryParameter("paid") != null ||
            data.getQueryParameter("status") != null ||
            data.getQueryParameter("claimed_status") != null

        return HandoffReturnResult(
            accepted = true,
            state = HandoffState.RETURNED_PENDING_MERCHANT_READBACK,
            handoffId = pendingRequest.handoffId,
            orderId = pendingRequest.orderId,
            nonce = nonce,
            authContextHash = pendingRequest.authContextHash,
            pairedDeviceId = pendingRequest.pairedDeviceId,
            requiresMerchantReadback = true,
            canClaimPaid = false,
            callbackPaidClaimIgnored = hadPaidClaim,
            reasonCode = "RETURNED_PENDING_MERCHANT_READBACK",
        )
    }

    private fun rejectedReturn(
        pendingRequest: HandoffDispatchRequest,
        reasonCode: String,
    ): HandoffReturnResult {
        return HandoffReturnResult(
            accepted = false,
            state = HandoffState.RECONCILIATION_UNKNOWN,
            handoffId = pendingRequest.handoffId,
            orderId = pendingRequest.orderId,
            nonce = "",
            authContextHash = pendingRequest.authContextHash,
            pairedDeviceId = pendingRequest.pairedDeviceId,
            requiresMerchantReadback = true,
            canClaimPaid = false,
            callbackPaidClaimIgnored = true,
            reasonCode = reasonCode,
        )
    }
}

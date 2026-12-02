package com.mimi.android.agent.handoff

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import java.net.URI
import java.net.URLDecoder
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

private const val WECHAT_PACKAGE = "com.tencent.mm"
private const val ALIPAY_PACKAGE = "com.eg.android.AlipayGphone"
private const val PAYPAL_PACKAGE = "com.paypal.android.p2pmobile"

private val nativePaymentSchemes = mapOf(
    "weixin" to WECHAT_PACKAGE,
    "alipays" to ALIPAY_PACKAGE,
    "alipay" to ALIPAY_PACKAGE,
    "paypal" to PAYPAL_PACKAGE,
)

private val officialSignerPins = mapOf(
    // Signing certificates from the Android APKs served by weixin.qq.com and mobile.alipay.com.
    WECHAT_PACKAGE to setOf("0fe4ff85c215918396dadc7cd8ce6963339af33d37751a56e54c7206b63a3c7c"),
    ALIPAY_PACKAGE to setOf("389b49f7832f53e9017923220aa85e14dfaa4886ecd7428818bf339543cf498a"),
    // Release signer listed in https://www.paypal.com/.well-known/assetlinks.json.
    PAYPAL_PACKAGE to setOf("c7c62ea0f6e2f6eba87f95406987505530ef2f516e7cde5991d7140331448072"),
)

private fun parseUri(url: String): URI? = try {
    URI(url).takeUnless { it.isOpaque }
} catch (_: java.net.URISyntaxException) {
    null
}

private fun webOrigin(uri: URI): String? {
    if (uri.rawUserInfo != null || uri.port !in -1..65535 || uri.port == 0) return null
    val host = uri.host?.lowercase() ?: return null
    val scheme = uri.scheme?.lowercase() ?: return null
    val defaultPort = when (scheme) {
        "https" -> 443
        "http" -> if (host in setOf("127.0.0.1", "localhost", "[::1]")) 80 else return null
        else -> return null
    }
    val port = if (uri.port == -1 || uri.port == defaultPort) "" else ":${uri.port}"
    return "$scheme://$host$port"
}

internal fun allowedHandoffScheme(url: String): String? {
    val uri = parseUri(url) ?: return null
    if (uri.rawAuthority.isNullOrBlank() || '@' in uri.rawAuthority) return null
    return when (val scheme = uri.scheme?.lowercase() ?: return null) {
        "https", "http" -> scheme.takeIf { webOrigin(uri) != null }
        in nativePaymentSchemes -> scheme
        else -> null
    }
}

internal fun officialTargetApp(scheme: String, expectedApp: TrustedTargetApp?): TrustedTargetApp? {
    val requiredPackage = nativePaymentSchemes[scheme]
    val packageName = expectedApp?.packageName ?: requiredPackage ?: return null
    if (requiredPackage != null && packageName != requiredPackage) return null
    val officialPins = officialSignerPins[packageName] ?: return null
    val allowedPins = expectedApp?.allowedSha256CertDigests?.let { requestedPins ->
        officialPins.intersect(requestedPins.map { it.replace(":", "").trim().lowercase() }.toSet())
    } ?: officialPins
    return TrustedTargetApp(packageName, allowedPins).takeIf { allowedPins.isNotEmpty() }
}

private fun sha256Hex(bytes: ByteArray): String =
    MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

internal fun signingCertificatesMatch(certificates: List<ByteArray>, pins: Set<String>): Boolean =
    certificates.isNotEmpty() && certificates.all { sha256Hex(it) in pins }

class PaymentHandoffBridge(
    private val context: Context,
    private val expectedReturnOrigin: String? = null,
    private val returnScheme: String = "mimi",
) {
    private val spentNonces: MutableSet<String> = Collections.synchronizedSet(mutableSetOf())

    fun normalizeOrigin(urlOrOrigin: String): String? = parseUri(urlOrOrigin.trim())?.let(::webOrigin)

    fun isOriginMatching(urlString: String, expectedOrigin: String): Boolean {
        val normUrl = normalizeOrigin(urlString) ?: return false
        return normUrl == normalizeOrigin(expectedOrigin)
    }

    @Suppress("DEPRECATION")
    fun verifyTargetPackageSigningCert(expectedApp: TrustedTargetApp): Boolean {
        val pinnedApp = officialTargetApp("https", expectedApp) ?: return false
        val certificates = try {
            val info = context.packageManager.getPackageInfo(
                pinnedApp.packageName,
                PackageManager.GET_SIGNING_CERTIFICATES,
            )
            info.signingInfo?.apkContentsSigners.orEmpty().map { it.toByteArray() }
        } catch (_: PackageManager.NameNotFoundException) {
            return false
        } catch (_: SecurityException) {
            return false
        }
        return signingCertificatesMatch(certificates, pinnedApp.allowedSha256CertDigests)
    }

    fun launchHandoff(request: HandoffDispatchRequest): HandoffLaunchResult {
        if (!request.userApproved) {
            return request.launchRefused(HandoffState.AWAITING_USER_APPROVAL, "MGRS_USER_APPROVAL_REQUIRED")
        }
        if (!isOriginMatching(request.targetUrl, request.merchantOrigin) ||
            !isOriginMatching(request.fallbackCashierUrl, request.merchantOrigin)
        ) {
            return request.launchRefused(HandoffState.CANCELLED, "UNTRUSTED_MERCHANT_ORIGIN")
        }

        val launchUrl = request.appLinkUrl?.takeIf { it.isNotBlank() } ?: request.targetUrl
        val scheme = allowedHandoffScheme(launchUrl)
            ?: return request.launchRefused(HandoffState.CANCELLED, "UNTRUSTED_APP_LINK_SCHEME")
        val webLink = scheme == "http" || scheme == "https"
        if (webLink && !isOriginMatching(launchUrl, request.merchantOrigin)) {
            return request.launchRefused(HandoffState.CANCELLED, "UNTRUSTED_APP_LINK_ORIGIN")
        }

        val targetApp = officialTargetApp(scheme, request.expectedTargetApp)
        val pm = context.packageManager
        val packageName = if (!webLink || request.expectedTargetApp != null) {
            if (targetApp == null || !verifyTargetPackageSigningCert(targetApp)) {
                return request.launchRefused(
                    HandoffState.FALLBACK_MANUAL_TAKEOVER,
                    "TARGET_APP_CERT_UNVERIFIED_OR_MISSING",
                )
            }
            targetApp.packageName
        } else {
            // Resolve a generic web intent first so the actual merchant URL cannot select another app.
            val browser = pm.resolveActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse("https://")).addCategory(Intent.CATEGORY_BROWSABLE),
                PackageManager.MATCH_DEFAULT_ONLY,
            )
            browser?.activityInfo?.packageName
                ?: return request.launchRefused(HandoffState.FALLBACK_MANUAL_TAKEOVER, "BROWSER_NOT_AVAILABLE")
        }

        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(launchUrl).normalizeScheme()).apply {
            addCategory(Intent.CATEGORY_BROWSABLE)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            setPackage(packageName)
        }
        val resolved = pm.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY)
        if (resolved?.activityInfo?.packageName != packageName) {
            return request.launchRefused(HandoffState.FALLBACK_MANUAL_TAKEOVER, "TARGET_ACTIVITY_NOT_AVAILABLE")
        }

        return try {
            context.startActivity(intent)
            HandoffLaunchResult(
                launched = true,
                state = HandoffState.DEVICE_LAUNCHED,
                reasonCode = "DEVICE_LAUNCHED",
                fallbackCashierUrl = request.fallbackCashierUrl,
                rawMerchantQrPayload = request.rawMerchantQrPayload,
                verifiedPackage = targetApp?.packageName,
            )
        } catch (_: ActivityNotFoundException) {
            request.launchRefused(HandoffState.FALLBACK_MANUAL_TAKEOVER, "ACTIVITY_NOT_FOUND")
        } catch (_: SecurityException) {
            request.launchRefused(HandoffState.FALLBACK_MANUAL_TAKEOVER, "LAUNCH_SECURITY_ERROR")
        }
    }

    /**
     * Accepts a return for an existing dispatch. Payment status still requires merchant readback.
     */
    fun handleReturnIntent(intent: Intent, pendingRequest: HandoffDispatchRequest): HandoffReturnResult =
        returnForDispatch(
            action = intent.action,
            url = intent.dataString,
            expectedOrigin = expectedReturnOrigin ?: pendingRequest.merchantOrigin,
            returnScheme = returnScheme,
            expectedBinding = pendingRequest.returnBinding(),
            consume = spentNonces::add,
        )

    internal fun handleReturnIntent(
        intent: Intent,
        expectedBinding: String,
        consume: (String) -> Boolean,
    ): HandoffReturnResult = returnForDispatch(
        intent.action, intent.dataString, expectedReturnOrigin, returnScheme, expectedBinding, consume,
    )
}

internal fun HandoffDispatchRequest.launchRefused(state: HandoffState, reason: String) =
    HandoffLaunchResult(false, state, reason, fallbackCashierUrl, rawMerchantQrPayload)

private val returnBindingFields = listOf("handoff_id", "order_id", "nonce", "auth_context_hash", "paired_device_id")

private fun bindingDigest(fields: List<String>): String = sha256Hex(
    fields.joinToString("") { "${it.length}:$it" }.toByteArray(Charsets.UTF_8),
)

internal fun HandoffDispatchRequest.returnBinding(): String =
    bindingDigest(listOf(handoffId, orderId, nonce, authContextHash, pairedDeviceId))

internal fun returnForDispatch(
    action: String?,
    url: String?,
    expectedOrigin: String?,
    returnScheme: String,
    expectedBinding: String,
    consume: (String) -> Boolean,
): HandoffReturnResult {
    fun rejected(reason: String) = HandoffReturnResult(
        accepted = false,
        state = HandoffState.RECONCILIATION_UNKNOWN,
        handoffId = "",
        orderId = "",
        nonce = "",
        authContextHash = "",
        pairedDeviceId = "",
        reasonCode = reason,
    )

    if (action != Intent.ACTION_VIEW) return rejected("UNTRUSTED_RETURN_ACTION")
    val uri = url?.let(::parseUri) ?: return rejected("MISSING_OR_INVALID_RETURN_URI")
    if (uri.rawFragment != null) return rejected("UNTRUSTED_RETURN_ENDPOINT")
    when (uri.scheme) {
        "https" -> {
            val origin = webOrigin(uri) ?: return rejected("UNTRUSTED_RETURN_ORIGIN")
            val trustedOrigin = expectedOrigin?.let(::parseUri)?.let(::webOrigin)
            if (uri.rawPath != "/payment-handoff/return" || origin != trustedOrigin) {
                return rejected("UNTRUSTED_RETURN_ORIGIN")
            }
        }
        returnScheme -> if (uri.rawAuthority != "payment-handoff" || uri.rawPath != "/return") {
            return rejected("UNTRUSTED_RETURN_ENDPOINT")
        }
        else -> return rejected("UNTRUSTED_RETURN_SCHEME")
    }
    val query = uri.rawQuery ?: return rejected("MISSING_RETURN_BINDING")
    val params = query.split('&').map {
        URLDecoder.decode(it.substringBefore('='), "UTF-8") to
            URLDecoder.decode(it.substringAfter('=', ""), "UTF-8")
    }.groupBy({ it.first }, { it.second })
    val fields = returnBindingFields.map {
        params[it]?.singleOrNull()?.takeIf(String::isNotEmpty) ?: return rejected("MISSING_OR_AMBIGUOUS_BINDING")
    }
    if (bindingDigest(fields) != expectedBinding) return rejected("BINDING_MISMATCH")
    val (handoffId, orderId, nonce, authContextHash, pairedDeviceId) = fields
    if (!consume(nonce)) return rejected("NONCE_REPLAY_OR_NOT_CONSUMED")

    return HandoffReturnResult(
        accepted = true,
        state = HandoffState.RETURNED_PENDING_MERCHANT_READBACK,
        handoffId = handoffId,
        orderId = orderId,
        nonce = nonce,
        authContextHash = authContextHash,
        pairedDeviceId = pairedDeviceId,
        requiresMerchantReadback = true,
        canClaimPaid = false,
        callbackPaidClaimIgnored = listOf("paid", "status", "claimed_status").any(params::containsKey),
        reasonCode = "RETURNED_PENDING_MERCHANT_READBACK",
    )
}

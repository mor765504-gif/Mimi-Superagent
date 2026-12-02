package com.mimi.android.agent.handoff

import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PaymentHandoffBridgeTest {
    private val request = HandoffDispatchRequest(
        handoffId = "handoff-1",
        orderId = "order-1",
        nonce = "unique-nonce",
        authContextHash = "context-hash",
        pairedDeviceId = "paired-device",
        merchantOrigin = "https://merchant.example",
        targetUrl = "https://merchant.example/checkout",
        fallbackCashierUrl = "https://merchant.example/cashier",
        channelOrAuthType = "wechat_pay",
        userApproved = true,
    )

    private val query = "handoff_id=handoff-1&order_id=order-1&nonce=unique-nonce" +
        "&auth_context_hash=context-hash&paired_device_id=paired-device"
    private val customReturn = "mimi://payment-handoff/return"
    private val appLinkReturn = "https://links.example/payment-handoff/return"

    @Test
    fun schemeInjectionIsRejected() {
        val rejected = listOf(
            "javascript:alert(1)",
            "JAVASCRIPT://merchant.example/checkout",
            "file:///sdcard/checkout",
            "intent://checkout/#Intent;scheme=https;end",
            "content://merchant.example/checkout",
            "data:text/plain,checkout",
            "weixin:checkout",
            "https:///checkout",
            "https://merchant.example@other.example/checkout",
            "http://merchant.example/checkout",
            " https://merchant.example/checkout",
            "%77eixin://checkout",
        )
        rejected.forEach { assertNull(it, allowedHandoffScheme(it)) }

        assertEquals("https", allowedHandoffScheme("https://merchant.example/checkout"))
        assertEquals("weixin", allowedHandoffScheme("weixin://wap/pay"))
        assertEquals("alipays", allowedHandoffScheme("alipays://platformapi/startapp"))
        assertEquals("alipay", allowedHandoffScheme("alipay://platformapi/startapp"))
        assertEquals("paypal", allowedHandoffScheme("paypal://checkout"))
    }

    @Test
    fun nativeSchemesRequireTheirOfficialPinnedPackage() {
        val wechat = requireNotNull(officialTargetApp("weixin", null))
        val alipay = requireNotNull(officialTargetApp("alipays", null))
        assertEquals("com.tencent.mm", wechat.packageName)
        assertEquals("com.eg.android.AlipayGphone", alipay.packageName)
        assertEquals(alipay, officialTargetApp("alipay", alipay))
        assertEquals("com.paypal.android.p2pmobile", officialTargetApp("paypal", null)?.packageName)
        assertNull(officialTargetApp("weixin", alipay))
        assertNull(officialTargetApp("weixin", wechat.copy(packageName = "com.example.fake")))
        assertNull(officialTargetApp("https", alipay.copy(packageName = "com.example.fake")))
        assertNull(officialTargetApp("weixin", wechat.copy(allowedSha256CertDigests = setOf("0".repeat(64)))))
        val colonSeparatedPin = wechat.allowedSha256CertDigests.single().uppercase().chunked(2).joinToString(":")
        assertEquals(wechat, officialTargetApp("weixin", wechat.copy(allowedSha256CertDigests = setOf(colonSeparatedPin))))
    }

    @Test
    fun allCurrentSignersMustMatchSha256Pins() {
        val valid = "abc".toByteArray()
        val unrelated = "other signer".toByteArray()
        val pins = setOf("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        assertTrue(signingCertificatesMatch(listOf(valid), pins))
        assertFalse(signingCertificatesMatch(listOf(unrelated), pins))
        assertFalse(signingCertificatesMatch(listOf(valid, unrelated), pins))
        assertFalse(signingCertificatesMatch(emptyList(), pins))
        assertFalse(signingCertificatesMatch(listOf(valid), emptySet()))

        val officialApp = requireNotNull(officialTargetApp("weixin", null))
        assertFalse(signingCertificatesMatch(listOf(valid), officialApp.allowedSha256CertDigests))
    }

    @Test
    fun validPaidClaimIsIgnoredAndReturnCanOnlyRequestReadback() {
        for (endpoint in listOf(customReturn, appLinkReturn)) {
            val spent = mutableSetOf<String>()
            val url = "$endpoint?$query&paid=true&status=success"
            val result = parseReturn(url, spent::add)
            assertTrue(result.accepted)
            assertEquals(HandoffState.RETURNED_PENDING_MERCHANT_READBACK, result.state)
            assertTrue(result.requiresMerchantReadback)
            assertFalse(result.canClaimPaid)
            assertTrue(result.callbackPaidClaimIgnored)
            assertEquals(request.handoffId, result.handoffId)
            assertEquals(request.nonce, result.nonce)
            assertFalse(parseReturn(url, spent::add).accepted)
        }
    }

    @Test
    fun invalidPaidCallbacksAreRejectedWithoutSpendingTheNonce() {
        val spent = mutableSetOf<String>()
        val rejected = listOf(
            "mimi://other/return?$query&paid=true",
            "mimi://payment-handoff/success?$query&paid=true",
            "mimi:return?$query&paid=true",
            "https://other.example/payment-handoff/return?$query&paid=true",
            "https://links.example/another-path?$query&paid=true",
            "$customReturn?paid=true",
            "$customReturn?$query&nonce=unique-nonce&paid=true",
            "$customReturn?${query.replace("paired-device", "other-device")}&paid=true",
        )
        rejected.forEach { url ->
            val result = parseReturn(url, spent::add)
            assertFalse(url, result.accepted)
            assertFalse(url, result.canClaimPaid)
        }
        assertTrue(spent.isEmpty())
        assertFalse(parseReturn("$customReturn?$query", { false }).accepted)
        assertTrue(parseReturn("$customReturn?$query", spent::add).accepted)
    }

    private fun parseReturn(url: String, consume: (String) -> Boolean): HandoffReturnResult =
        returnForDispatch(
            Intent.ACTION_VIEW, url, "https://links.example", "mimi", request.returnBinding(), consume,
        )
}

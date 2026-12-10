package com.mimi.android.agent.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MimiMinimalShellV2Test {
    @Test
    fun shellCapsTabsAndPinnedShortcutsAtThree() {
        assertEquals(3, MimiAndroidTabV2.entries.size)
        var state = MimiAndroidShellStateV2()
        state = state.pin(MimiAndroidPinnedShortcut("map", "行程"))
        assertEquals(3, state.pinnedShortcuts.size)
        // 4th shortcut ignored to preserve minimalist UI
        state = state.pin(MimiAndroidPinnedShortcut("bloat", "冗余入口"))
        assertEquals(3, state.pinnedShortcuts.size)
        assertFalse(MimiAndroidShellStateV2.showsBottomBar(MimiAndroidTabV2.CHAT))
        assertTrue(MimiAndroidShellStateV2.showsBottomBar(MimiAndroidTabV2.WORKSHOP))
        assertTrue(MimiAndroidShellStateV2.showsBottomBar(MimiAndroidTabV2.LIBRARY))
    }

    @Test
    fun sendPromptGateEnforcesVerifiedIdentityAndMessageId() {
        var dispatched = ""
        assertFalse(MimiAndroidSendPromptGate.dispatchIfVerified("hello", "pending", "42") { dispatched = it })
        assertFalse(MimiAndroidSendPromptGate.dispatchIfVerified("hello", "verified", "") { dispatched = it })
        assertTrue(MimiAndroidSendPromptGate.dispatchIfVerified("  确认行程  ", "verified", "42") { dispatched = it })
        assertEquals("确认行程", dispatched)
    }
}

package com.mimi.android.agent.ui

import com.mimi.android.agent.theme.MimiColorTheme
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Verifies the Android WebView host bridge script injects the exact mobile shell dataset
 * and `window.__mimiHost` + `MimiAndroidBridge.openNativeSettings()` contract.
 */
class MimiWorkspaceHostBridgeTest {

    @Test
    fun hostBridgeScriptSetsMobileShellDatasetAndSettingsCallback() {
        val darkMist = MimiWorkspaceHostBridgeScript.build(
            darkMode = true,
            colorTheme = MimiColorTheme.MIST_BLUE,
        )
        assertTrue(darkMist.contains("r.dataset.mimiShell = 'mobile'"))
        assertTrue(darkMist.contains("r.dataset.mimiWorkspace = 'unified'"))
        assertTrue(darkMist.contains("r.dataset.mimiPlatform = 'android-client'"))
        assertTrue(darkMist.contains("platform: 'android-webview'"))
        assertTrue(darkMist.contains("contract: 'mimi-ui/1'"))
        assertTrue(darkMist.contains("channel: 'android'"))
        assertTrue(darkMist.contains("openConnectionSettings: () => window.MimiAndroidBridge?.openNativeSettings()"))
        assertTrue(darkMist.contains("r.dataset.themeMode = \"dark\""))
        assertTrue(darkMist.contains("r.dataset.colorTheme = \"mist-blue\""))
        assertTrue(darkMist.contains("\\\"theme\\\":\\\"dark\\\""))
        assertTrue(darkMist.contains("\\\"colorTheme\\\":\\\"mist-blue\\\""))

        val lightViolet = MimiWorkspaceHostBridgeScript.build(
            darkMode = false,
            colorTheme = MimiColorTheme.QUIET_VIOLET,
        )
        assertTrue(lightViolet.contains("r.dataset.themeMode = \"light\""))
        assertTrue(lightViolet.contains("r.dataset.colorTheme = \"quiet-violet\""))
        assertTrue(lightViolet.contains("\\\"theme\\\":\\\"light\\\""))
        assertTrue(lightViolet.contains("\\\"colorTheme\\\":\\\"quiet-violet\\\""))
    }
}

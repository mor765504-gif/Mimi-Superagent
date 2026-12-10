package com.mimi.android.agent.theme

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Mimi VNext18 canonical mobile design tokens (`APPEARANCE.md`).
 * - Mist Blue: #5C7CF6 (legacy default)
 * - Quiet Violet: #72246C (same fill in light & dark, foreground #FFFFFF)
 * - Light canvas: #F2F3F7
 * - Dark OLED canvas: #000000
 * - Dark normal reading text: #FFFFFF
 * - Dark Quiet Violet user bubble: #451B4B
 * - Dark GenUI ordinary surface: #1C1C1C
 * - Dark composer base: #292929
 * Zero Mika branding and zero ASR UI elements.
 */
object MimiTokens {
    val MistBlue = Color(0xFF5C7CF6)
    val QuietViolet = Color(0xFF72246C)
    val LightCanvas = Color(0xFFF2F3F7)
    val LightSurface = Color(0xFFFFFFFF)
    val LightInk = Color(0xFF141824)
    val DarkOledCanvas = Color(0xFF000000)
    val DarkSurface = Color(0xFF11131A)
    val DarkInk = Color(0xFFFFFFFF)
    val DarkUserBubbleViolet = Color(0xFF451B4B)
    val DarkGenUiSurface = Color(0xFF1C1C1C)
    val DarkComposerBase = Color(0xFF292929)
    val DangerRed = Color(0xFFD93848)
}

enum class MimiColorTheme {
    MIST_BLUE,
    QUIET_VIOLET,
}

fun mimiColorScheme(theme: MimiColorTheme, darkMode: Boolean): ColorScheme {
    val accent = when (theme) {
        MimiColorTheme.MIST_BLUE -> MimiTokens.MistBlue
        MimiColorTheme.QUIET_VIOLET -> MimiTokens.QuietViolet
    }
    return if (darkMode) {
        darkColorScheme(
            primary = accent,
            onPrimary = Color.White,
            background = MimiTokens.DarkOledCanvas,
            onBackground = MimiTokens.DarkInk,
            surface = MimiTokens.DarkSurface,
            onSurface = MimiTokens.DarkInk,
            error = MimiTokens.DangerRed,
        )
    } else {
        lightColorScheme(
            primary = accent,
            onPrimary = Color.White,
            background = MimiTokens.LightCanvas,
            onBackground = MimiTokens.LightInk,
            surface = MimiTokens.LightSurface,
            onSurface = MimiTokens.LightInk,
            error = MimiTokens.DangerRed,
        )
    }
}

@Composable
fun MimiDeviceAgentTheme(
    theme: MimiColorTheme = MimiColorTheme.MIST_BLUE,
    darkMode: Boolean = true,
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = mimiColorScheme(theme = theme, darkMode = darkMode),
        content = content,
    )
}

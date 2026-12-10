package com.mimi.android.agent.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.mimi.android.agent.theme.MimiTokens

/**
 * Minimalist Android Shell v2 aligned strictly with `USER_CONFIRMED_20261130.json` + `APPEARANCE.md`:
 * - Bottom navigation hidden on active Chat (`chatTabBarVisible = false`).
 * - Single-line 44.dp capsule composer (`RoundedCornerShape(22.dp)`) with leading `+` menu and trailing send.
 * - Uses frozen `MimiTokens` (#72246C primary, #292929 dark composer base, #FFFFFF dark text).
 */
enum class MimiAndroidTabV2(val title: String) {
    CHAT("秘秘"),
    WORKSHOP("工坊"),
    LIBRARY("资料库"),
}

enum class MimiAndroidEffortOption(val wireValue: String, val label: String) {
    LOW("low", "轻快"),
    MEDIUM("medium", "均衡"),
    HIGH("high", "深入"),
    XHIGH("xhigh", "极致"),
}

data class MimiAndroidPinnedShortcut(
    val id: String,
    val title: String,
    val promptPrefix: String = "",
)

data class MimiAndroidShellStateV2(
    val activeTab: MimiAndroidTabV2 = MimiAndroidTabV2.CHAT,
    val selectedModelId: String = "gpt-6.2-sol",
    val selectedEffort: MimiAndroidEffortOption = MimiAndroidEffortOption.MEDIUM,
    val pinnedShortcuts: List<MimiAndroidPinnedShortcut> = listOf(
        MimiAndroidPinnedShortcut("search", "深搜"),
        MimiAndroidPinnedShortcut("brief", "纪要", "整理要点："),
    ),
) {
    companion object {
        const val MAX_PINNED_SHORTCUTS = 3

        fun showsBottomBar(tab: MimiAndroidTabV2): Boolean = tab != MimiAndroidTabV2.CHAT
    }

    val showsBottomBar: Boolean
        get() = showsBottomBar(activeTab)

    fun pin(shortcut: MimiAndroidPinnedShortcut): MimiAndroidShellStateV2 {
        if (pinnedShortcuts.any { it.id == shortcut.id }) return this
        if (pinnedShortcuts.size >= MAX_PINNED_SHORTCUTS) return this
        return copy(pinnedShortcuts = pinnedShortcuts + shortcut)
    }

    fun unpin(id: String): MimiAndroidShellStateV2 =
        copy(pinnedShortcuts = pinnedShortcuts.filterNot { it.id == id })
}

/**
 * Verified sendPrompt gate matching blocks.js:328 & iOS GenUICoreBridge:
 * never dispatches interactive GenUI prompt unless nativeIdentity == "verified" && messageId non-blank.
 */
object MimiAndroidSendPromptGate {
    fun canDispatch(nativeIdentity: String?, messageId: String?): Boolean =
        nativeIdentity == "verified" && !messageId.isNullOrBlank()

    fun dispatchIfVerified(
        prompt: String,
        nativeIdentity: String?,
        messageId: String?,
        onSend: (String) -> Unit,
    ): Boolean {
        if (!canDispatch(nativeIdentity, messageId) || prompt.isBlank()) return false
        onSend(prompt.trim())
        return true
    }
}

@Composable
fun MimiFloatingBottomNavV2(
    activeTab: MimiAndroidTabV2,
    onSelectTab: (MimiAndroidTabV2) -> Unit,
    modifier: Modifier = Modifier,
) {
    if (!MimiAndroidShellStateV2.showsBottomBar(activeTab)) return
    Surface(
        modifier = modifier,
        shape = CircleShape,
        tonalElevation = 6.dp,
        shadowElevation = 6.dp,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            MimiAndroidTabV2.entries.forEach { tab ->
                val selected = tab == activeTab
                TextButton(onClick = { onSelectTab(tab) }) {
                    Text(
                        text = tab.title,
                        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                        color = if (selected) MimiTokens.QuietViolet else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

@Composable
fun MimiCompactComposerV2(
    draft: String,
    onDraftChange: (String) -> Unit,
    state: MimiAndroidShellStateV2,
    onCycleEffort: () -> Unit,
    onSend: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val isDark = MaterialTheme.colorScheme.background.luminance() < 0.5f
    val containerColor = if (isDark) MimiTokens.DarkComposerBase else MimiTokens.LightSurface
    val textColor = if (isDark) MimiTokens.DarkInk else MimiTokens.LightInk
    var menuExpanded by remember { mutableStateOf(false) }

    Surface(
        shape = RoundedCornerShape(22.dp),
        color = containerColor,
        modifier = modifier.fillMaxWidth().defaultMinSize(minHeight = 44.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box {
                TextButton(onClick = { menuExpanded = true }) {
                    Text("+", color = textColor)
                }
                DropdownMenu(expanded = menuExpanded, onDismissRequest = { menuExpanded = false }) {
                    DropdownMenuItem(
                        text = { Text("模型 · ${state.selectedModelId}") },
                        onClick = { menuExpanded = false },
                    )
                    DropdownMenuItem(
                        text = { Text("推理 · ${state.selectedEffort.label}") },
                        onClick = {
                            menuExpanded = false
                            onCycleEffort()
                        },
                    )
                    state.pinnedShortcuts.forEach { sc ->
                        DropdownMenuItem(
                            text = { Text(sc.title) },
                            onClick = {
                                menuExpanded = false
                                if (sc.promptPrefix.isNotEmpty() && !draft.startsWith(sc.promptPrefix)) {
                                    onDraftChange(sc.promptPrefix + draft)
                                }
                            },
                        )
                    }
                }
            }
            TextField(
                value = draft,
                onValueChange = onDraftChange,
                placeholder = { Text("发消息，或把事情交给秘秘") },
                modifier = Modifier.weight(1f),
                maxLines = 4,
                colors = TextFieldDefaults.colors(
                    focusedTextColor = textColor,
                    unfocusedTextColor = textColor,
                    focusedContainerColor = Color.Transparent,
                    unfocusedContainerColor = Color.Transparent,
                    focusedIndicatorColor = Color.Transparent,
                    unfocusedIndicatorColor = Color.Transparent,
                ),
            )
            Button(
                onClick = {
                    val clean = draft.trim()
                    if (clean.isNotEmpty()) {
                        onDraftChange("")
                        onSend(clean)
                    }
                },
                enabled = draft.isNotBlank(),
                shape = CircleShape,
                colors = ButtonDefaults.buttonColors(
                    containerColor = MimiTokens.QuietViolet,
                    contentColor = Color.White,
                ),
            ) {
                Text("发送")
            }
        }
    }
}

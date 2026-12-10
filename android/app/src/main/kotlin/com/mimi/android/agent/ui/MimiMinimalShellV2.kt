package com.mimi.android.agent.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

/**
 * Minimalist Android Shell v2 aligned with iOS MimiMobileShellV2:
 * - Borrows clean bottom bar, max-3 pinned shortcuts, and inline model/effort composer ergonomics.
 * - Strictly preserves Mimi's concise 3-tab mental model (Chat / Workshop / Library); zero bloated menus.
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
    }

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
                        color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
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
    Column(modifier = modifier.fillMaxWidth()) {
        if (state.pinnedShortcuts.isNotEmpty()) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.padding(bottom = 6.dp),
            ) {
                state.pinnedShortcuts.forEach { sc ->
                    AssistChip(
                        onClick = {
                            if (sc.promptPrefix.isNotEmpty() && !draft.startsWith(sc.promptPrefix)) {
                                onDraftChange(sc.promptPrefix + draft)
                            }
                        },
                        label = { Text(sc.title) },
                    )
                }
            }
        }
        Surface(
            shape = RoundedCornerShape(22.dp),
            tonalElevation = 3.dp,
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(modifier = Modifier.padding(12.dp)) {
                OutlinedTextField(
                    value = draft,
                    onValueChange = onDraftChange,
                    placeholder = { Text("和秘秘聊聊，或交代一件事…") },
                    modifier = Modifier.fillMaxWidth(),
                    maxLines = 4,
                )
                Row(
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = state.selectedModelId,
                        style = MaterialTheme.typography.labelMedium,
                    )
                    TextButton(onClick = onCycleEffort) {
                        Text(state.selectedEffort.label)
                    }
                    Spacer(modifier = Modifier.weight(1f))
                    Button(
                        onClick = {
                            val clean = draft.trim()
                            if (clean.isNotEmpty()) {
                                onDraftChange("")
                                onSend(clean)
                            }
                        },
                        enabled = draft.isNotBlank(),
                    ) {
                        Text("发送")
                    }
                }
            }
        }
    }
}

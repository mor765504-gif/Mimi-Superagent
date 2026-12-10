import Foundation
#if canImport(SwiftUI)
import SwiftUI
#endif
#if canImport(MapKit)
import MapKit
#endif

/// Minimalist Mobile Shell v2 aligned strictly with frozen design-system contracts
/// (`USER_CONFIRMED_20261130.json` + `APPEARANCE.md`):
/// - Preserves Mimi's 3-tab model (Chat / Workshop / Library) and `chat_tabbar_visible: false` in Chat.
/// - Preserves single-line 44pt capsule composer (`+` menu houses model/effort/shortcuts).
/// - Uses frozen Quiet Violet (#72246C, #451B4B, #1C1C1C, #292929, #000000, #FFFFFF) & Mist Blue tokens.
public enum MimiMobileTabV2: String, CaseIterable, Identifiable, Sendable {
    case chat
    case workshop
    case library

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .chat: return "秘秘"
        case .workshop: return "工坊"
        case .library: return "资料库"
        }
    }

    public var sfSymbol: String {
        switch self {
        case .chat: return "bubble.left.and.bubble.right"
        case .workshop: return "hammer"
        case .library: return "books.vertical"
        }
    }
}

public enum MimiReasoningEffortOption: String, CaseIterable, Identifiable, Sendable {
    case low
    case medium
    case high
    case xhigh

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .low: return "轻快"
        case .medium: return "均衡"
        case .high: return "深入"
        case .xhigh: return "极致"
        }
    }
}

public struct MimiPinnedShortcut: Identifiable, Equatable, Sendable {
    public let id: String
    public let title: String
    public let sfSymbol: String
    public let promptPrefix: String

    public init(id: String, title: String, sfSymbol: String, promptPrefix: String) {
        self.id = id
        self.title = title
        self.sfSymbol = sfSymbol
        self.promptPrefix = promptPrefix
    }
}

/// Frozen mobile shell state (max 3 pinned shortcuts; bottom tabbar hidden during active Chat).
public struct MimiMinimalShellState: Equatable, Sendable {
    public static let maxPinnedShortcuts = 3

    public var activeTab: MimiMobileTabV2
    public var selectedModelId: String
    public var selectedEffort: MimiReasoningEffortOption
    public var pinnedShortcuts: [MimiPinnedShortcut]

    public static func showsBottomBar(for tab: MimiMobileTabV2) -> Bool {
        tab != .chat
    }

    public var showsBottomBar: Bool {
        Self.showsBottomBar(for: activeTab)
    }

    public init(
        activeTab: MimiMobileTabV2 = .chat,
        selectedModelId: String = "gpt-6.2-sol",
        selectedEffort: MimiReasoningEffortOption = .medium,
        pinnedShortcuts: [MimiPinnedShortcut] = [
            MimiPinnedShortcut(id: "search", title: "深搜", sfSymbol: "magnifyingglass", promptPrefix: ""),
            MimiPinnedShortcut(id: "brief", title: "纪要", sfSymbol: "doc.text", promptPrefix: "整理要点："),
        ]
    ) {
        self.activeTab = activeTab
        self.selectedModelId = selectedModelId
        self.selectedEffort = selectedEffort
        self.pinnedShortcuts = Array(pinnedShortcuts.prefix(Self.maxPinnedShortcuts))
    }

    public mutating func pin(_ shortcut: MimiPinnedShortcut) -> Bool {
        if pinnedShortcuts.contains(where: { $0.id == shortcut.id }) {
            return true
        }
        guard pinnedShortcuts.count < Self.maxPinnedShortcuts else {
            return false
        }
        pinnedShortcuts.append(shortcut)
        return true
    }

    public mutating func unpin(id: String) {
        pinnedShortcuts.removeAll { $0.id == id }
    }
}

#if canImport(SwiftUI)
private extension Color {
    static func mimiHex(_ rgb: UInt32) -> Color {
        Color(
            red: Double((rgb >> 16) & 0xFF) / 255.0,
            green: Double((rgb >> 8) & 0xFF) / 255.0,
            blue: Double(rgb & 0xFF) / 255.0
        )
    }
}

private enum MimiFrozenPaletteV2 {
    static let quietViolet = Color.mimiHex(0x72246C)
    static let mistBlue = Color.mimiHex(0x5C7CF6)
    static let darkNormalText = Color.mimiHex(0xFFFFFF)
    static let darkUserBubble = Color.mimiHex(0x451B4B)
    static let darkOledPage = Color.mimiHex(0x000000)
    static let darkGenUiSurface = Color.mimiHex(0x1C1C1C)
    static let darkComposerBase = Color.mimiHex(0x292929)
    static let lightGenUiSurface = Color.mimiHex(0xF4F5F7)
    static let lightComposerBase = Color.mimiHex(0xFFFFFF)
}

@available(iOS 17.0, macOS 14.0, *)
public struct MimiFloatingBottomBarV2: View {
    @Binding public var activeTab: MimiMobileTabV2

    public init(activeTab: Binding<MimiMobileTabV2>) {
        self._activeTab = activeTab
    }

    public var body: some View {
        if MimiMinimalShellState.showsBottomBar(for: activeTab) {
            HStack(spacing: 6) {
                ForEach(MimiMobileTabV2.allCases) { tab in
                    Button {
                        withAnimation(.spring(response: 0.26, dampingFraction: 0.86)) {
                            activeTab = tab
                        }
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: tab.sfSymbol)
                                .font(.system(size: 14, weight: .semibold))
                            if activeTab == tab {
                                Text(tab.title)
                                    .font(.system(size: 13, weight: .semibold))
                            }
                        }
                        .frame(minHeight: 36)
                        .padding(.horizontal, activeTab == tab ? 14 : 11)
                        .background(
                            Capsule()
                                .fill(activeTab == tab ? MimiFrozenPaletteV2.quietViolet : Color.clear)
                        )
                        .foregroundStyle(activeTab == tab ? Color.white : Color.primary)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(tab.title)
                }
            }
            .padding(5)
            .background(.ultraThinMaterial, in: Capsule())
            .overlay(
                Capsule().strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.75)
            )
            .shadow(color: .black.opacity(0.08), radius: 14, y: 6)
        }
    }
}

/// Frozen `mobile_composer` (`A_compact_single_line`, base 44pt, radius 22pt, dark base #292929, primary #72246C).
@available(iOS 17.0, macOS 14.0, *)
public struct MimiCompactComposerV2: View {
    @Environment(\.colorScheme) private var colorScheme
    @Binding public var draftText: String
    @Binding public var selectedModelId: String
    @Binding public var selectedEffort: MimiReasoningEffortOption
    public let availableModels: [String]
    public let pinnedShortcuts: [MimiPinnedShortcut]
    public let onSend: (String) -> Void

    public init(
        draftText: Binding<String>,
        selectedModelId: Binding<String>,
        selectedEffort: Binding<MimiReasoningEffortOption>,
        availableModels: [String],
        pinnedShortcuts: [MimiPinnedShortcut],
        onSend: @escaping (String) -> Void
    ) {
        self._draftText = draftText
        self._selectedModelId = selectedModelId
        self._selectedEffort = selectedEffort
        self.availableModels = availableModels
        self.pinnedShortcuts = pinnedShortcuts
        self.onSend = onSend
    }

    public var body: some View {
        HStack(spacing: 8) {
            Menu {
                Section("模型 · \(selectedModelId)") {
                    ForEach(availableModels, id: \.self) { model in
                        Button(model) { selectedModelId = model }
                    }
                }
                Section("推理 · \(selectedEffort.label)") {
                    ForEach(MimiReasoningEffortOption.allCases) { effort in
                        Button(effort.label) { selectedEffort = effort }
                    }
                }
                if !pinnedShortcuts.isEmpty {
                    Section("快捷方式") {
                        ForEach(pinnedShortcuts) { item in
                            Button {
                                if !item.promptPrefix.isEmpty && !draftText.hasPrefix(item.promptPrefix) {
                                    draftText = item.promptPrefix + draftText
                                }
                            } label: {
                                Label(item.title, systemImage: item.sfSymbol)
                            }
                        }
                    }
                }
            } label: {
                Image(systemName: "plus")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(colorScheme == .dark ? MimiFrozenPaletteV2.darkNormalText : Color.primary)
                    .frame(width: 34, height: 34)
            }
            .accessibilityLabel("更多工具与模型")

            TextField("发消息，或把事情交给秘秘", text: $draftText, axis: .vertical)
                .lineLimit(1...5)
                .textFieldStyle(.plain)
                .foregroundStyle(colorScheme == .dark ? MimiFrozenPaletteV2.darkNormalText : Color.primary)

            Button {
                let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !trimmed.isEmpty else { return }
                draftText = ""
                onSend(trimmed)
            } label: {
                Image(systemName: "arrow.up")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(Color.white)
                    .frame(width: 32, height: 32)
                    .background(MimiFrozenPaletteV2.quietViolet, in: Circle())
            }
            .buttonStyle(.plain)
            .disabled(draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            .accessibilityLabel("发送")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .frame(minHeight: 44)
        .background(
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .fill(colorScheme == .dark ? MimiFrozenPaletteV2.darkComposerBase : MimiFrozenPaletteV2.lightComposerBase)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .strokeBorder(Color.primary.opacity(colorScheme == .dark ? 0.14 : 0.08), lineWidth: 0.75)
        )
    }
}

/// Native MapKit <Map> + <Stop> renderer & verified ActionCard renderer (standard solid surface, 20pt radius / 16pt padding, zero content blur).
@available(iOS 17.0, macOS 14.0, *)
public struct GenUINativeMapCardView: View {
    @Environment(\.colorScheme) private var colorScheme
    public let spec: GenUIMapSpec

    public init(spec: GenUIMapSpec) {
        self.spec = spec
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(spec.title, systemImage: "map")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(colorScheme == .dark ? MimiFrozenPaletteV2.darkNormalText : Color.primary)

            #if canImport(MapKit)
            Map {
                ForEach(spec.markers) { marker in
                    Marker(
                        marker.title,
                        coordinate: CLLocationCoordinate2D(latitude: marker.lat, longitude: marker.lng)
                    )
                }
            }
            .frame(height: 180)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            #endif

            VStack(alignment: .leading, spacing: 8) {
                ForEach(spec.markers) { marker in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: marker.kind == "transit" ? "tram.fill" : "mappin.circle.fill")
                            .foregroundStyle(MimiFrozenPaletteV2.mistBlue)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(marker.title)
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(colorScheme == .dark ? MimiFrozenPaletteV2.darkNormalText : Color.primary)
                            if let subtitle = [marker.time, marker.eta].compactMap({ $0 }).joined(separator: " · ") as String?, !subtitle.isEmpty {
                                Text(subtitle).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        Spacer()
                        if let status = marker.status {
                            Text(status)
                                .font(.caption2.weight(.semibold))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Color.green.opacity(0.14), in: Capsule())
                        }
                    }
                    .padding(10)
                    .background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                }
            }
        }
        .padding(16)
        .background(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .fill(colorScheme == .dark ? MimiFrozenPaletteV2.darkGenUiSurface : MimiFrozenPaletteV2.lightGenUiSurface)
        )
    }
}

@available(iOS 17.0, macOS 14.0, *)
public struct GenUINativeActionCardView: View {
    @Environment(\.colorScheme) private var colorScheme
    public let card: GenUIActionCardSpec
    public let nativeIdentity: GenUINativeIdentityState
    public let messageId: String?
    public let onSendPrompt: (String) -> Void

    public init(
        card: GenUIActionCardSpec,
        nativeIdentity: GenUINativeIdentityState,
        messageId: String?,
        onSendPrompt: @escaping (String) -> Void
    ) {
        self.card = card
        self.nativeIdentity = nativeIdentity
        self.messageId = messageId
        self.onSendPrompt = onSendPrompt
    }

    private var actionEnabled: Bool {
        nativeIdentity == .verified && !(messageId ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Image(systemName: card.icon)
                    .foregroundStyle(MimiFrozenPaletteV2.quietViolet)
                VStack(alignment: .leading, spacing: 2) {
                    Text(card.title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(colorScheme == .dark ? MimiFrozenPaletteV2.darkNormalText : Color.primary)
                    if let sub = card.subtitle {
                        Text(sub).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            Button(card.cta) {
                try? GenUICoreBridge.dispatchVerifiedSendPrompt(
                    prompt: card.prompt,
                    nativeIdentity: nativeIdentity,
                    messageId: messageId,
                    handler: onSendPrompt
                )
            }
            .buttonStyle(.plain)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Color.white)
            .frame(minHeight: 44)
            .padding(.horizontal, 16)
            .background(MimiFrozenPaletteV2.quietViolet, in: Capsule())
            .disabled(!actionEnabled)
            .opacity(actionEnabled ? 1 : 0.45)
        }
        .padding(16)
        .background(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .fill(colorScheme == .dark ? MimiFrozenPaletteV2.darkGenUiSurface : MimiFrozenPaletteV2.lightGenUiSurface)
        )
    }
}
#endif

import Foundation
#if canImport(SwiftUI)
import SwiftUI
#endif
#if canImport(MapKit)
import MapKit
#endif

/// Minimalist Mobile Shell v2 configuration (borrows 2026-11 New ChatGPT Design ergonomics
/// — Liquid Glass floating bar, pinned shortcuts, redesigned pill composer & model/effort picker —
/// while strictly preserving Mimi's clean 3-tab simplicity without bloated menus).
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

/// Strictly bounded minimalist mobile shell state (max 3 pinned shortcuts; zero extra bloat pages).
public struct MimiMinimalShellState: Equatable, Sendable {
    public static let maxPinnedShortcuts = 3

    public var activeTab: MimiMobileTabV2
    public var selectedModelId: String
    public var selectedEffort: MimiReasoningEffortOption
    public var pinnedShortcuts: [MimiPinnedShortcut]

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
@available(iOS 17.0, macOS 14.0, *)
public struct MimiFloatingBottomBarV2: View {
    @Binding public var activeTab: MimiMobileTabV2

    public init(activeTab: Binding<MimiMobileTabV2>) {
        self._activeTab = activeTab
    }

    public var body: some View {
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
                    .padding(.horizontal, activeTab == tab ? 14 : 11)
                    .padding(.vertical, 9)
                    .background(
                        Capsule()
                            .fill(activeTab == tab ? Color.primary.opacity(0.11) : Color.clear)
                    )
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

@available(iOS 17.0, macOS 14.0, *)
public struct MimiCompactComposerV2: View {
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
        VStack(spacing: 8) {
            if !pinnedShortcuts.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(pinnedShortcuts) { item in
                            Button {
                                if !item.promptPrefix.isEmpty && !draftText.hasPrefix(item.promptPrefix) {
                                    draftText = item.promptPrefix + draftText
                                }
                            } label: {
                                Label(item.title, systemImage: item.sfSymbol)
                                    .font(.caption.weight(.medium))
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .background(.ultraThinMaterial, in: Capsule())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 4)
                }
            }

            VStack(spacing: 8) {
                TextField("和秘秘聊聊，或交代一件事…", text: $draftText, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.plain)
                    .padding(.horizontal, 4)

                HStack(spacing: 10) {
                    Menu {
                        ForEach(availableModels, id: \.self) { model in
                            Button(model) { selectedModelId = model }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "sparkles")
                            Text(selectedModelId)
                                .lineLimit(1)
                        }
                        .font(.caption.weight(.medium))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Color.primary.opacity(0.06), in: Capsule())
                    }

                    Menu {
                        ForEach(MimiReasoningEffortOption.allCases) { effort in
                            Button(effort.label) { selectedEffort = effort }
                        }
                    } label: {
                        Text(selectedEffort.label)
                            .font(.caption.weight(.medium))
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
                            .background(Color.primary.opacity(0.06), in: Capsule())
                    }

                    Spacer()

                    Button {
                        let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !trimmed.isEmpty else { return }
                        draftText = ""
                        onSend(trimmed)
                    } label: {
                        Image(systemName: "arrow.up")
                            .font(.system(size: 14, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 30, height: 30)
                            .background(Color.accentColor, in: Circle())
                    }
                    .buttonStyle(.plain)
                    .disabled(draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(12)
            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .strokeBorder(Color.primary.opacity(0.09), lineWidth: 0.75)
            )
        }
    }
}

/// Native MapKit <Map> + <Stop> renderer & verified ActionCard renderer for in-chat GenUI.
@available(iOS 17.0, macOS 14.0, *)
public struct GenUINativeMapCardView: View {
    public let spec: GenUIMapSpec

    public init(spec: GenUIMapSpec) {
        self.spec = spec
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(spec.title, systemImage: "map")
                .font(.subheadline.weight(.semibold))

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

            VStack(alignment: .leading, spacing: 6) {
                ForEach(spec.markers) { marker in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: marker.kind == "transit" ? "tram.fill" : "mappin.circle.fill")
                            .foregroundStyle(Color.accentColor)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(marker.title).font(.subheadline.weight(.medium))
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
                    .padding(8)
                    .background(Color.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
            }
        }
        .padding(12)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
    }
}

@available(iOS 17.0, macOS 14.0, *)
public struct GenUINativeActionCardView: View {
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
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Image(systemName: card.icon)
                    .foregroundStyle(Color.accentColor)
                VStack(alignment: .leading, spacing: 2) {
                    Text(card.title).font(.subheadline.weight(.semibold))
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
            .buttonStyle(.borderedProminent)
            .disabled(!actionEnabled)
        }
        .padding(12)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}
#endif

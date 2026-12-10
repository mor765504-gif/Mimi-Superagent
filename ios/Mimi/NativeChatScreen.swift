import SwiftUI
#if canImport(UIKit)
import UIKit
import SFSafeSymbols
import PhotosUI
import UniformTypeIdentifiers
#elseif canImport(AppKit)
import AppKit
#endif

// Name the property-wrapper type explicitly to avoid the SDK State macro overload.
private typealias NativeChatViewState<Value> = SwiftUI.State<Value>

private struct NativeChatBottomPreference: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = nextValue() }
}

/// Unified Mimi workspace destinations shared across iOS/iPadOS navigation and `MimiWebView`.
enum MimiWorkspaceDestination: String, Identifiable, Equatable, CaseIterable, Sendable {
    case workshop
    case library
    case capabilities
    case agentCreator
    case chat

    var id: String { rawValue }

    var title: String {
        switch self {
        case .workshop: return "工坊"
        case .library: return "资料库"
        case .capabilities: return "能力"
        case .agentCreator: return "智能体"
        case .chat: return "秘秘"
        }
    }

    static func from(deepLink url: URL) -> MimiWorkspaceDestination {
        let host = url.host?.lowercased() ?? ""
        let path = url.path.lowercased()
        if host == "settings", (path == "/capabilities" || path == "/plugins" || path.hasPrefix("/connections/")) {
            return .capabilities
        }
        if host == "workshop" || path.hasPrefix("/workshop") {
            return .workshop
        }
        if host == "library" || path.hasPrefix("/library") {
            return .library
        }
        return .chat
    }
}

/// Pure layout metrics shared between iPhone ChatGPT-Mobile hierarchy and iPad Dual-Column Split View.
enum NativeChatLayoutMetrics {
    static let iPadSidebarWidth: CGFloat = 280
    static let readingColumnMaxWidth: CGFloat = 680
    static let wideBreakpoint: CGFloat = 680
    static let headerHeight: CGFloat = 50
    static let drawerWidthRatio: CGFloat = 0.82
    static let drawerMaxWidth: CGFloat = 320

    static func isWide(width: CGFloat, horizontalIsCompact: Bool = false, verticalIsCompact: Bool = false) -> Bool {
        width >= wideBreakpoint && !horizontalIsCompact && !verticalIsCompact
    }

    static func drawerWidth(for containerWidth: CGFloat) -> CGFloat {
        min(containerWidth * drawerWidthRatio, drawerMaxWidth)
    }
}

/// Native iOS/iPadOS chat & workspace shell:
/// - iPad (`isWide`): Persistent recessed `280pt` left sidebar beside floating conversation/workspace board,
///   reading column & continuous capsule composer centered at `maxWidth: 680`, collapsible without dimming the screen.
/// - iPhone (`!isWide`): Clean full-bleed edge-to-edge canvas, `50pt` single-row header (`≡` / `秘秘 ▾` / `✎` + `⋯`),
///   and `82%` slide-over left drawer with top inline search, 4 unified workspace entries, compact `智能体`,
///   `最近对话`, and pinned bottom account/settings bar.
struct NativeChatScreen<WorkspaceContent: View>: View {
    @ObservedObject var store: NativeChatStore
    @Binding var activeWorkspace: MimiWorkspaceDestination?
    let connectionHost: String?
    let accountName: String?
    let onConnect: () -> Void
    let onDevice: () -> Void
    let workspaceContent: (
        _ destination: MimiWorkspaceDestination,
        _ isInline: Bool,
        _ isSidebarVisible: Bool,
        _ onToggleSidebar: @escaping () -> Void,
        _ onClose: @escaping () -> Void
    ) -> WorkspaceContent

    init(
        store: NativeChatStore,
        activeWorkspace: Binding<MimiWorkspaceDestination?>,
        connectionHost: String? = nil,
        accountName: String? = nil,
        onConnect: @escaping () -> Void,
        onDevice: @escaping () -> Void,
        @ViewBuilder workspaceContent: @escaping (
            _ destination: MimiWorkspaceDestination,
            _ isInline: Bool,
            _ isSidebarVisible: Bool,
            _ onToggleSidebar: @escaping () -> Void,
            _ onClose: @escaping () -> Void
        ) -> WorkspaceContent
    ) {
        self.store = store
        self._activeWorkspace = activeWorkspace
        self.connectionHost = connectionHost
        self.accountName = accountName
        self.onConnect = onConnect
        self.onDevice = onDevice
        self.workspaceContent = workspaceContent
    }

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.dynamicTypeSize) private var typeSize
    #if os(iOS)
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.verticalSizeClass) private var verticalSizeClass
    #endif
    @FocusState private var composerFocused: Bool
    @FocusState private var searchFocused: Bool
    @AccessibilityFocusState private var accessibilityFocus: FocusTarget?
    @AppStorage("mimi.nativeChat.palette") private var palette = "purple"
    @AppStorage("mimi.nativeChat.displayMode") private var displayMode = "system"
    @NativeChatViewState private var moreVisible = false
    @NativeChatViewState private var settingsAction: SettingsAction?
    @NativeChatViewState private var addVisible = false
    @NativeChatViewState private var addAction: AddAction?
    @NativeChatViewState private var splitSidebarVisible = true
    @NativeChatViewState private var drawerOpen = false
    @NativeChatViewState private var drawerDragOffset: CGFloat = 0
    @NativeChatViewState private var query = ""
    @NativeChatViewState private var pendingSessionChange = false
    @NativeChatViewState private var followingTail = true
    @NativeChatViewState private var presentedImage: NativeChatPresentedImage?
    @NativeChatViewState private var genUIDetail: NativeGenUIDetail?
    #if os(iOS)
    @NativeChatViewState private var filesVisible = false
    @NativeChatViewState private var photosVisible = false
    @NativeChatViewState private var pickedPhoto: PhotosPickerItem?
    @NativeChatViewState private var pickerScope: UUID?
    @NativeChatViewState private var attachmentPreview: QuickLookPreviewItem?
    #endif
    @ScaledMetric(relativeTo: .body) private var iconSize = 22

    private enum FocusTarget: Hashable { case menu, sidebar, composer }
    private enum ScrollTarget: Hashable { case bottom }
    private enum SettingsAction { case connection, workspace(MimiWorkspaceDestination), device }
    private enum AddAction { case workspace(MimiWorkspaceDestination), device, files, photos }

    private struct CoreWorkspaceEntry: Identifiable {
        let id: String
        let title: String
        let icon: String
        let activeIcon: String
        let destination: MimiWorkspaceDestination?
        let keywords: [String]
    }

    private struct SidebarAgentEntry: Identifiable {
        let id: String
        let name: String
        let subtitle: String
        let status: MultiAgentTaskStatus
    }

    private var preferredScheme: ColorScheme? {
        switch displayMode {
        case "light": return .light
        case "dark": return .dark
        default: return nil
        }
    }
    private var dark: Bool { (preferredScheme ?? colorScheme) == .dark }

    // MARK: - Desktop R2 + #485 Quiet Violet / Mist Blue Surface Tokens (APPEARANCE.md)
    private var page: Color { dark ? .black : Color(red: 237/255, green: 241/255, blue: 243/255) }
    private var boardSurface: Color {
        dark ? Color(red: 13/255, green: 16/255, blue: 22/255) : Color(red: 252/255, green: 253/255, blue: 254/255)
    }
    private var cardSurface: Color {
        dark ? Color(red: 23/255, green: 26/255, blue: 33/255) : Color(red: 240/255, green: 243/255, blue: 245/255)
    }
    private var surface: Color {
        dark ? Color(red: 28/255, green: 30/255, blue: 36/255) : Color(red: 240/255, green: 243/255, blue: 245/255)
    }
    private var inputSurface: Color {
        dark ? Color(red: 41/255, green: 41/255, blue: 41/255) : Color(red: 232/255, green: 237/255, blue: 241/255)
    }
    private var hairline: Color {
        dark ? Color.white.opacity(0.09) : Color.black.opacity(0.08)
    }
    private var ink: Color { dark ? .white : Color(red: 32/255, green: 36/255, blue: 44/255) }
    private var muted: Color {
        dark ? Color(red: 176/255, green: 184/255, blue: 196/255) : Color(red: 96/255, green: 107/255, blue: 120/255)
    }
    private var accentSolid: Color {
        palette == "blue"
            ? Color(red: 92/255, green: 124/255, blue: 246/255)
            : Color(red: 114/255, green: 36/255, blue: 108/255)
    }
    private var accent: Color {
        if dark {
            return palette == "blue"
                ? Color(red: 143/255, green: 168/255, blue: 255/255)
                : Color(red: 232/255, green: 194/255, blue: 230/255)
        }
        return accentSolid
    }
    private var bubble: Color {
        if palette == "blue" {
            return dark
                ? Color(red: 27/255, green: 39/255, blue: 75/255)
                : Color(red: 229/255, green: 234/255, blue: 252/255)
        }
        return dark
            ? Color(red: 69/255, green: 27/255, blue: 75/255)
            : Color(red: 238/255, green: 229/255, blue: 239/255)
    }
    private var statusConnectedColor: Color { Color(red: 34/255, green: 197/255, blue: 94/255) }
    private var statusIdleColor: Color { Color(red: 245/255, green: 158/255, blue: 11/255) }

    private var motion: Animation? { reduceMotion ? nil : .easeInOut(duration: 0.24) }
    private var canSend: Bool {
        store.canSubmit && !pendingSessionChange
    }
    private var trimmedQuery: String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    private var filteredSessions: [MimiChatSession] {
        let term = trimmedQuery
        return term.isEmpty ? store.sessions : store.sessions.filter { $0.title.localizedCaseInsensitiveContains(term) }
    }
    private var coreWorkspaceEntries: [CoreWorkspaceEntry] {
        let all: [CoreWorkspaceEntry] = [
            .init(id: "mimi", title: "秘秘", icon: "chat", activeIcon: "chat-active", destination: nil, keywords: ["秘秘", "mimi", "对话", "聊天", "chat"]),
            .init(id: "workshop", title: "工坊", icon: "work", activeIcon: "work-active", destination: .workshop, keywords: ["工坊", "workshop", "任务", "协同", "派工"]),
            .init(id: "library", title: "资料库", icon: "file", activeIcon: "file", destination: .library, keywords: ["资料库", "资料", "library", "文献", "pdf", "文件"]),
            .init(id: "capabilities", title: "能力", icon: "grid", activeIcon: "grid", destination: .capabilities, keywords: ["能力", "capabilities", "mcp", "skills", "插件", "工具"])
        ]
        let term = trimmedQuery
        guard !term.isEmpty else { return all }
        return all.filter { entry in
            entry.title.localizedCaseInsensitiveContains(term)
                || entry.keywords.contains(where: { $0.localizedCaseInsensitiveContains(term) })
        }
    }
    private var sidebarAgents: [SidebarAgentEntry] {
        var seen: Set<String> = []
        var items: [SidebarAgentEntry] = []
        for runID in store.turnActivityOrder.reversed() {
            guard let card = store.turnActivities[runID] else { continue }
            for task in card.tasks {
                let dedupeKey = (task.agent_id ?? task.seat_id ?? task.displayAgentName).lowercased()
                guard seen.insert(dedupeKey).inserted else { continue }
                let modelText = task.model?.trimmingCharacters(in: .whitespacesAndNewlines)
                let subtitle = [task.status.chineseLabel, (modelText?.isEmpty == false ? modelText : nil)]
                    .compactMap { $0 }
                    .joined(separator: " · ")
                items.append(SidebarAgentEntry(
                    id: task.task_id,
                    name: task.displayAgentName,
                    subtitle: subtitle,
                    status: task.status
                ))
                if items.count >= 4 { break }
            }
            if items.count >= 4 { break }
        }
        let term = trimmedQuery
        guard !term.isEmpty else { return items }
        return items.filter {
            $0.name.localizedCaseInsensitiveContains(term) || $0.subtitle.localizedCaseInsensitiveContains(term)
        }
    }
    private var accountDisplayTitle: String {
        if let name = accountName?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty {
            return name
        }
        if store.isConnected {
            return connectionHost ?? "已连接工作区"
        }
        return "未连接工作区"
    }
    private var accountDisplaySubtitle: String {
        if store.isConnected {
            if let host = connectionHost, !host.isEmpty, host != accountDisplayTitle {
                return host
            }
            return "会话已连接"
        }
        return "点击连接远程工作区"
    }

    private func isWideLayout(for width: CGFloat) -> Bool {
        #if os(iOS)
        return NativeChatLayoutMetrics.isWide(
            width: width,
            horizontalIsCompact: horizontalSizeClass == .compact,
            verticalIsCompact: verticalSizeClass == .compact
        )
        #else
        return NativeChatLayoutMetrics.isWide(width: width)
        #endif
    }

    var body: some View {
        GeometryReader { geometry in
            let isWide = isWideLayout(for: geometry.size.width)
            let drawerWidth = NativeChatLayoutMetrics.drawerWidth(for: geometry.size.width)
            let compactWorkspaceBinding = Binding<MimiWorkspaceDestination?>(
                get: { isWide ? nil : activeWorkspace },
                set: { if !isWide { activeWorkspace = $0 } }
            )

            Group {
                if isWide {
                    iPadSplitLayout
                } else {
                    iPhoneMobileLayout(drawerWidth: drawerWidth)
                }
            }
            .foregroundStyle(ink)
            .background(isWide ? page : boardSurface)
            .tint(dark ? .white : ink)
            .sheet(isPresented: $moreVisible, onDismiss: finishSettings) { settingsSheet }
            .sheet(isPresented: $addVisible, onDismiss: finishAddMenu) { addMenuSheet }
            .animation(motion, value: splitSidebarVisible)
            .animation(motion, value: drawerOpen)
            .onChange(of: isWide) { _, wide in
                if wide && drawerOpen {
                    drawerOpen = false
                    drawerDragOffset = 0
                }
            }
            .onChange(of: store.isConnected) { _, connected in
                if !connected { presentedImage = nil; genUIDetail = nil }
            }
            .sheet(item: $genUIDetail) { detail in genUIDetailSheet(detail) }
            .onChange(of: store.selectedID) {
                presentedImage = nil
                genUIDetail = nil
                #if os(iOS)
                attachmentPreview = nil
                #endif
            }
            #if os(iOS)
            .fullScreenCover(item: compactWorkspaceBinding) { destination in
                workspaceContent(destination, false, false, {}, closeWorkspace)
                    .preferredColorScheme(preferredScheme)
            }
            .sheet(isPresented: $filesVisible) { filePicker }
            .photosPicker(isPresented: $photosVisible, selection: $pickedPhoto, matching: .images)
            .onChange(of: pickedPhoto) { _, selection in loadPhoto(selection) }
            .sheet(item: $attachmentPreview) { item in QuickLookPreviewController(url: item.url) }
            #else
            .sheet(item: compactWorkspaceBinding) { destination in
                workspaceContent(destination, false, false, {}, closeWorkspace)
                    .preferredColorScheme(preferredScheme)
            }
            #endif
            #if os(macOS)
            .onExitCommand { closeDrawer() }
            #endif
        }
        .preferredColorScheme(preferredScheme)
    }

    // MARK: - iPad True Dual-Column Layout (Persistent Recessed 280pt Sidebar + Floating Board)

    private var iPadSplitLayout: some View {
        ZStack {
            page.ignoresSafeArea()

            HStack(spacing: 0) {
                if splitSidebarVisible {
                    sidebarPanel(isSplit: true)
                        .frame(width: NativeChatLayoutMetrics.iPadSidebarWidth)
                        .background(page)
                        .transition(.move(edge: .leading).combined(with: .opacity))
                }

                Group {
                    if let destination = activeWorkspace {
                        workspaceContent(
                            destination,
                            true,
                            splitSidebarVisible,
                            toggleSplitSidebar,
                            closeWorkspace
                        )
                    } else {
                        chatBoardColumn(isWide: true)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .fill(boardSurface)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .strokeBorder(hairline, lineWidth: 0.75)
                        .allowsHitTesting(false)
                )
                .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                .shadow(color: .black.opacity(dark ? 0.38 : 0.07), radius: 12, y: 4)
                .padding(.leading, splitSidebarVisible ? 0 : 10)
                .padding(.trailing, 10)
                .padding(.vertical, 8)
            }
        }
    }

    // MARK: - iPhone ChatGPT Mobile Hierarchy (Full-Bleed Edge-to-Edge Canvas + 82% Slide-Over Drawer)

    private func iPhoneMobileLayout(drawerWidth: CGFloat) -> some View {
        ZStack(alignment: .leading) {
            boardSurface.ignoresSafeArea()

            chatBoardColumn(isWide: false)
                .accessibilityHidden(drawerOpen)
                .allowsHitTesting(!drawerOpen)

            if drawerOpen {
                Color.black.opacity(dark ? 0.45 : 0.24)
                    .ignoresSafeArea()
                    .onTapGesture { closeDrawer() }
                    .transition(.opacity)
                    .zIndex(1)

                sidebarPanel(isSplit: false)
                    .frame(width: drawerWidth, alignment: .leading)
                    .background {
                        drawerBackdrop
                            .ignoresSafeArea(edges: .vertical)
                    }
                    .overlay(alignment: .trailing) {
                        Rectangle()
                            .fill(hairline)
                            .frame(width: 0.5)
                            .ignoresSafeArea(edges: .vertical)
                    }
                    .shadow(color: .black.opacity(dark ? 0.50 : 0.16), radius: 18, x: 4, y: 0)
                    .offset(x: min(0, drawerDragOffset))
                    .gesture(drawerDismissGesture(drawerWidth: drawerWidth))
                    .transition(.move(edge: .leading))
                    .zIndex(2)
            }
        }
    }

    private func drawerDismissGesture(drawerWidth: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 16, coordinateSpace: .local)
            .onChanged { value in
                guard value.translation.width < 0,
                      abs(value.translation.width) > abs(value.translation.height) else { return }
                drawerDragOffset = value.translation.width
            }
            .onEnded { value in
                if value.translation.width < -(drawerWidth * 0.28) || value.predictedEndTranslation.width < -(drawerWidth * 0.45) {
                    drawerDragOffset = 0
                    closeDrawer()
                } else {
                    withAnimation(motion) { drawerDragOffset = 0 }
                }
            }
    }

    private func chatBoardColumn(isWide: Bool) -> some View {
        VStack(spacing: 0) {
            header(isWide: isWide)
            Divider().overlay(hairline.opacity(isWide ? 0.65 : 0.5))
            conversation(isWide: isWide)
            composer(isWide: isWide)
        }
        #if os(iOS)
        .fullScreenCover(item: $presentedImage) { image in
            NativeChatImageViewer(data: image.data)
        }
        #else
        .sheet(item: $presentedImage) { image in
            NativeChatImageViewer(data: image.data).frame(minWidth: 350, minHeight: 400)
        }
        #endif
    }

    // MARK: - Desktop-R2 Layered Settings Sheet (Zero Lavender Menu Dyeing)

    private var settingsSheet: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    // Section 1: Theme Swatch Cards
                    VStack(alignment: .leading, spacing: 10) {
                        Text("主题配色")
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(muted)
                            .padding(.horizontal, 4)

                        HStack(spacing: 12) {
                            themeSwatchCard(
                                id: "purple",
                                title: "静谧紫",
                                subtitle: "#72246C · 学院紫",
                                solid: Color(red: 114/255, green: 36/255, blue: 108/255),
                                bubbleColor: Color(red: 69/255, green: 27/255, blue: 75/255)
                            )
                            themeSwatchCard(
                                id: "blue",
                                title: "云雾蓝",
                                subtitle: "#5C7CF6 · 冷静蓝",
                                solid: Color(red: 92/255, green: 124/255, blue: 246/255),
                                bubbleColor: Color(red: 27/255, green: 39/255, blue: 75/255)
                            )
                        }
                    }

                    // Section 2: Display Mode Segmented Pill
                    VStack(alignment: .leading, spacing: 10) {
                        Text("显示模式")
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(muted)
                            .padding(.horizontal, 4)

                        HStack(spacing: 4) {
                            displayModePill(id: "system", title: "跟随系统")
                            displayModePill(id: "light", title: "浅色")
                            displayModePill(id: "dark", title: "深色")
                        }
                        .padding(4)
                        .background(cardSurface, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .strokeBorder(hairline, lineWidth: 0.75)
                        )
                    }

                    // Section 3: Workspace & Execution Environment Grouped Card
                    VStack(alignment: .leading, spacing: 10) {
                        Text("工作区与设备")
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(muted)
                            .padding(.horizontal, 4)

                        VStack(spacing: 0) {
                            layeredActionRow(
                                icon: "link",
                                title: "连接工作区",
                                badge: store.isConnected ? "已连接" : "未连接",
                                badgeColor: store.isConnected ? statusConnectedColor : muted
                            ) {
                                leaveSettings(for: .connection)
                            }
                            Divider().overlay(hairline).padding(.leading, 48)
                            layeredActionRow(
                                icon: "square.grid.2x2",
                                title: "打开工坊",
                                badge: "多智能体协同",
                                badgeColor: muted
                            ) {
                                leaveSettings(for: .workspace(.workshop))
                            }
                            Divider().overlay(hairline).padding(.leading, 48)
                            layeredActionRow(
                                icon: "doc.text",
                                title: "资料库",
                                badge: "原件与文献",
                                badgeColor: muted
                            ) {
                                leaveSettings(for: .workspace(.library))
                            }
                            Divider().overlay(hairline).padding(.leading, 48)
                            layeredActionRow(
                                icon: deviceSymbolName,
                                title: "选择执行设备",
                                badge: "本机 / 远程",
                                badgeColor: muted
                            ) {
                                leaveSettings(for: .device)
                            }
                        }
                        .background(cardSurface, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 18, style: .continuous)
                                .strokeBorder(hairline, lineWidth: 0.75)
                        )
                    }
                }
                .padding(20)
            }
            .background(page.ignoresSafeArea())
            .navigationTitle("设置与更多")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { moreVisible = false }
                        .fontWeight(.semibold)
                        .foregroundStyle(accent)
                }
            }
        }
        .tint(dark ? .white : ink)
        .accessibilityAction(.escape) { moreVisible = false }
        .preferredColorScheme(preferredScheme)
        #if os(macOS)
        .frame(minWidth: 420, minHeight: 420)
        #endif
    }

    private func themeSwatchCard(id: String, title: String, subtitle: String, solid: Color, bubbleColor: Color) -> some View {
        let selected = palette == id
        return Button {
            palette = id
        } label: {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(solid)
                        .frame(width: 28, height: 20)
                        .overlay(
                            Text("Aa")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(.white)
                        )
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(bubbleColor)
                        .frame(width: 22, height: 20)
                    Spacer()
                    Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                        .font(.system(size: 16))
                        .foregroundStyle(selected ? accent : muted.opacity(0.6))
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(ink)
                    Text(subtitle)
                        .font(.caption2)
                        .foregroundStyle(muted)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(cardSurface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(selected ? accent.opacity(0.85) : hairline, lineWidth: selected ? 1.25 : 0.75)
            )
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? [.isSelected] : [])
    }

    private func displayModePill(id: String, title: String) -> some View {
        let selected = displayMode == id
        return Button {
            displayMode = id
        } label: {
            Text(title)
                .font(.subheadline.weight(selected ? .semibold : .regular))
                .foregroundStyle(selected ? ink : muted)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(selected ? (dark ? Color.white.opacity(0.14) : Color.white) : Color.clear)
                )
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? [.isSelected] : [])
    }

    private func layeredActionRow(icon: String, title: String, badge: String, badgeColor: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: icon)
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(ink)
                    .frame(width: 24, height: 24)
                Text(title)
                    .font(.body)
                    .foregroundStyle(ink)
                Spacer(minLength: 8)
                Text(badge)
                    .font(.caption)
                    .foregroundStyle(badgeColor)
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(muted.opacity(0.6))
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 14)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private var deviceSymbolName: String {
        #if os(iOS)
        return UIDevice.current.userInterfaceIdiom == .pad ? "ipad" : "iphone"
        #else
        return "laptopcomputer"
        #endif
    }

    // MARK: - Desktop-R2 Grouped '+' Tool Popover Sheet (Replaces raw confirmationDialog)

    private var addMenuSheet: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("添加内容与工具")
                    .font(.headline.weight(.semibold))
                    .foregroundStyle(ink)
                Spacer()
                Button {
                    addVisible = false
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(muted)
                        .frame(width: 30, height: 30)
                        .background(cardSurface, in: Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭添加菜单")
            }

            VStack(alignment: .leading, spacing: 8) {
                Text("添加内容")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(muted)
                    .padding(.horizontal, 4)

                VStack(spacing: 0) {
                    addMenuRow(assetName: "file", title: "上传文件", detail: "PDF · 文档 · 音频") {
                        leaveAddMenu(for: .files)
                    }
                    .disabled(!store.isConnected)
                    Divider().overlay(hairline).padding(.leading, 48)
                    addMenuRow(assetName: "image", title: "照片与图片", detail: "照片图库") {
                        leaveAddMenu(for: .photos)
                    }
                    .disabled(!store.isConnected)
                }
                .background(cardSurface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .strokeBorder(hairline, lineWidth: 0.75)
                )
            }

            VStack(alignment: .leading, spacing: 8) {
                Text("工具与能力")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(muted)
                    .padding(.horizontal, 4)

                VStack(spacing: 0) {
                    addMenuRow(assetName: "grid", title: "选择能力", detail: "MCP · Skills · 扩展") {
                        leaveAddMenu(for: .workspace(.capabilities))
                    }
                    Divider().overlay(hairline).padding(.leading, 48)
                    addMenuRow(assetName: "work", title: "工坊", detail: "多智能体协同任务") {
                        leaveAddMenu(for: .workspace(.workshop))
                    }
                    Divider().overlay(hairline).padding(.leading, 48)
                    addMenuRow(assetName: "file", title: "资料库", detail: "会话附件与研究文献") {
                        leaveAddMenu(for: .workspace(.library))
                    }
                    Divider().overlay(hairline).padding(.leading, 48)
                    layeredActionRow(
                        icon: deviceSymbolName,
                        title: "执行环境",
                        badge: "本机 / 云电脑",
                        badgeColor: muted
                    ) {
                        leaveAddMenu(for: .device)
                    }
                }
                .background(cardSurface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .strokeBorder(hairline, lineWidth: 0.75)
                )
            }

            Spacer(minLength: 0)
        }
        .padding(20)
        .background(boardSurface.ignoresSafeArea())
        .foregroundStyle(ink)
        .tint(dark ? .white : ink)
        .preferredColorScheme(preferredScheme)
        #if os(iOS)
        .presentationDetents([.fraction(0.56), .medium])
        .presentationDragIndicator(.visible)
        .presentationBackground(boardSurface)
        #endif
    }

    private func addMenuRow(assetName: String, title: String, detail: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                asset(assetName, size: 20)
                    .frame(width: 24, height: 24)
                Text(title)
                    .font(.body)
                    .foregroundStyle(ink)
                Spacer(minLength: 8)
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(muted)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 13)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func leaveAddMenu(for action: AddAction) {
        addAction = action
        addVisible = false
    }

    private func finishAddMenu() {
        let action = addAction
        addAction = nil
        guard let action else { return }
        switch action {
        case .workspace(let destination): openWorkspace(destination)
        case .device: onDevice()
        case .files, .photos:
            #if os(iOS)
            pickerScope = store.attachmentScope
            if action == .files { filesVisible = true }
            else { photosVisible = true }
            #else
            openWorkspace(.chat)
            #endif
        }
    }

    #if os(iOS)
    private var filePicker: some View {
        DocumentPickerView(allowedContentTypes: [.item]) { urls in
            filesVisible = false
            guard let url = urls.first, let scope = pickerScope else { return }
            Task { await store.addAttachment(url: url, scope: scope) }
        }
    }

    private func loadPhoto(_ item: PhotosPickerItem?) {
        guard let item, let scope = pickerScope else { return }
        pickedPhoto = nil
        Task {
            do {
                guard let data = try await item.loadTransferable(type: Data.self),
                      let image = UIImage(data: data), let png = image.pngData() else {
                    store.attachmentImportFailed(scope: scope)
                    return
                }
                await store.addAttachment(data: png, name: "照片-\(UUID().uuidString.prefix(8)).png",
                                          mime: "image/png", scope: scope)
            } catch {
                store.attachmentImportFailed(scope: scope)
            }
        }
    }
    #endif

    private func openSettings() {
        composerFocused = false
        searchFocused = false
        moreVisible = true
    }

    private func leaveSettings(for action: SettingsAction) {
        settingsAction = action
        moreVisible = false
    }

    private func finishSettings() {
        // Parent callbacks may present their own sheets; wait for this one to dismiss.
        let action = settingsAction
        settingsAction = nil
        guard let action else {
            accessibilityFocus = drawerOpen ? .sidebar : .menu
            return
        }
        if drawerOpen { closeDrawer() }
        switch action {
        case .connection: onConnect()
        case .workspace(let destination): openWorkspace(destination)
        case .device: onDevice()
        }
    }

    // MARK: - Clean 1-Row Top Header (50pt)

    private func header(isWide: Bool) -> some View {
        ZStack {
            HStack(spacing: 4) {
                if isWide {
                    if !splitSidebarVisible {
                        Button(action: toggleSplitSidebar) {
                            Image(systemName: "sidebar.left")
                                .font(.system(size: 17, weight: .medium))
                                .foregroundStyle(ink)
                                .frame(width: 38, height: 38)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("展开侧边栏")
                        .accessibilityFocused($accessibilityFocus, equals: .menu)
                    }
                } else {
                    Button(action: openDrawer) {
                        asset("menu", size: 20)
                            .frame(width: 40, height: 40)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("打开侧边栏")
                    .accessibilityFocused($accessibilityFocus, equals: .menu)
                }

                Spacer(minLength: 8)

                HStack(spacing: 2) {
                    Button(action: createChat) {
                        asset("new", size: 19)
                            .frame(width: 38, height: 38)
                            .contentShape(Rectangle())
                    }
                    .disabled(pendingSessionChange || store.isStreaming)
                    .accessibilityLabel("新建对话")

                    Button(action: openSettings) {
                        asset("more", size: 19)
                            .frame(width: 38, height: 38)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("更多")
                }
                .buttonStyle(.plain)
            }

            mimiHeaderPill
        }
        .padding(.horizontal, isWide ? 14 : 10)
        .frame(height: NativeChatLayoutMetrics.headerHeight)
    }

    private var mimiHeaderPill: some View {
        Menu {
            Section(store.isConnected ? (connectionHost ?? "远程工作区已连接") : "尚未连接工作区") {
                Button(action: onConnect) {
                    Label(store.isConnected ? "管理工作区连接" : "连接工作区", systemImage: "link")
                }
                Button(action: onDevice) {
                    Label("选择执行设备", systemImage: deviceSymbolName)
                }
            }
            Section("工作区") {
                Button { openWorkspace(.workshop) } label: {
                    Label("工坊", systemImage: "square.stack.3d.up")
                }
                Button { openWorkspace(.library) } label: {
                    Label("资料库", systemImage: "doc.text")
                }
                Button { openWorkspace(.capabilities) } label: {
                    Label("能力", systemImage: "square.grid.2x2")
                }
            }
        } label: {
            HStack(spacing: 6) {
                Circle()
                    .fill(store.isConnected ? statusConnectedColor : statusIdleColor)
                    .frame(width: 6, height: 6)
                Text("秘秘")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(ink)
                Image(systemName: "chevron.down")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(muted)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(cardSurface.opacity(dark ? 0.72 : 0.85), in: Capsule())
            .overlay(Capsule().strokeBorder(hairline, lineWidth: 0.5))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(store.isConnected ? "秘秘，会话已连接" : "秘秘，尚未连接工作区")
    }

    // MARK: - Conversation & Refined Empty Home

    private func conversation(isWide: Bool) -> some View {
        ScrollViewReader { proxy in
            GeometryReader { geometry in
                let messages = visibleMessages
                let inlineCards = inlineActivityCards(for: messages)
                ScrollView {
                    VStack(alignment: .leading, spacing: 22) {
                        if messages.isEmpty && store.turnActivityOrder.isEmpty {
                            #if DEBUG
                            if let previewBackdrop = debugSidebarOpticalBackdrop {
                                previewBackdrop
                            } else {
                                emptyHomeSurface(minHeight: max(0, geometry.size.height - 44))
                            }
                            #else
                            emptyHomeSurface(minHeight: max(0, geometry.size.height - 44))
                            #endif
                        } else {
                            ForEach(messages) { message in
                                if let card = inlineCards.beforeAssistantMessageID[message.id] {
                                    MultiAgentActivityView(card: card)
                                }
                                messageView(message)
                            }
                            ForEach(inlineCards.trailing) { card in
                                MultiAgentActivityView(card: card)
                            }
                        }
                        if store.isStreaming {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("正在回复…").font(.footnote).foregroundStyle(muted)
                            }
                            .accessibilityElement(children: .combine)
                        }
                        Color.clear.frame(height: 1).id(ScrollTarget.bottom)
                            .background {
                                GeometryReader { marker in
                                    Color.clear.preference(key: NativeChatBottomPreference.self,
                                        value: marker.frame(in: .named("mimi-chat-scroll")).maxY)
                                }
                            }
                    }
                    .frame(
                        maxWidth: isWide ? NativeChatLayoutMetrics.readingColumnMaxWidth : .infinity,
                        alignment: .leading
                    )
                    .padding(.horizontal, isWide ? 24 : 16)
                    .padding(.top, 18)
                    .padding(.bottom, 22)
                    .frame(maxWidth: .infinity, alignment: .center)
                }
                .coordinateSpace(name: "mimi-chat-scroll")
                .refreshable {
                    await store.refresh()
                }
                .onPreferenceChange(NativeChatBottomPreference.self) { bottom in
                    followingTail = bottom <= geometry.size.height + 40
                }
                .scrollDismissesKeyboard(.interactively)
                .onAppear { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                // Follow a live answer only while the reader remains near the tail.
                .onChange(of: store.messages.count) {
                    if followingTail || store.messages.last?.role == "user" {
                        withAnimation(motion) { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                    }
                }
                .onChange(of: store.messages.last?.text) {
                    if followingTail { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                }
                .onChange(of: store.turnActivityOrder) {
                    if followingTail {
                        withAnimation(motion) { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                    }
                }
                .onChange(of: store.selectedID) {
                    proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom)
                }
                .onChange(of: composerFocused) { _, focused in
                    if focused { withAnimation(motion) { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) } }
                }
            }
        }
    }

    private func emptyHomeSurface(minHeight: CGFloat) -> some View {
        VStack(spacing: 24) {
            Spacer(minLength: 18)

            VStack(spacing: 10) {
                HStack(spacing: 6) {
                    Circle().fill(accentSolid).frame(width: 7, height: 7)
                    Text("MIMI · 秘秘")
                        .font(.caption.weight(.semibold))
                        .tracking(1.1)
                        .foregroundStyle(muted)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 5)
                .background(cardSurface, in: Capsule())
                .overlay(Capsule().strokeBorder(hairline, lineWidth: 0.75))

                Text("今天想做什么？")
                    .font(.title2.weight(.semibold))
                    .foregroundStyle(ink)
                    .multilineTextAlignment(.center)

                Text("多 Agent 协同 · 资料库原件 · 本机与远程执行")
                    .font(.footnote)
                    .foregroundStyle(muted)
                    .multilineTextAlignment(.center)
            }

            // Desktop-R2 neutral surface quick-entry cards (zero purple dyeing).
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
                quickEntryCard(assetName: "work", title: "工坊", subtitle: "实时追踪与派工") { openWorkspace(.workshop) }
                quickEntryCard(assetName: "file", title: "资料库", subtitle: "PDF 与研究文献") { openWorkspace(.library) }
                quickEntryCard(assetName: "grid", title: "能力", subtitle: "MCP · Skills 工具") { openWorkspace(.capabilities) }
                quickEntrySystemCard(symbol: deviceSymbolName, title: "执行设备", subtitle: "切换本机与云端", action: onDevice)
            }
            .frame(maxWidth: 460)

            if !store.isConnected {
                Button(action: onConnect) {
                    HStack(spacing: 8) {
                        Image(systemName: "link")
                            .font(.subheadline.weight(.semibold))
                        Text("连接工作区以开始对话")
                            .font(.subheadline.weight(.semibold))
                    }
                    .foregroundStyle(.white)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 12)
                    .background(accentSolid, in: Capsule())
                }
                .buttonStyle(.plain)
            }

            Spacer(minLength: 18)
        }
        .frame(maxWidth: .infinity, minHeight: minHeight)
    }

    private func quickEntryCard(assetName: String, title: String, subtitle: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 8) {
                asset(assetName, size: 19)
                    .frame(width: 30, height: 30)
                    .background(dark ? Color.white.opacity(0.06) : Color.black.opacity(0.05),
                                in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(ink)
                    Text(subtitle)
                        .font(.caption2)
                        .foregroundStyle(muted)
                        .lineLimit(1)
                }
            }
            .padding(13)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(cardSurface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(hairline, lineWidth: 0.75)
            )
        }
        .buttonStyle(.plain)
    }

    private func quickEntrySystemCard(symbol: String, title: String, subtitle: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 8) {
                Image(systemName: symbol)
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(ink)
                    .frame(width: 30, height: 30)
                    .background(dark ? Color.white.opacity(0.06) : Color.black.opacity(0.05),
                                in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(ink)
                    Text(subtitle)
                        .font(.caption2)
                        .foregroundStyle(muted)
                        .lineLimit(1)
                }
            }
            .padding(13)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(cardSurface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(hairline, lineWidth: 0.75)
            )
        }
        .buttonStyle(.plain)
    }

    private var visibleMessages: [MimiChatMessage] {
        store.messages.filter { $0.imageData != nil || ($0.role != "tool" && (!$0.text.isEmpty || !$0.blocks.isEmpty)) }
    }

    private func inlineActivityCards(
        for messages: [MimiChatMessage]
    ) -> (beforeAssistantMessageID: [String: MultiAgentTurnCard], trailing: [MultiAgentTurnCard]) {
        var before: [String: MultiAgentTurnCard] = [:]
        var attachedRunIDs: Set<String> = []
        for message in messages where message.role == "assistant" {
            if let rid = message.runID, !attachedRunIDs.contains(rid), let card = store.turnActivities[rid] {
                before[message.id] = card
                attachedRunIDs.insert(rid)
            }
        }
        let trailing = store.turnActivityOrder.compactMap { rid -> MultiAgentTurnCard? in
            guard !attachedRunIDs.contains(rid) else { return nil }
            return store.turnActivities[rid]
        }
        return (before, trailing)
    }

    private func messageView(_ message: MimiChatMessage) -> some View {
        let isUser = message.role == "user"
        let presentation = message.presentation
        return HStack(alignment: .top, spacing: 0) {
            if isUser { Spacer(minLength: 32) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: 3) {
                VStack(alignment: .leading, spacing: 10) {
                    if let data = message.imageData { messageImage(data) }
                    if !presentation.text.isEmpty {
                        renderedMessageText(presentation.text, isUser: isUser)
                            .font(.body)
                            .foregroundStyle(ink)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: isUser ? nil : .infinity, alignment: .leading)
                    }
                    ForEach(Array(presentation.blocks.enumerated()), id: \.offset) { _, block in
                        NativeGenUIBlockView(block: block, references: message.genUIReferences, surface: cardSurface, accent: accent, showDetail: { genUIDetail = $0 },
                                             showImage: { presentedImage = NativeChatPresentedImage(data: $0) })
                    }
                }
                .padding(isUser ? EdgeInsets(top: 12, leading: 15, bottom: 12, trailing: 15) : EdgeInsets())
                .background {
                    if isUser { RoundedRectangle(cornerRadius: 22, style: .continuous).fill(bubble) }
                }
                .contextMenu { messageActions(message, compact: false) }

                if isUser || message.role == "assistant" {
                    HStack(spacing: 1) { messageActions(message, compact: true) }
                        .buttonStyle(.plain)
                        .foregroundStyle(muted)
                        .task(id: message.isPersisted) { await store.loadRating(message) }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityLabel(isUser ? "你" : "秘秘")
        }
        .frame(maxWidth: .infinity, alignment: isUser ? .trailing : .leading)
    }

    @ViewBuilder
    private func messageActions(_ message: MimiChatMessage, compact: Bool) -> some View {
        if !message.actionText.isEmpty {
            messageAction("复制", icon: "doc.on.doc", compact: compact) { copy(message.actionText) }
            messageAction("引用", icon: "quote.opening", compact: compact) {
                store.quoteMessage(message)
                composerFocused = true
            }
        }
        if message.role == "user" {
            messageAction("编辑", icon: "pencil", compact: compact) {
                store.editMessage(message)
                composerFocused = true
            }
        }
        if message.role == "assistant", message.isPersisted {
            let rating = store.ratingValue(message)
            messageAction("有用", icon: rating == "up" ? "hand.thumbsup.fill" : "hand.thumbsup", compact: compact) {
                Task { await store.rateMessage(message, value: "up") }
            }
            messageAction("没用", icon: rating == "down" ? "hand.thumbsdown.fill" : "hand.thumbsdown", compact: compact) {
                Task { await store.rateMessage(message, value: "down") }
            }
            if store.regenerationSource(message) != nil {
                messageAction("重新生成", icon: "arrow.clockwise", compact: compact) {
                    Task { await store.regenerateMessage(message) }
                }
                .disabled(store.isStreaming || store.composerBusy || !store.isConnected)
            }
        }
    }

    private func messageAction(_ title: String, icon: String, compact: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            if compact {
                Image(systemName: icon).font(.footnote).frame(width: 44, height: 44).contentShape(Rectangle())
            } else {
                Label(title, systemImage: icon)
            }
        }
        .accessibilityLabel(title)
    }

    private func copy(_ text: String) {
        #if canImport(UIKit)
        UIPasteboard.general.string = text
        #elseif canImport(AppKit)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        #endif
    }

    private func genUIDetailSheet(_ detail: NativeGenUIDetail) -> some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if !detail.text.isEmpty { Text(detail.text).textSelection(.enabled) }
                    if let url = detail.imageURL { NativeGenUIImagePreview(url: url) }
                    if let url = detail.url { Link("打开链接", destination: url) }
                    if let text = detail.copyText { Button("复制") { copy(text) } }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding()
            }
            .navigationTitle(detail.title)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("完成") { genUIDetail = nil } }
            }
        }
        .tint(accent)
    }

    private func renderedMessageText(_ raw: String, isUser: Bool) -> Text {
        if !isUser, let md = try? AttributedString(
            markdown: raw,
            options: AttributedString.MarkdownParsingOptions(
                interpretedSyntax: .inlineOnlyPreservingWhitespace
            )
        ) {
            return Text(md)
        }
        return Text(raw)
    }

    @ViewBuilder
    private func messageImage(_ data: Data) -> some View {
        #if canImport(UIKit)
        if let image = UIImage(data: data) {
            imageThumbnail(Image(uiImage: image), data: data)
        } else {
            Text("图片无法显示").font(.footnote).foregroundStyle(muted)
        }
        #elseif canImport(AppKit)
        if let image = NSImage(data: data) {
            imageThumbnail(Image(nsImage: image), data: data)
        } else {
            Text("图片无法显示").font(.footnote).foregroundStyle(muted)
        }
        #endif
    }

    private func imageThumbnail(_ image: Image, data: Data) -> some View {
        Button {
            composerFocused = false
            presentedImage = NativeChatPresentedImage(data: data)
        } label: {
            image.resizable().scaledToFit()
                .frame(maxHeight: 260)
                .clipShape(RoundedRectangle(cornerRadius: 16))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("消息图片，查看大图")
        .accessibilityHint("打开全屏图片，可缩放")
    }

    // MARK: - Continuous Capsule Composer Pill (Centered at maxWidth: 680 on iPad)

    private func composer(isWide: Bool) -> some View {
        VStack(spacing: 8) {
            if let error = store.errorText, !error.isEmpty {
                Text(error)
                    .font(.footnote)
                    .foregroundStyle(ink)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(cardSurface, in: RoundedRectangle(cornerRadius: 12))
            }

            composerChips
            if store.isStreaming, !store.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                HStack(spacing: 12) {
                    Button("引导") { Task { await store.steerActiveRun() } }
                        .disabled(!store.canSteer)
                    Button("排入下一条") { Task { await store.enqueueMessage() } }
                        .disabled(!canSend)
                }
                .font(.footnote.weight(.medium))
                .buttonStyle(.bordered)
                .tint(accent)
                .frame(maxWidth: .infinity, alignment: .trailing)
            } else if store.isStreaming, !store.pendingAttachments.isEmpty {
                Button("排入下一条") { Task { await store.enqueueMessage() } }
                    .font(.footnote.weight(.medium))
                    .buttonStyle(.bordered)
                    .disabled(!canSend)
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }

            HStack(alignment: .bottom, spacing: 4) {
                Button {
                    composerFocused = false
                    addVisible = true
                } label: {
                    asset("plus", size: 20).frame(width: 42, height: 44)
                }
                .accessibilityLabel("添加附件与能力")

                TextField("给秘秘发消息", text: $store.draft, axis: .vertical)
                    .font(.body)
                    .lineLimit(1...5)
                    .textFieldStyle(.plain)
                    .disabled(pendingSessionChange)
                    .focused($composerFocused)
                    .accessibilityLabel("消息")
                    .accessibilityFocused($accessibilityFocus, equals: .composer)
                    .padding(.vertical, 10)

                Button(action: composerPrimaryAction) {
                    ZStack {
                        if store.isStreaming {
                            Circle().fill(accentSolid).frame(width: 34, height: 34)
                            RoundedRectangle(cornerRadius: 3).fill(.white).frame(width: 13, height: 13)
                        } else {
                            // Original asset: 34pt circle, 19pt plane at (-1.2673, +1.2673).
                            sendButtonImage
                                .resizable().scaledToFit().frame(width: 34, height: 34)
                                .accessibilityHidden(true)
                        }
                    }
                    .frame(width: 42, height: 44)
                    .contentShape(Rectangle())
                }
                .disabled(store.isStreaming ? !store.canStop : !canSend)
                .opacity((store.isStreaming ? store.canStop : canSend) ? 1 : 0.45)
                .accessibilityLabel(store.isStreaming ? "停止回复" : "发送消息")
                .keyboardShortcut(store.isStreaming ? nil : KeyboardShortcut(.return, modifiers: .command))
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 4)
            .background(inputSurface, in: RoundedRectangle(cornerRadius: 26, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 26, style: .continuous)
                    .strokeBorder(hairline, lineWidth: 0.75)
                    .allowsHitTesting(false)
            }
        }
        .frame(maxWidth: isWide ? NativeChatLayoutMetrics.readingColumnMaxWidth : .infinity)
        .padding(.horizontal, isWide ? 24 : 12)
        .padding(.top, 6)
        .padding(.bottom, isWide ? 14 : 10)
        .frame(maxWidth: .infinity, alignment: .center)
        .background(boardSurface)
    }

    @ViewBuilder
    private var composerChips: some View {
        if let quote = store.quote {
            HStack {
                Image(systemName: "quote.opening")
                Text(quote).lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
                chipButton("移除引用", icon: "xmark") { store.clearQuote() }
            }
            .font(.footnote)
            .padding(.leading, 10)
            .background(cardSurface, in: RoundedRectangle(cornerRadius: 10))
        }
        if !store.queuedMessages.isEmpty || !store.pendingAttachments.isEmpty {
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(store.queuedMessages) { item in
                        HStack(spacing: 6) {
                            Image(systemName: "text.append")
                            Text(item.text.isEmpty ? "附件" : item.text).lineLimit(1).frame(maxWidth: 150)
                            chipButton("移除排队消息", icon: "xmark") {
                                Task { await store.deleteQueuedMessage(item.id) }
                            }
                        }
                        .padding(.leading, 10)
                        .background(cardSurface, in: Capsule())
                    }
                    ForEach(store.pendingAttachments) { attachment in attachmentChip(attachment) }
                }
                .font(.footnote)
            }
            .scrollIndicators(.hidden)
        }
    }

    private func attachmentChip(_ attachment: NativePendingAttachment) -> some View {
        HStack(spacing: 3) {
            #if os(iOS)
            Button {
                attachmentPreview = QuickLookPreviewItem(url: attachment.url)
            } label: {
                Label(attachment.name, systemImage: "paperclip").lineLimit(1).frame(maxWidth: 145)
                    .frame(minHeight: 44).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint("预览附件")
            #else
            Text(attachment.name).lineLimit(1)
            #endif
            switch attachment.phase {
            case .uploading:
                ProgressView().controlSize(.small).accessibilityLabel("正在上传")
                chipButton("取消上传", icon: "xmark") { Task { await store.deleteAttachment(attachment.id) } }
            case .deleting:
                ProgressView().controlSize(.small).accessibilityLabel("正在移除").padding(.trailing, 8)
            case .ready:
                chipButton("移除附件", icon: "xmark") { Task { await store.deleteAttachment(attachment.id) } }
            case .failed(let reason):
                Text(reason).foregroundStyle(muted).lineLimit(1)
                chipButton("重试上传", icon: "arrow.clockwise") { Task { await store.retryAttachment(attachment.id) } }
                chipButton("移除附件", icon: "xmark") { Task { await store.deleteAttachment(attachment.id) } }
            case .deleteFailed:
                Text("移除失败").foregroundStyle(muted)
                chipButton("重试移除", icon: "arrow.clockwise") { Task { await store.deleteAttachment(attachment.id) } }
            }
        }
        .padding(.leading, 10)
        .background(cardSurface, in: Capsule())
    }

    private func chipButton(_ title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon).frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(title)
        .buttonStyle(.plain)
    }

    // MARK: - Unified Sidebar (Shared by iPad Recessed 280pt Rail & iPhone 82% Slide-Over Drawer)

    private func sidebarPanel(isSplit: Bool) -> some View {
        VStack(spacing: 0) {
            if isSplit {
                // iPad persistent rail top bar: brand + collapse sidebar + new chat
                HStack(spacing: 6) {
                    Text("秘秘")
                        .font(.headline.weight(.semibold))
                        .foregroundStyle(ink)
                        .accessibilityAddTraits(.isHeader)
                    Spacer()
                    Button(action: toggleSplitSidebar) {
                        Image(systemName: "sidebar.left")
                            .font(.system(size: 16, weight: .medium))
                            .foregroundStyle(muted)
                            .frame(width: 34, height: 34)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("收起侧边栏")
                    .accessibilityFocused($accessibilityFocus, equals: .sidebar)

                    Button(action: createChat) {
                        asset("new", size: 18)
                            .frame(width: 34, height: 34)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(pendingSessionChange || store.isStreaming)
                    .accessibilityLabel("新建对话")
                }
                .padding(.horizontal, 14)
                .padding(.top, 12)
                .padding(.bottom, 8)

                sidebarSearchBar
                    .padding(.horizontal, 12)
                    .padding(.bottom, 10)
            } else {
                // ChatGPT Mobile pattern: inline search bar right at the top of the drawer + new chat icon
                HStack(spacing: 8) {
                    sidebarSearchBar
                    Button(action: createChat) {
                        asset("new", size: 19)
                            .frame(width: 38, height: 38)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(pendingSessionChange || store.isStreaming)
                    .accessibilityLabel("新建对话")
                    .accessibilityFocused($accessibilityFocus, equals: .sidebar)
                }
                .padding(.horizontal, 12)
                .padding(.top, 12)
                .padding(.bottom, 10)
            }

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    // 1. Unified 4 Core Workspace Entries (秘秘 / 工坊 / 资料库 / 能力)
                    if !coreWorkspaceEntries.isEmpty {
                        VStack(spacing: 2) {
                            ForEach(coreWorkspaceEntries) { entry in
                                let isActive = entry.destination == activeWorkspace
                                sidebarWorkspaceRow(
                                    title: entry.title,
                                    icon: isActive ? entry.activeIcon : entry.icon,
                                    active: isActive
                                ) {
                                    if let dest = entry.destination {
                                        openWorkspace(dest)
                                    } else {
                                        selectMimiChat()
                                    }
                                }
                            }
                        }
                        .padding(.bottom, 8)
                    }

                    Divider().overlay(hairline.opacity(0.75))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)

                    // 2. Compact 智能体 Section
                    if trimmedQuery.isEmpty || !sidebarAgents.isEmpty {
                        HStack {
                            Text("智能体")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(muted)
                                .accessibilityAddTraits(.isHeader)
                            Spacer()
                            Button {
                                openWorkspace(.agentCreator)
                            } label: {
                                Image(systemName: "plus")
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(muted)
                                    .frame(width: 26, height: 26)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("新建智能体")
                        }
                        .padding(.horizontal, 10)
                        .padding(.top, 6)
                        .padding(.bottom, 4)

                        if sidebarAgents.isEmpty {
                            Button {
                                openWorkspace(.workshop)
                            } label: {
                                HStack(spacing: 10) {
                                    nativeChatAssetImage(WanziExpressionState.idle.assetName)
                                        .renderingMode(.original)
                                        .resizable()
                                        .interpolation(.none)
                                        .scaledToFit()
                                        .frame(width: 24, height: 24)
                                        .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text("多智能体协同")
                                            .font(.subheadline)
                                            .foregroundStyle(ink)
                                            .lineLimit(1)
                                        Text("前往工坊查看或点 + 新建")
                                            .font(.caption2)
                                            .foregroundStyle(muted)
                                            .lineLimit(1)
                                    }
                                    Spacer(minLength: 4)
                                    Image(systemName: "chevron.right")
                                        .font(.caption2.weight(.semibold))
                                        .foregroundStyle(muted.opacity(0.6))
                                }
                                .padding(.horizontal, 10)
                                .padding(.vertical, 7)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        } else {
                            ForEach(sidebarAgents) { agent in
                                Button {
                                    openWorkspace(.workshop)
                                } label: {
                                    HStack(spacing: 10) {
                                        nativeChatAssetImage(agent.status.wanziExpression.assetName)
                                            .renderingMode(.original)
                                            .resizable()
                                            .interpolation(.none)
                                            .scaledToFit()
                                            .frame(width: 24, height: 24)
                                            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(agent.name)
                                                .font(.subheadline.weight(.medium))
                                                .foregroundStyle(ink)
                                                .lineLimit(1)
                                            Text(agent.subtitle)
                                                .font(.caption2)
                                                .foregroundStyle(muted)
                                                .lineLimit(1)
                                        }
                                        Spacer(minLength: 4)
                                    }
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                            }
                        }

                        Divider().overlay(hairline.opacity(0.75))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 6)
                    }

                    // 3. 最近对话 Section
                    Text("最近对话")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(muted)
                        .padding(.horizontal, 10)
                        .padding(.top, 4)
                        .padding(.bottom, 6)
                        .accessibilityAddTraits(.isHeader)

                    if filteredSessions.isEmpty {
                        Text(trimmedQuery.isEmpty ? "还没有对话" : "没有匹配的对话")
                            .font(.subheadline)
                            .foregroundStyle(muted)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 8)
                    } else {
                        ForEach(filteredSessions) { session in
                            let selected = activeWorkspace == nil && store.selectedID == session.id
                            Button {
                                chooseSession(session.id)
                            } label: {
                                Text(session.title.isEmpty ? "新对话" : session.title)
                                    .font(.subheadline.weight(selected ? .medium : .regular))
                                    .foregroundStyle(ink)
                                    .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                                    .frame(maxWidth: .infinity, minHeight: 40, alignment: .leading)
                                    .padding(.horizontal, 10)
                                    .background(
                                        selected
                                            ? (dark ? Color.white.opacity(0.08) : Color.black.opacity(0.06))
                                            : .clear,
                                        in: RoundedRectangle(cornerRadius: 11, style: .continuous)
                                    )
                            }
                            .buttonStyle(.plain)
                            .disabled(pendingSessionChange || store.isStreaming)
                            .accessibilityAddTraits(selected ? [.isSelected] : [])
                        }
                    }
                }
                .padding(.horizontal, 10)
                .padding(.bottom, 12)
            }
            .scrollDismissesKeyboard(.interactively)
            .refreshable {
                await store.refresh()
            }

            Divider().overlay(hairline)

            // 4. Pinned Bottom 1-Row Account / Connection + Settings Bar
            sidebarBottomBar(isSplit: isSplit)
        }
        .accessibilityAction(.escape) {
            if !isSplit { closeDrawer() }
        }
    }

    private var sidebarSearchBar: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(muted)
            TextField("搜索对话、资料、智能体", text: $query)
                .textFieldStyle(.plain)
                .font(.subheadline)
                .foregroundStyle(ink)
                .focused($searchFocused)
                .accessibilityLabel("搜索对话、资料、智能体")
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 14))
                        .foregroundStyle(muted)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除搜索")
            }
        }
        .padding(.horizontal, 11)
        .frame(height: 38)
        .background(inputSurface.opacity(dark ? 0.85 : 0.9), in: Capsule())
        .overlay(Capsule().strokeBorder(hairline, lineWidth: 0.6))
    }

    private func sidebarWorkspaceRow(title: String, icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 11) {
                asset(icon, size: 19, color: active ? accent : ink)
                    .frame(width: 22, height: 22, alignment: .center)
                Text(title)
                    .font(.subheadline.weight(active ? .semibold : .regular))
                    .foregroundStyle(ink)
                Spacer()
            }
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, minHeight: 42, alignment: .leading)
            .background(
                active ? (dark ? Color.white.opacity(0.08) : Color.black.opacity(0.06)) : Color.clear,
                in: RoundedRectangle(cornerRadius: 11, style: .continuous)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? [.isSelected] : [])
    }

    private func sidebarBottomBar(isSplit: Bool) -> some View {
        HStack(spacing: 8) {
            Button {
                if !isSplit { closeDrawer() }
                onConnect()
            } label: {
                HStack(spacing: 10) {
                    ZStack(alignment: .bottomTrailing) {
                        Circle()
                            .fill(cardSurface)
                            .frame(width: 30, height: 30)
                            .overlay(
                                Image(systemName: "person.fill")
                                    .font(.system(size: 13, weight: .medium))
                                    .foregroundStyle(muted)
                            )
                            .overlay(Circle().strokeBorder(hairline, lineWidth: 0.75))

                        Circle()
                            .fill(store.isConnected ? statusConnectedColor : statusIdleColor)
                            .frame(width: 9, height: 9)
                            .overlay(Circle().strokeBorder(isSplit ? page : boardSurface, lineWidth: 1.5))
                    }

                    VStack(alignment: .leading, spacing: 1) {
                        Text(accountDisplayTitle)
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(ink)
                            .lineLimit(1)
                        Text(accountDisplaySubtitle)
                            .font(.caption2)
                            .foregroundStyle(muted)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("账号与工作区连接，\(accountDisplayTitle)")

            Button {
                if !isSplit { closeDrawer() }
                onDevice()
            } label: {
                Image(systemName: deviceSymbolName)
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(muted)
                    .frame(width: 34, height: 34)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("执行设备")

            Button(action: openSettings) {
                asset("settings", size: 18, color: muted)
                    .frame(width: 34, height: 34)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("设置")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }

    @ViewBuilder
    private var drawerBackdrop: some View {
        if reduceTransparency || previewReduceTransparencyOverride {
            Rectangle().fill(boardSurface)
        } else {
            ZStack {
                Rectangle().fill(.regularMaterial)
                Rectangle().fill(boardSurface.opacity(dark ? 0.86 : 0.90))
            }
        }
    }

    private var previewReduceTransparencyOverride: Bool {
        #if DEBUG
        return ProcessInfo.processInfo.arguments.contains("-MimiPreviewReduceTransparency")
        #else
        return false
        #endif
    }

    #if DEBUG
    private var debugSidebarOpticalBackdrop: AnyView? {
        let args = ProcessInfo.processInfo.arguments
        if args.contains("-MimiPreviewDenseText") {
            return AnyView(
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(0..<8, id: \.self) { idx in
                        VStack(alignment: .leading, spacing: 6) {
                            Text("第 \(idx + 1) 段 · 多智能体并行验收与隐私网关链路复核记录")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(ink)
                            Text("CoreStore SQLite 持久化回读校验通过：PDF 原件 SHA256 在重启前后保持一致，右栏文档预览支持分页切换与可选文本层提取。iOS 侧栏采用单层材质叠加渐变遮罩，在密集文字背景之上透出柔和光色而不透字，右缘 44pt 自然溶解无硬分界线。")
                                .font(.footnote)
                                .foregroundStyle(idx % 2 == 0 ? ink : muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(idx % 3 == 0 ? bubble : cardSurface, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                    }
                }
            )
        }
        if args.contains("-MimiPreviewBrightImage") {
            return AnyView(
                VStack(alignment: .leading, spacing: 14) {
                    ZStack(alignment: .bottomLeading) {
                        LinearGradient(
                            colors: [
                                Color(red: 1.0, green: 0.42, blue: 0.35),
                                Color(red: 1.0, green: 0.78, blue: 0.22),
                                Color(red: 0.18, green: 0.85, blue: 0.76),
                                Color(red: 0.36, green: 0.52, blue: 1.0),
                            ],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                        .frame(height: 360)
                        .overlay {
                            Circle()
                                .fill(Color.white.opacity(0.45))
                                .frame(width: 190, height: 190)
                                .offset(x: 70, y: -60)
                            RoundedRectangle(cornerRadius: 28, style: .continuous)
                                .fill(Color(red: 0.98, green: 0.24, blue: 0.62).opacity(0.7))
                                .frame(width: 170, height: 150)
                                .offset(x: -55, y: 55)
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                        Text("亮图背景光学穿透校验 · 透光色不透字")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(.black.opacity(0.35), in: Capsule())
                            .padding(14)
                    }
                    HStack(spacing: 12) {
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .fill(LinearGradient(colors: [.yellow, .orange, .pink], startPoint: .top, endPoint: .bottom))
                            .frame(height: 160)
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .fill(LinearGradient(colors: [.cyan, .mint, .blue], startPoint: .top, endPoint: .bottom))
                            .frame(height: 160)
                    }
                    Text("高饱和高亮图块位于侧栏后方时，玻璃材质仅透出柔和色彩光晕，侧栏「对话 / 工坊 / 更多」文字与图标始终清晰锐利。")
                        .font(.footnote)
                        .foregroundStyle(ink)
                }
            )
        }
        return nil
    }
    #endif

    private func asset(_ name: String, size: CGFloat? = nil, color: Color? = nil) -> some View {
        nativeChatAssetImage("Mimi-\(name)")
            .renderingMode(.template)
            .resizable()
            .scaledToFit()
            .frame(width: size ?? min(iconSize, 26), height: size ?? min(iconSize, 26))
            .foregroundStyle(color ?? ink)
            .accessibilityHidden(true)
    }

    private var sendButtonImage: Image {
        // Both the catalog and off-device bundle use the explicit palette asset name.
        nativeChatAssetImage(palette == "blue" ? "Mimi-send-button-blue" : "Mimi-send-button-purple")
            .renderingMode(.original)
    }

    private func toggleSplitSidebar() {
        composerFocused = false
        searchFocused = false
        withAnimation(motion) {
            splitSidebarVisible.toggle()
        }
    }

    private func openDrawer() {
        composerFocused = false
        drawerDragOffset = 0
        drawerOpen = true
        accessibilityFocus = .sidebar
    }

    private func closeDrawer() {
        searchFocused = false
        drawerDragOffset = 0
        drawerOpen = false
        accessibilityFocus = .menu
    }

    private func openWorkspace(_ destination: MimiWorkspaceDestination) {
        composerFocused = false
        searchFocused = false
        if drawerOpen { closeDrawer() }
        activeWorkspace = destination
    }

    private func closeWorkspace() {
        activeWorkspace = nil
    }

    private func selectMimiChat() {
        activeWorkspace = nil
        if drawerOpen { closeDrawer() }
    }

    private func createChat() {
        guard !pendingSessionChange, !store.isStreaming else { return }
        guard store.isConnected else {
            if drawerOpen { closeDrawer() }
            onConnect()
            return
        }
        activeWorkspace = nil
        pendingSessionChange = true
        Task { @MainActor in
            await store.newChat()
            pendingSessionChange = false
            if drawerOpen { closeDrawer() }
        }
    }

    private func chooseSession(_ id: String) {
        guard !pendingSessionChange, !store.isStreaming else { return }
        activeWorkspace = nil
        pendingSessionChange = true
        Task { @MainActor in
            await store.select(id)
            pendingSessionChange = false
            if drawerOpen { closeDrawer() }
        }
    }

    private func composerPrimaryAction() {
        if store.isStreaming {
            Task { await store.stop() }
        } else if canSend {
            // The store binds creation and sending to the connection that owns the draft.
            // Keep keyboard focus; never capture or restore an account's draft in the UI.
            Task { await store.sendFromComposer() }
        }
    }
}


/// macOS previews can load staged PNG resources without an asset catalog compiler.
private func nativeChatAssetImage(_ name: String) -> Image {
    #if os(macOS)
        if let url = Bundle.main.url(forResource: name, withExtension: "png"),
           let image = NSImage(contentsOf: url) {
            return Image(nsImage: image)
        }
    #elseif targetEnvironment(macCatalyst)
        if let path = Bundle.main.path(forResource: name, ofType: "png"),
           let image = UIImage(contentsOfFile: path) { return Image(uiImage: image) }
    #endif
    return Image(name)
}

private struct NativeChatPresentedImage: Identifiable {
    let id = UUID()
    let data: Data
}

private struct NativeChatImageViewer: View {
    let data: Data
    @Environment(\.dismiss) private var dismiss
    @NativeChatViewState private var scale: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1
    @NativeChatViewState private var offset: CGSize = .zero
    @GestureState private var drag: CGSize = .zero
    @AccessibilityFocusState private var closeFocused: Bool

    private var zoom: CGFloat { min(6, max(1, scale * pinch)) }

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Color.black.ignoresSafeArea()
            GeometryReader { geometry in
                fullImage
                    .resizable().scaledToFit()
                    .frame(width: geometry.size.width, height: geometry.size.height)
                    .scaleEffect(zoom)
                    .offset(clampedOffset(CGSize(width: offset.width + drag.width,
                                                 height: offset.height + drag.height),
                                          size: geometry.size, zoom: zoom))
                    .contentShape(Rectangle())
                    .gesture(MagnificationGesture()
                        .updating($pinch) { value, state, _ in state = value }
                        .onEnded { value in
                            scale = min(6, max(1, scale * value))
                            offset = clampedOffset(offset, size: geometry.size, zoom: scale)
                        })
                    .simultaneousGesture(DragGesture()
                        .updating($drag) { value, state, _ in
                            if zoom > 1 { state = value.translation }
                        }
                        .onEnded { value in
                            offset = clampedOffset(CGSize(width: offset.width + value.translation.width,
                                                          height: offset.height + value.translation.height),
                                                   size: geometry.size, zoom: scale)
                        })
                    .onTapGesture(count: 2) { scale = scale > 1 ? 1 : 2; offset = .zero }
                    .accessibilityLabel("全尺寸消息图片")
                    .accessibilityValue("缩放 \(Int(zoom * 100))%")
                    .accessibilityHint("双指缩放，放大后拖动查看；双击切换缩放")
                    .accessibilityAdjustableAction { direction in
                        switch direction {
                        case .increment: scale = min(6, scale + 1)
                        case .decrement: scale = max(1, scale - 1)
                        @unknown default: break
                        }
                        offset = clampedOffset(offset, size: geometry.size, zoom: scale)
                    }
                    .clipped()
            }
            Button { dismiss() } label: {
                nativeChatAssetImage("Mimi-close").renderingMode(.template)
                    .resizable().scaledToFit().frame(width: 24, height: 24)
                    .foregroundStyle(.white)
                    .frame(width: 44, height: 44)
                    .background(Color.black.opacity(0.7), in: Circle())
                    .contentShape(Circle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭图片")
            .accessibilityFocused($closeFocused)
            .padding(16)
        }
        .accessibilityAddTraits(.isModal)
        .accessibilityAction(.escape) { dismiss() }
        .onAppear { closeFocused = true }
        #if os(macOS)
        .onExitCommand { dismiss() }
        #endif
    }

    private var fullImage: Image {
        #if canImport(UIKit)
        return UIImage(data: data).map { Image(uiImage: $0) } ?? Image(systemName: "photo")
        #else
        return NSImage(data: data).map { Image(nsImage: $0) } ?? Image(systemName: "photo")
        #endif
    }

    private func clampedOffset(_ value: CGSize, size: CGSize, zoom: CGFloat) -> CGSize {
        let x = size.width * (zoom - 1) / 2
        let y = size.height * (zoom - 1) / 2
        return CGSize(width: min(x, max(-x, value.width)), height: min(y, max(-y, value.height)))
    }
}

private struct NativeGenUIImagePreview: View {
    let url: URL
    @NativeChatViewState private var requested = false

    var body: some View {
        if requested {
            AsyncImage(url: url) { phase in
                switch phase {
                case .empty: ProgressView().accessibilityLabel("正在加载图片")
                case .success(let image): image.resizable().scaledToFit().frame(maxHeight: 360)
                case .failure: Text("图片加载失败")
                @unknown default: EmptyView()
                }
            }
        } else {
            Button("加载图片") { requested = true }.buttonStyle(.bordered)
        }
    }
}

private struct NativeGenUIDetail: Identifiable {
    let id = UUID()
    let title: String
    let text: String
    var url: URL?
    var copyText: String?
    var imageURL: URL?
}

private struct NativeGenUIBlockView: View {
    let block: NativeGenUIBlock
    let references: [String: NativeGenUIReference]
    let surface: Color
    let accent: Color
    let showDetail: (NativeGenUIDetail) -> Void
    let showImage: (Data) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if block.nodes.isEmpty {
                Text(block.summary).textSelection(.enabled)
            }
            ForEach(Array(block.nodes.enumerated()), id: \.offset) { _, node in
                NativeGenUINodeView(node: node, references: references, accent: accent, showDetail: showDetail, showImage: showImage)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(surface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .tint(accent)
    }
}

private struct NativeGenUINodeView: View {
    let node: NativeGenUINode
    let references: [String: NativeGenUIReference]
    let accent: Color
    let showDetail: (NativeGenUIDetail) -> Void
    let showImage: (Data) -> Void
    @NativeChatViewState private var input = ""
    @NativeChatViewState private var position = 0.0
    @NativeChatViewState private var checked = false

    private var reference: NativeGenUIReference? { node.first("ref").flatMap { references[$0] } }
    private var title: String {
        if node.label == node.first("ref"), let title = reference?.title, !title.isEmpty { return title }
        return node.label.isEmpty ? node.content : node.label
    }
    private var fieldLabel: String { title.isEmpty ? "输入" : title }

    var body: some View {
        content
            .onAppear {
                input = node.kind == .tabs
                    ? (node.first("active", "value", "default") ?? selectableTabs.first?.key ?? "")
                    : (node.first("value", "default") ?? options.first ?? "")
                checked = ["true", "1"].contains(node.first("done") ?? "")
                position = min(sliderMaximum, max(sliderMinimum, number(node.first("value")) ?? sliderMinimum))
            }
    }

    @ViewBuilder
    private var content: some View {
        switch node.kind {
        case .card, .form, .mediaList, .keyValues, .grid, .sources, .tab, .checklist:
            VStack(alignment: .leading, spacing: 8) {
                heading
                if !node.content.isEmpty { Text(node.content) }
                children(node.children + dataItems)
                if node.kind == .sources {
                    let ids = (node.first("refs") ?? "").split(whereSeparator: { $0 == "|" || $0 == "," || $0.isWhitespace })
                    children(ids.prefix(100).map { NativeGenUINode(tag: "Cite", attributes: ["ref": String($0)]) })
                }
            }
        case .row, .actions:
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .top, spacing: 8) { children(node.children) }
                VStack(alignment: .leading, spacing: 8) { children(node.children) }
            }
        case .metric, .status, .keyValue:
            VStack(alignment: .leading, spacing: 3) {
                if !node.label.isEmpty { Text(node.label).font(.caption).foregroundStyle(.secondary) }
                Text(node.value.isEmpty ? node.subtitle : node.value)
                    .font(node.kind == .metric ? .title3.weight(.semibold) : .body)
                if !node.value.isEmpty, !node.subtitle.isEmpty { Text(node.subtitle).font(.footnote).foregroundStyle(.secondary) }
            }
            .accessibilityElement(children: .combine)
        case .text, .tableRow:
            Text(node.content.isEmpty ? node.value : node.content)
                .foregroundStyle(node.first("muted") == "true" ? .secondary : .primary)
                .textSelection(.enabled)
        case .table:
            table
        case .tabs:
            tabs
        case .chart:
            VStack(alignment: .leading, spacing: 8) {
                heading
                children(node.children)
                if node.children.isEmpty { children(dataItems) }
            }
        case .point:
            VStack(alignment: .leading, spacing: 3) {
                Text(node.label).font(.caption)
                Text(node.first("value", "y") ?? node.content).font(.body.monospacedDigit())
            }
        case .slider:
            Slider(value: $position, in: sliderMinimum...sliderMaximum, step: sliderStep) {
                Text(fieldLabel)
            }
            Text("\(fieldLabel) · \(position.formatted())\(node.first("unit") ?? "")").font(.caption)
        case .choice:
            if options.isEmpty {
                Text(node.summary)
            } else {
                Picker(fieldLabel, selection: $input) {
                    ForEach(options, id: \.self) { Text($0).tag($0) }
                }
                .pickerStyle(.menu)
            }
        case .item:
            Toggle(title, isOn: $checked)
        case .textInput, .numberInput:
            VStack(alignment: .leading, spacing: 4) {
                Text(fieldLabel).font(.caption)
                TextField(node.first("placeholder") ?? fieldLabel, text: $input)
                    .textFieldStyle(.roundedBorder)
                    #if os(iOS)
                    .keyboardType(node.kind == .numberInput ? .numbersAndPunctuation : .default)
                    #endif
            }
        case .fold:
            DisclosureGroup(title.isEmpty ? "详情" : title) {
                children(node.children)
            }
        case .conditional:
            if node.first("test") == "true" { children(node.children) }
        case .button:
            detailButton(title.isEmpty ? "查看操作" : title, icon: "arrow.up.right")
        case .media:
            if let bytes = NativeChatAPI.inlineImage(node.first("src", "thumb", "ref", "url")),
               let image = thumbnail(bytes) {
                Button { showImage(bytes) } label: {
                    VStack(alignment: .leading, spacing: 4) {
                        image.resizable().scaledToFit().frame(maxHeight: 220)
                        if !title.isEmpty { Text(title).font(.caption) }
                    }
                }
                .buttonStyle(.plain)
            } else {
                detailButton(title.isEmpty ? "查看媒体" : title, icon: "photo.on.rectangle")
            }
        case .artifact, .citation, .app, .tool, .detail:
            detailButton(title.isEmpty ? node.tag : title, icon: "doc.text")
            children(node.children)
        }
    }

    @ViewBuilder
    private var heading: some View {
        if !node.label.isEmpty { Text(node.label).font(.subheadline.weight(.semibold)) }
        if !node.subtitle.isEmpty { Text(node.subtitle).font(.footnote).foregroundStyle(.secondary) }
    }

    private var dataItems: [NativeGenUINode] {
        guard let raw = node.first("items", "data", "points"),
              let json = try? JSONSerialization.jsonObject(with: Data(raw.utf8)) else { return [] }
        let rows: [[String: Any]]
        if let list = json as? [[String: Any]] { rows = list }
        else if let map = json as? [String: Any] {
            rows = map.keys.sorted().map { ["label": $0, "value": map[$0] ?? ""] }
        } else { return [] }
        return rows.prefix(100).compactMap { row in
            var item = row
            item["type"] = node.kind == .chart ? "Point" : "DataItem"
            return NativeGenUINode(record: item)
        }
    }

    private var options: [String] {
        let raw = node.first("options") ?? ""
        let parsed = (try? JSONSerialization.jsonObject(with: Data(raw.utf8))) as? [String]
        var seen = Set<String>()
        let choices = parsed ?? raw.split(separator: "|").map { $0.trimmingCharacters(in: .whitespaces) }
        return choices.filter { !$0.isEmpty && seen.insert($0).inserted }
    }

    private func number(_ value: String?) -> Double? {
        guard let value, let parsed = Double(value), parsed.isFinite, abs(parsed) <= 1e12 else { return nil }
        return parsed
    }

    private var sliderMinimum: Double { number(node.first("min")) ?? 0 }
    private var sliderMaximum: Double { max(sliderMinimum + 0.001, number(node.first("max")) ?? 10) }
    private var sliderStep: Double { max(0.001, number(node.first("step")) ?? 1) }

    private var selectableTabs: [(key: String, title: String, panel: NativeGenUINode)] {
        let panels = node.children.filter { $0.tag.lowercased() == "tabpanel" }
        let tabs = node.children.filter { $0.tag.lowercased() == "tab" }
        return (tabs.isEmpty ? panels : tabs).enumerated().map { index, tab in
            let key = tab.first("id", "value", "name") ?? String(index)
            let panel = panels.first { $0.first("id", "value", "name") == key } ?? tab
            return (key, tab.label.isEmpty ? String(index + 1) : tab.label, panel)
        }
    }

    private var tabs: some View {
        let tabs = selectableTabs
        return VStack(alignment: .leading, spacing: 8) {
            heading
            if !tabs.isEmpty {
                Picker(fieldLabel, selection: $input) {
                    ForEach(tabs.indices, id: \.self) { index in
                        Text(tabs[index].title).tag(tabs[index].key)
                    }
                }
                .pickerStyle(.menu)
                if let selected = tabs.first(where: { $0.key == input }) ?? tabs.first {
                    children(selected.panel.children)
                    if !selected.panel.content.isEmpty { Text(selected.panel.content) }
                }
            }
        }
    }

    private var table: some View {
        let headings = cells(node.first("cols") ?? "")
        return VStack(alignment: .leading, spacing: 6) {
            heading
            ScrollView(.horizontal) {
                Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 8) {
                    if !headings.isEmpty {
                        GridRow { tableCells(headings).font(.caption.weight(.semibold)) }
                        Divider()
                    }
                    ForEach(Array(node.children.enumerated()), id: \.offset) { _, row in
                        GridRow { tableCells(cells(row.content)).font(.footnote) }
                    }
                }
                .padding(.vertical, 4)
            }
        }
    }

    private func cells(_ text: String) -> [String] {
        text.isEmpty ? [] : text.split(separator: "|", omittingEmptySubsequences: false)
            .prefix(24).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
    }

    private func tableCells(_ cells: [String]) -> some View {
        ForEach(Array(cells.enumerated()), id: \.offset) { _, value in
            Text(value).frame(minWidth: 56, maxWidth: 230, alignment: .leading)
        }
    }

    private func children(_ children: [NativeGenUINode]) -> some View {
        ForEach(Array(children.enumerated()), id: \.offset) { _, child in
            NativeGenUINodeView(node: child, references: references, accent: accent, showDetail: showDetail, showImage: showImage)
        }
    }

    private func detailButton(_ label: String, icon: String) -> some View {
        Button {
            let link = reference?.source ?? NativeGenUIReference.httpsURL(node.first("url", "source_url", "src", "ref", "preview_url"))
            let isImage = ["image", "image_url", "mediaitem"].contains(node.tag.lowercased())
            let image = reference?.image ?? (isImage ? NativeGenUIReference.httpsURL(node.first("thumb", "src", "url")) : nil)
            let command = node.first("copy", "turn")
            let text = ([node.summary, reference?.caption ?? "", command ?? ""].filter { !$0.isEmpty }).joined(separator: "\n")
            showDetail(.init(title: label, text: text, url: link, copyText: command, imageURL: image))
        } label: {
            Label(label, systemImage: icon).multilineTextAlignment(.leading)
        }
        .buttonStyle(.bordered)
    }

    private func thumbnail(_ data: Data) -> Image? {
        #if canImport(UIKit)
        return UIImage(data: data).map(Image.init(uiImage:))
        #elseif canImport(AppKit)
        return NSImage(data: data).map(Image.init(nsImage:))
        #endif
    }
}

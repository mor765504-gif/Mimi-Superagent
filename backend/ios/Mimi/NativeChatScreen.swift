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

/// Desktop-R2 aligned native iOS/iPadOS chat shell.
/// Preserves single-column touch ergonomics, safe areas, #485 Quiet Violet parity,
/// and UI-2 static-by-default Wanzi discipline while matching Desktop R2 surface depth,
/// grouped '+' tool sheet, layered settings cards, and four-layer sidebar hierarchy.
struct NativeChatScreen: View {
    @ObservedObject var store: NativeChatStore
    let onConnect: () -> Void
    let onWorkspace: () -> Void
    let onDevice: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.dynamicTypeSize) private var typeSize
    @FocusState private var composerFocused: Bool
    @FocusState private var searchFocused: Bool
    @AccessibilityFocusState private var accessibilityFocus: FocusTarget?
    @AppStorage("mimi.nativeChat.palette") private var palette = "purple"
    @AppStorage("mimi.nativeChat.displayMode") private var displayMode = "system"
    @NativeChatViewState private var moreVisible = false
    @NativeChatViewState private var settingsAction: SettingsAction?
    @NativeChatViewState private var addVisible = false
    @NativeChatViewState private var addAction: AddAction?
    @NativeChatViewState private var sidebarOpen = false
    @NativeChatViewState private var searchVisible = false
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
    private enum SettingsAction { case connection, workspace, device }
    private enum AddAction { case workspace, device, files, photos }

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
    private var filteredSessions: [MimiChatSession] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return term.isEmpty ? store.sessions : store.sessions.filter { $0.title.localizedCaseInsensitiveContains(term) }
    }

    var body: some View {
        GeometryReader { geometry in
            let isWide = geometry.size.width >= 680
            let boardInset: CGFloat = isWide ? 16 : 8
            let drawerWidth: CGFloat = min(isWide ? 320 : geometry.size.width * 0.84, 340)

            ZStack(alignment: .leading) {
                page.ignoresSafeArea()

                // Desktop-R2 Floating Board sitting on OLED canvas with calm hairline depth.
                VStack(spacing: 0) {
                    header
                    Divider().overlay(hairline)
                    conversation
                    composer
                }
                .background(
                    RoundedRectangle(cornerRadius: 26, style: .continuous)
                        .fill(boardSurface)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 26, style: .continuous)
                        .strokeBorder(hairline, lineWidth: 0.75)
                        .allowsHitTesting(false)
                )
                .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
                .shadow(color: .black.opacity(dark ? 0.45 : 0.08), radius: 14, y: 6)
                .padding(.horizontal, boardInset)
                .padding(.top, 4)
                .padding(.bottom, 6)
                .accessibilityHidden(sidebarOpen)
                .allowsHitTesting(!sidebarOpen)

                if sidebarOpen {
                    Color.black.opacity(dark ? 0.24 : 0.12)
                        .ignoresSafeArea()
                        .onTapGesture { closeSidebar() }
                        .transition(.opacity)
                        .zIndex(1)

                    sidebar
                        .padding(.trailing, (reduceTransparency || previewReduceTransparencyOverride) ? 0 : 34)
                        .frame(width: (reduceTransparency || previewReduceTransparencyOverride) ? drawerWidth : min(geometry.size.width, drawerWidth + 34), alignment: .leading)
                        .background {
                            sidebarGlassBackground(width: (reduceTransparency || previewReduceTransparencyOverride) ? drawerWidth : min(geometry.size.width, drawerWidth + 34))
                                .ignoresSafeArea(edges: .vertical)
                        }
                        .transition(.move(edge: .leading))
                        .zIndex(2)
                }
            }
            .foregroundStyle(ink)
            .background(page)
            .tint(dark ? .white : ink)
            .sheet(isPresented: $moreVisible, onDismiss: finishSettings) { settingsSheet }
            .sheet(isPresented: $addVisible, onDismiss: finishAddMenu) { addMenuSheet }
            .animation(motion, value: sidebarOpen)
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
            .sheet(isPresented: $filesVisible) { filePicker }
            .photosPicker(isPresented: $photosVisible, selection: $pickedPhoto, matching: .images)
            .onChange(of: pickedPhoto) { _, selection in loadPhoto(selection) }
            .sheet(item: $attachmentPreview) { item in QuickLookPreviewController(url: item.url) }
            .fullScreenCover(item: $presentedImage) { image in
                NativeChatImageViewer(data: image.data)
            }
            #else
            .sheet(item: $presentedImage) { image in
                NativeChatImageViewer(data: image.data).frame(minWidth: 350, minHeight: 400)
            }
            #endif
            #if os(macOS)
            .onExitCommand { closeSidebar() }
            #endif
        }
        .preferredColorScheme(preferredScheme)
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
                                title: "会话卡片与工坊",
                                badge: "资料库 · GenUI",
                                badgeColor: muted
                            ) {
                                leaveSettings(for: .workspace)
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
                        leaveAddMenu(for: .workspace)
                    }
                    Divider().overlay(hairline).padding(.leading, 48)
                    addMenuRow(assetName: "work", title: "能力与工坊", detail: "多 Agent 协同任务") {
                        leaveAddMenu(for: .workspace)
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
        case .workspace: onWorkspace()
        case .device: onDevice()
        case .files, .photos:
            #if os(iOS)
            pickerScope = store.attachmentScope
            if action == .files { filesVisible = true }
            else { photosVisible = true }
            #else
            onWorkspace()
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
            accessibilityFocus = sidebarOpen ? .sidebar : .menu
            return
        }
        closeSidebar()
        switch action {
        case .connection: onConnect()
        case .workspace: onWorkspace()
        case .device: onDevice()
        }
    }

    // MARK: - Desktop-R2 Calm Board Header

    private var header: some View {
        HStack(spacing: 12) {
            Button(action: openSidebar) {
                asset("menu", size: 20).frame(width: 38, height: 38)
            }
            .buttonStyle(.plain)
            .background { glass(Circle()) }
            .accessibilityLabel("打开侧边栏")
            .accessibilityFocused($accessibilityFocus, equals: .menu)

            VStack(alignment: .leading, spacing: 1) {
                Text("秘秘")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(ink)
                Button(action: onConnect) {
                    HStack(spacing: 5) {
                        Circle()
                            .fill(store.isConnected ? statusConnectedColor : statusIdleColor)
                            .frame(width: 6, height: 6)
                        Text(store.isConnected ? "会话已连接" : "尚未连接工作区")
                            .font(.caption2)
                            .foregroundStyle(muted)
                    }
                }
                .buttonStyle(.plain)
            }

            Spacer(minLength: 8)

            HStack(spacing: 2) {
                Button(action: createChat) {
                    asset("new", size: 19).frame(width: 38, height: 38)
                }
                .disabled(pendingSessionChange || store.isStreaming)
                .accessibilityLabel("新建对话")
                Button(action: openSettings) {
                    asset("more", size: 19).frame(width: 38, height: 38)
                }
                .accessibilityLabel("更多")
            }
            .buttonStyle(.plain)
            .background { glass(Capsule()) }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    // MARK: - Conversation & Desktop-R2 Refined Empty Home

    private var conversation: some View {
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
                    .padding(.horizontal, 18)
                    .padding(.top, 20)
                    .padding(.bottom, 22)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .coordinateSpace(name: "mimi-chat-scroll")
                .onPreferenceChange(NativeChatBottomPreference.self) { bottom in
                    followingTail = bottom <= geometry.size.height + 40
                }
                .scrollDismissesKeyboard(.interactively)
                .onAppear { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                // Follow a live answer only while the reader remains near the tail.
                .onChange(of: store.messages.count) { _ in
                    if followingTail || store.messages.last?.role == "user" {
                        withAnimation(motion) { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                    }
                }
                .onChange(of: store.messages.last?.text) { _ in
                    if followingTail { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                }
                .onChange(of: store.turnActivityOrder) { _ in
                    if followingTail {
                        withAnimation(motion) { proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom) }
                    }
                }
                .onChange(of: store.selectedID) { _ in
                    proxy.scrollTo(ScrollTarget.bottom, anchor: .bottom)
                }
                .onChange(of: composerFocused) { focused in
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
                quickEntryCard(assetName: "work", title: "工坊任务", subtitle: "实时追踪与派工", action: onWorkspace)
                quickEntryCard(assetName: "file", title: "资料库原件", subtitle: "PDF 与研究文献", action: onWorkspace)
                quickEntryCard(assetName: "grid", title: "能力中心", subtitle: "MCP · Skills 工具", action: onWorkspace)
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

    // MARK: - Desktop-R2 Composer Pill (Only '+' left, Send/Stop right)

    private var composer: some View {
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
                    Button("引导 (Steer)") { Task { await store.steerActiveRun() } }
                        .disabled(!store.canSteer)
                    Button("排入下一条 (Queue)") { Task { await store.enqueueMessage() } }
                        .disabled(!canSend)
                }
                .font(.footnote.weight(.medium))
                .buttonStyle(.bordered)
                .tint(accent)
                .frame(maxWidth: .infinity, alignment: .trailing)
            } else if store.isStreaming, !store.pendingAttachments.isEmpty {
                Button("排入下一条 (Queue)") { Task { await store.enqueueMessage() } }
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
            .background(inputSurface, in: RoundedRectangle(cornerRadius: 24, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 24, style: .continuous)
                    .strokeBorder(hairline, lineWidth: 0.75)
                    .allowsHitTesting(false)
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 6)
        .padding(.bottom, 12)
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

    // MARK: - Desktop-R2 Sidebar Drawer (对话/工坊/更多 stacked left-aligned, 最近对话 below, bottom 新建/搜索/设置 in original positions)

    private var sidebar: some View {
        VStack(spacing: 0) {
            // Header
            HStack(spacing: 10) {
                Text("Mimi")
                    .font(.headline.weight(.semibold))
                    .foregroundStyle(ink)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Button(action: closeSidebar) {
                    asset("close", size: 18).frame(width: 36, height: 36)
                }
                .buttonStyle(.plain)
                .background { glass(Circle()) }
                .accessibilityLabel("关闭侧边栏")
                .accessibilityFocused($accessibilityFocus, equals: .sidebar)
            }
            .padding(.horizontal, 18)
            .padding(.top, 14)
            .padding(.bottom, 10)

            // Primary navigation: 对话 / 工坊 / 更多 stacked top-to-bottom, each full row, icon + text left-aligned.
            VStack(spacing: 4) {
                sidebarNavRow("对话", icon: "chat", active: true, action: closeSidebar)
                sidebarNavRow("工坊", icon: "work", active: false) {
                    closeSidebar()
                    onWorkspace()
                }
                sidebarNavRow("更多", icon: "more", active: false, action: openSettings)
            }
            .padding(.horizontal, 12)
            .padding(.bottom, 10)

            if searchVisible {
                TextField("搜索会话", text: $query)
                    .textFieldStyle(.plain)
                    .font(.subheadline)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 9)
                    .background(cardSurface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .strokeBorder(hairline, lineWidth: 0.75)
                    )
                    .padding(.horizontal, 16)
                    .padding(.bottom, 10)
                    .focused($searchFocused)
                    .accessibilityLabel("搜索会话")
            }

            sidebarFadingDivider

            // Recent conversations directly below the three stacked items.
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    Text("最近对话")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(muted)
                        .padding(.horizontal, 10)
                        .padding(.top, 12)
                        .padding(.bottom, 6)
                        .accessibilityAddTraits(.isHeader)

                    if filteredSessions.isEmpty {
                        Text(query.isEmpty ? "还没有对话" : "没有匹配的会话")
                            .font(.subheadline)
                            .foregroundStyle(muted)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 8)
                    } else {
                        ForEach(filteredSessions) { session in
                            Button {
                                chooseSession(session.id)
                            } label: {
                                Text(session.title.isEmpty ? "新对话" : session.title)
                                    .font(.subheadline)
                                    .foregroundStyle(ink)
                                    .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                                    .frame(maxWidth: .infinity, minHeight: 42, alignment: .leading)
                                    .padding(.horizontal, 10)
                                    .background(
                                        store.selectedID == session.id
                                            ? (dark ? Color.white.opacity(0.06) : Color.black.opacity(0.05))
                                            : .clear,
                                        in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                                    )
                            }
                            .buttonStyle(.plain)
                            .disabled(pendingSessionChange || store.isStreaming)
                            .accessibilityAddTraits(store.selectedID == session.id ? [.isSelected] : [])
                        }
                    }
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 12)
            }
            .scrollDismissesKeyboard(.interactively)

            sidebarFadingDivider

            // Bottom bar: 新建 / 搜索 / 设置 preserved in original positions (#485 Quiet Violet solid CTA).
            HStack {
                Button(action: createChat) {
                    HStack(spacing: 8) {
                        asset("new", size: 18, color: .white)
                        Text("新建").font(.subheadline.weight(.semibold))
                    }
                    .padding(.horizontal, 16)
                    .frame(minHeight: 44)
                    .foregroundStyle(.white)
                    .background(accentSolid, in: Capsule())
                }
                .disabled(pendingSessionChange || store.isStreaming)
                .accessibilityLabel("新建对话")

                Spacer(minLength: 12)

                HStack(spacing: 0) {
                    Button {
                        searchVisible.toggle()
                        if !searchVisible { query = "" }
                        searchFocused = searchVisible
                    } label: {
                        asset("search", size: 19).frame(width: 48, height: 44)
                    }
                    .accessibilityLabel(searchVisible ? "关闭搜索" : "搜索会话")

                    Button(action: openSettings) {
                        asset("settings", size: 19).frame(width: 48, height: 44)
                    }
                    .accessibilityLabel("设置")
                }
                .background { glass(Capsule()) }
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
        }
        .accessibilityAction(.escape) { closeSidebar() }
    }

    private func sidebarNavRow(_ title: String, icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                asset(icon, size: 20)
                    .frame(width: 24, height: 24, alignment: .leading)
                Text(title)
                    .font(.body.weight(active ? .semibold : .regular))
                    .foregroundStyle(ink)
                Spacer()
            }
            .padding(.horizontal, 12)
            .frame(maxWidth: .infinity, minHeight: 46, alignment: .leading)
            .background(
                active ? (dark ? Color.white.opacity(0.06) : Color.black.opacity(0.05)) : Color.clear,
                in: RoundedRectangle(cornerRadius: 12, style: .continuous)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? [.isSelected] : [])
    }

    private var sidebarFadingDivider: some View {
        LinearGradient(
            gradient: Gradient(stops: [
                .init(color: hairline, location: 0.0),
                .init(color: hairline, location: 0.72),
                .init(color: .clear, location: 1.0),
            ]),
            startPoint: .leading,
            endPoint: .trailing
        )
        .frame(height: 0.75)
        .padding(.leading, 16)
    }

    /// Single-layer gradient glass drawer backdrop (no hard border, no heavy shadow).
    /// - iOS 26 SDK: native `.glassEffect(.regular, in: Rectangle())`
    /// - Xcode 16.4 / iOS 18.6 compatibility build: single `.regularMaterial`
    /// - Reduce Transparency: solid `boardSurface` fallback.
    /// - Gradient stops:
    ///   Dark #0D1016 at 0/55/85/100% -> 72/54/26/0%
    ///   Light #FCFDFE at 0/55/85/100% -> 80/62/30/0%
    /// - Mask fades ONLY the background's rightmost 44pt; sidebar text & icons stay 100% opaque.
    @ViewBuilder
    private func sidebarGlassBackground(width: CGFloat) -> some View {
        let effectiveReduceTransparency = reduceTransparency || previewReduceTransparencyOverride
        if effectiveReduceTransparency {
            Rectangle().fill(boardSurface)
        } else {
            let safeWidth = max(width, 45)
            let fadeStart = max(0, min(1, (safeWidth - 44) / safeWidth))
            let tintStops: [Gradient.Stop] = dark
                ? [
                    .init(color: boardSurface.opacity(0.72), location: 0.00),
                    .init(color: boardSurface.opacity(0.54), location: 0.55),
                    .init(color: boardSurface.opacity(0.26), location: 0.85),
                    .init(color: boardSurface.opacity(0.00), location: 1.00),
                ]
                : [
                    .init(color: boardSurface.opacity(0.80), location: 0.00),
                    .init(color: boardSurface.opacity(0.62), location: 0.55),
                    .init(color: boardSurface.opacity(0.30), location: 0.85),
                    .init(color: boardSurface.opacity(0.00), location: 1.00),
                ]

            ZStack {
                sidebarBaseMaterialLayer
                LinearGradient(gradient: Gradient(stops: tintStops), startPoint: .leading, endPoint: .trailing)
            }
            .mask(
                LinearGradient(
                    gradient: Gradient(stops: [
                        .init(color: .black, location: 0.0),
                        .init(color: .black, location: fadeStart),
                        .init(color: .clear, location: 1.0),
                    ]),
                    startPoint: .leading,
                    endPoint: .trailing
                )
            )
        }
    }

    @ViewBuilder
    private var sidebarBaseMaterialLayer: some View {
        #if compiler(>=6.2)
        if #available(iOS 26.0, macOS 26.0, *) {
            Rectangle()
                .fill(.clear)
                .glassEffect(.regular, in: Rectangle())
        } else {
            Rectangle().fill(.regularMaterial)
        }
        #else
        // Xcode 16.4 / iOS 18.6 compatibility layer (explicitly NOT iOS 26 Liquid Glass).
        Rectangle().fill(.regularMaterial)
        #endif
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

    private func glass<S: Shape>(_ shape: S) -> some View {
        ZStack {
            if reduceTransparency { shape.fill(cardSurface) }
            else { shape.fill(.ultraThinMaterial).overlay(shape.fill(cardSurface.opacity(0.6))) }
            shape.stroke(hairline, lineWidth: 0.75)
        }
        .shadow(color: .black.opacity(dark ? 0.25 : 0.08), radius: 5, y: 2)
    }

    private func openSidebar() {
        composerFocused = false
        sidebarOpen = true
        accessibilityFocus = .sidebar
    }

    private func closeSidebar() {
        searchFocused = false
        sidebarOpen = false
        accessibilityFocus = .menu
    }

    private func createChat() {
        guard !pendingSessionChange, !store.isStreaming else { return }
        guard store.isConnected else { onConnect(); return }
        pendingSessionChange = true
        Task { @MainActor in
            await store.newChat()
            pendingSessionChange = false
            closeSidebar()
        }
    }

    private func chooseSession(_ id: String) {
        guard !pendingSessionChange, !store.isStreaming else { return }
        pendingSessionChange = true
        Task { @MainActor in
            await store.select(id)
            pendingSessionChange = false
            closeSidebar()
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

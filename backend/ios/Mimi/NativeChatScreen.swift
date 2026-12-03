import SwiftUI
#if canImport(UIKit)
import UIKit
import SFSafeSymbols
#elseif canImport(AppKit)
import AppKit
#endif

// Name the property-wrapper type explicitly to avoid the SDK State macro overload.
private typealias NativeChatViewState<Value> = SwiftUI.State<Value>

private struct NativeChatBottomPreference: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = nextValue() }
}

/// Layout A from the selected mobile reference. The store owns all conversation data.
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
    @NativeChatViewState private var sidebarOpen = false
    @NativeChatViewState private var searchVisible = false
    @NativeChatViewState private var query = ""
    @NativeChatViewState private var pendingSessionChange = false
    @NativeChatViewState private var followingTail = true
    @NativeChatViewState private var presentedImage: NativeChatPresentedImage?
    @ScaledMetric(relativeTo: .body) private var iconSize = 24

    private enum FocusTarget: Hashable { case menu, sidebar, composer }
    private enum ScrollTarget: Hashable { case bottom }
    private enum SettingsAction { case connection, workspace, device }

    private var preferredScheme: ColorScheme? {
        switch displayMode {
        case "light": return .light
        case "dark": return .dark
        default: return nil
        }
    }
    private var dark: Bool { (preferredScheme ?? colorScheme) == .dark }
    private var page: Color { dark ? .black : .white }
    private var ink: Color { dark ? .white : Color(red: 32/255, green: 36/255, blue: 44/255) }
    private var muted: Color { dark ? Color(white: 164/255) : Color(red: 96/255, green: 107/255, blue: 120/255) }
    private var surface: Color { dark ? Color(white: 28/255) : Color(red: 240/255, green: 243/255, blue: 245/255) }
    private var inputSurface: Color { dark ? Color(white: 41/255) : Color(red: 232/255, green: 237/255, blue: 241/255) }
    private var accentSolid: Color { palette == "blue"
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
            return dark ? Color(red: 27/255, green: 39/255, blue: 75/255)
                : Color(red: 229/255, green: 234/255, blue: 252/255)
        }
        return dark ? Color(red: 69/255, green: 27/255, blue: 75/255)
            : Color(red: 238/255, green: 229/255, blue: 239/255)
    }
    private var motion: Animation? { reduceMotion ? nil : .easeInOut(duration: 0.24) }
    private var canSend: Bool {
        store.isConnected && !pendingSessionChange && !store.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    private var filteredSessions: [MimiChatSession] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return term.isEmpty ? store.sessions : store.sessions.filter { $0.title.localizedCaseInsensitiveContains(term) }
    }

    var body: some View {
        GeometryReader { geometry in
            ZStack(alignment: .leading) {
                page.ignoresSafeArea()
                conversation
                    .safeAreaInset(edge: .top, spacing: 0) { header }
                    .safeAreaInset(edge: .bottom, spacing: 0) { composer }
                    .accessibilityHidden(sidebarOpen)
                    .allowsHitTesting(!sidebarOpen)
                if sidebarOpen {
                    sidebar
                        .frame(width: geometry.size.width)
                        .background(page.ignoresSafeArea())
                        .transition(.move(edge: .leading).combined(with: .opacity))
                        .zIndex(1)
                }
            }
            .foregroundStyle(ink)
            .background(page)
            .tint(dark ? .white : ink)
            .sheet(isPresented: $moreVisible, onDismiss: finishSettings) { settingsSheet }
            .animation(motion, value: sidebarOpen)
            .onChange(of: store.isConnected) { connected in
                if !connected { presentedImage = nil }
            }
            .onChange(of: store.selectedID) { _ in presentedImage = nil }
            #if os(iOS)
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

    private var settingsSheet: some View {
        NavigationStack {
            Form {
                Section("外观") {
                    Picker("主题颜色", selection: $palette) {
                        Text("紫色").tag("purple")
                        Text("蓝色").tag("blue")
                    }
                    .pickerStyle(.segmented)
                    Picker("显示模式", selection: $displayMode) {
                        Text("跟随系统").tag("system")
                        Text("浅色").tag("light")
                        Text("深色").tag("dark")
                    }
                    .pickerStyle(.segmented)
                }
                Section("工作区与设备") {
                    Button {
                        leaveSettings(for: .connection)
                    } label: {
                        Text("连接工作区").foregroundStyle(ink)
                    }
                    Button {
                        leaveSettings(for: .workspace)
                    } label: {
                        Text("会话卡片与工坊").foregroundStyle(ink)
                    }
                    Button {
                        leaveSettings(for: .device)
                    } label: {
                        #if os(iOS)
                        Label("选择执行设备", systemSymbol: AppleDevicePresentation.symbol)
                            .foregroundStyle(ink)
                        #else
                        Text("选择执行设备").foregroundStyle(ink)
                        #endif
                    }
                }
            }
            .navigationTitle("设置与更多")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { moreVisible = false }
                        .foregroundStyle(accent)
                }
            }
        }
        .tint(dark ? .white : ink)
        .accessibilityAction(.escape) { moreVisible = false }
        .preferredColorScheme(preferredScheme)
        #if os(macOS)
        .frame(minWidth: 420, minHeight: 360)
        #endif
    }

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

    private var header: some View {
        HStack {
            Button(action: openSidebar) {
                asset("menu").frame(width: 44, height: 44)
            }
            .buttonStyle(.plain)
            .background { glass(Circle()) }
            .accessibilityLabel("打开侧边栏")
            .accessibilityFocused($accessibilityFocus, equals: .menu)
            Spacer(minLength: 16)
            HStack(spacing: 0) {
                Button(action: createChat) {
                    asset("new").frame(width: 44, height: 44)
                }
                .disabled(pendingSessionChange || store.isStreaming)
                .accessibilityLabel("新建对话")
                Button(action: openSettings) {
                    asset("more").frame(width: 44, height: 44)
                }
                .accessibilityLabel("更多")
            }
            .buttonStyle(.plain)
            .background { glass(Capsule()) }
        }
        .padding(.horizontal, 16)
        .padding(.bottom, 12)
        .background(page.opacity(0.96))
    }

    private var conversation: some View {
        ScrollViewReader { proxy in
            GeometryReader { geometry in
                let messages = visibleMessages
                let inlineCards = inlineActivityCards(for: messages)
                ScrollView {
                    VStack(alignment: .leading, spacing: 24) {
                        if messages.isEmpty && store.turnActivityOrder.isEmpty {
                            Text("今天想做什么？")
                                .font(.title3.weight(.semibold))
                                .multilineTextAlignment(.center)
                                .frame(maxWidth: .infinity, minHeight: max(0, geometry.size.height - 52))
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
                    .padding(.horizontal, 20)
                    .padding(.top, 24)
                    .padding(.bottom, 26)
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

    private var visibleMessages: [MimiChatMessage] {
        store.messages.filter { $0.imageData != nil || (!$0.text.isEmpty && $0.role != "tool") }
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
        return HStack(alignment: .top, spacing: 0) {
            if isUser { Spacer(minLength: 32) }
            VStack(alignment: .leading, spacing: 10) {
                if let data = message.imageData {
                    messageImage(data)
                }
                if !message.text.isEmpty {
                    renderedMessageText(message.text, isUser: isUser)
                        .font(.body)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: isUser ? nil : .infinity, alignment: .leading)
                }
            }
            .padding(isUser ? EdgeInsets(top: 12, leading: 14, bottom: 12, trailing: 14) : EdgeInsets())
            .background {
                if isUser { RoundedRectangle(cornerRadius: 26, style: .continuous).fill(bubble) }
            }
            .accessibilityElement(children: .contain)
            .accessibilityLabel(isUser ? "你" : "秘秘")
        }
        .frame(maxWidth: .infinity, alignment: isUser ? .trailing : .leading)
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

    private var composer: some View {
        VStack(spacing: 10) {
            if let error = store.errorText, !error.isEmpty {
                Text(error)
                    .font(.footnote)
                    .foregroundStyle(ink)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(surface, in: RoundedRectangle(cornerRadius: 12))
            }
            if !store.isConnected {
                Button(action: onConnect) {
                    Text("连接工作区以开始对话")
                        .font(.footnote)
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
                .buttonStyle(.plain)
                .foregroundStyle(muted)
            }
            HStack(alignment: .bottom, spacing: 0) {
                Button { addVisible = true } label: {
                    asset("plus").frame(width: 44, height: 46)
                }
                .accessibilityLabel("添加附件与能力")
                .confirmationDialog("添加附件与能力", isPresented: $addVisible) {
                    Button("照片与文件", action: onWorkspace)
                    Button("能力与工坊", action: onWorkspace)
                    Button("选择执行设备", action: onDevice)
                }
                TextField("交给秘秘", text: $store.draft, axis: .vertical)
                    .font(.body)
                    .lineLimit(1...5)
                    .textFieldStyle(.plain)
                    .multilineTextAlignment(store.draft.isEmpty && !composerFocused ? .center : .leading)
                    .disabled(pendingSessionChange)
                    .focused($composerFocused)
                    .accessibilityLabel("消息")
                    .accessibilityFocused($accessibilityFocus, equals: .composer)
                    .padding(.vertical, 10)
                Button(action: sendOrStop) {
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
                    .frame(width: 44, height: 46)
                    .contentShape(Rectangle())
                }
                .disabled(!store.isStreaming && !canSend)
                .opacity(store.isStreaming || canSend ? 1 : 0.45)
                .accessibilityLabel(store.isStreaming ? "停止回复" : "发送消息")
                .keyboardShortcut(.return, modifiers: .command)
            }
            .buttonStyle(.plain)
            .background(inputSurface, in: RoundedRectangle(cornerRadius: 24, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 24, style: .continuous)
                    .strokeBorder(ink.opacity(0.1), lineWidth: 0.5)
                    .allowsHitTesting(false)
            }
        }
        .padding(.horizontal, 20)
        .padding(.top, 8)
        .padding(.bottom, 12)
        .background(page)
    }

    private var sidebar: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Mimi").font(.body.weight(.semibold)).accessibilityAddTraits(.isHeader)
                Spacer()
                Button(action: closeSidebar) { asset("close").frame(width: 44, height: 44) }
                    .buttonStyle(.plain)
                    .background { glass(Circle()) }
                    .accessibilityLabel("关闭侧边栏")
                    .accessibilityFocused($accessibilityFocus, equals: .sidebar)
            }
            .padding(.leading, 26)
            .padding(.trailing, 16)
            .padding(.bottom, 8)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 2) { destinations }
                VStack(alignment: .leading, spacing: 2) { destinations }
            }
            .padding(.horizontal, 12)
            .padding(.bottom, 8)
            if searchVisible {
                TextField("搜索会话", text: $query)
                    .textFieldStyle(.plain)
                    .font(.body)
                    .padding(12)
                    .background(surface, in: RoundedRectangle(cornerRadius: 22))
                    .padding(.horizontal, 26)
                    .padding(.bottom, 8)
                    .focused($searchFocused)
                    .accessibilityLabel("搜索会话")
            }
            GeometryReader { historyGeometry in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        Text("最近对话").font(.subheadline.weight(.medium)).foregroundStyle(muted)
                            .padding(.horizontal, 10).padding(.top, 12).padding(.bottom, 5)
                            .accessibilityAddTraits(.isHeader)
                        if filteredSessions.isEmpty {
                            Text(query.isEmpty ? "还没有对话" : "没有匹配的会话")
                                .font(.body).foregroundStyle(muted).padding(10)
                        }
                        ForEach(filteredSessions) { session in
                            Button {
                                chooseSession(session.id)
                            } label: {
                                Text(session.title.isEmpty ? "新对话" : session.title)
                                    .font(.body)
                                    .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                                    .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                                    .padding(.horizontal, 10)
                                    .background(store.selectedID == session.id ? ink.opacity(dark ? 0.09 : 0.06) : .clear,
                                                in: RoundedRectangle(cornerRadius: 22))
                            }
                            .buttonStyle(.plain)
                            .disabled(pendingSessionChange || store.isStreaming)
                            .accessibilityAddTraits(store.selectedID == session.id ? [.isSelected] : [])
                        }
                    }
                    .frame(width: historyGeometry.size.width * 0.78, alignment: .leading)
                    .padding(.leading, 16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .scrollDismissesKeyboard(.interactively)
            }
            HStack {
                Button(action: createChat) {
                    HStack(spacing: 8) {
                        asset("new", color: .white)
                        Text("新建").font(.body)
                    }
                    .padding(.horizontal, 16).frame(minHeight: 48)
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
                    } label: { asset("search").frame(width: 54, height: 48) }
                    .accessibilityLabel(searchVisible ? "关闭搜索" : "搜索会话")
                    Button(action: openSettings) { asset("settings").frame(width: 54, height: 48) }
                        .accessibilityLabel("设置")
                }
                .background { glass(Capsule()) }
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 26)
            .padding(.top, 10)
            .padding(.bottom, 4)
        }
        .accessibilityAction(.escape) { closeSidebar() }
    }

    @ViewBuilder private var destinations: some View {
        destination("对话", icon: "chat", action: closeSidebar)
        destination("工坊", icon: "work", action: onWorkspace)
        destination("更多", icon: "more", action: openSettings)
    }

    private func destination(_ title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                asset(icon, size: 32)
                Text(title).font(.title3.weight(.medium)).fixedSize(horizontal: true, vertical: false)
            }
            .frame(maxWidth: .infinity, minHeight: 56)
            .padding(.horizontal, 4)
            .background(icon == "chat" ? inputSurface : .clear, in: Capsule())
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(icon == "chat" ? [.isSelected] : [])
    }

    private func asset(_ name: String, size: CGFloat? = nil, color: Color? = nil) -> some View {
        nativeChatAssetImage("Mimi-\(name)")
            .renderingMode(.template)
            .resizable()
            .scaledToFit()
            .frame(width: size ?? min(iconSize, 32), height: size ?? min(iconSize, 32))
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
            if reduceTransparency { shape.fill(inputSurface) }
            else { shape.fill(.ultraThinMaterial).overlay(shape.fill(inputSurface.opacity(0.55))) }
            shape.stroke(ink.opacity(0.1), lineWidth: 0.5)
        }
        .shadow(color: .black.opacity(dark ? 0.28 : 0.12), radius: 7, y: 4)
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

    private func sendOrStop() {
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

import SwiftUI
import UIKit
import UserNotifications

typealias MimiViewState<Value> = SwiftUI.State<Value>

@MainActor
final class MimiAppDelegate: NSObject, UIApplicationDelegate {
    private(set) var apnsDeviceToken: Data?

    func registerForPushIfAuthorized() {
        Task {
            let settings = await UNUserNotificationCenter.current().notificationSettings()
            switch settings.authorizationStatus {
            case .authorized, .provisional, .ephemeral:
                UIApplication.shared.registerForRemoteNotifications()
            default:
                break
            }
        }
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        apnsDeviceToken = deviceToken
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        apnsDeviceToken = nil
    }
}

@main
struct MimiApp: App {
    @UIApplicationDelegateAdaptor(MimiAppDelegate.self) private var appDelegate
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var session = SessionManager(channel: "appstore")
    @StateObject private var notifications = NotificationManager()

    var body: some Scene {
        WindowGroup {
            MimiRootView(
                session: session, notifications: notifications,
                registerForPush: appDelegate.registerForPushIfAuthorized
            )
            .onChange(of: scenePhase, initial: true) {
                if scenePhase == .active { appDelegate.registerForPushIfAuthorized() }
            }
        }
    }
}

private enum ChatSheet: String, Identifiable {
    case connection, device
    var id: Self { self }
}

private struct ChatConnection: Equatable {
    let url: URL?
    let token: String?
}

struct MimiRootView: View {
    @Environment(\.scenePhase) private var scenePhase
    @ObservedObject var session: SessionManager
    @ObservedObject var notifications: NotificationManager
    let registerForPush: () -> Void
    @StateObject private var chat = NativeChatStore()
    @StateObject private var paymentHandoff = PaymentHandoffBridge(
        expectedReturnBaseURL: Bundle.main.object(forInfoDictionaryKey: "MimiAssociatedDomain")
            .flatMap { ($0 as? String).flatMap { URL(string: "https://" + $0) } }
    )
    @MimiViewState private var paymentMessage: String?
    @MimiViewState private var sheet: ChatSheet?
    @MimiViewState private var activeWorkspace: MimiWorkspaceDestination?
    @MimiViewState private var sharePayload: [Any]?
    @MimiViewState private var pendingLink: URL?
    @MimiViewState private var didLeaveActive = false

    var body: some View {
        NativeChatScreen(
            store: chat,
            activeWorkspace: $activeWorkspace,
            connectionHost: session.remoteBaseURL?.host,
            accountName: session.boundPrincipal,
            onConnect: { sheet = .connection },
            onDevice: { sheet = session.isAuthenticated ? .device : .connection }
        ) { destination, isInline, isSidebarVisible, onToggleSidebar, onClose in
            MimiWorkspaceSurfaceView(
                session: session,
                notifications: notifications,
                sharePayload: $sharePayload,
                pendingDeepLinkURL: pendingLink,
                conversationID: pendingLink == nil ? chat.selectedID : nil,
                workspaceDestination: destination,
                isInline: isInline,
                isSidebarVisible: isSidebarVisible,
                paymentHandoffBridge: paymentHandoff,
                registerForPush: registerForPush,
                onPaymentReturn: { url in
                    handlePaymentReturn { try paymentHandoff.consumePendingReturn(url, session: session) }
                },
                onToggleSidebar: onToggleSidebar,
                onClose: onClose
            )
        }
        .task(id: ChatConnection(url: session.remoteBaseURL, token: session.sessionToken)) {
            await chat.connect(baseURL: session.remoteBaseURL, token: session.sessionToken)
        }
        .onChange(of: activeWorkspace) { _, destination in
            if destination == nil {
                pendingLink = nil
                if session.isAuthenticated {
                    Task { await chat.connect(baseURL: session.remoteBaseURL, token: session.sessionToken) }
                }
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active {
                didLeaveActive = true
            } else if didLeaveActive, session.isAuthenticated {
                didLeaveActive = false
                Task { await chat.refresh() }
            }
        }
        .onOpenURL { url in
            if url.scheme?.lowercased() == "https" {
                handlePaymentReturn(showInvalidLink: false) {
                    try paymentHandoff.consumePendingReturn(url, session: session)
                }
                return
            }
            if PaymentHandoffBridge.isCustomReturnURL(url) {
                handlePaymentReturn { try paymentHandoff.consumePendingReturn(url, session: session) }
                return
            }
            guard url.scheme?.lowercased() == "mimi" else { return }
            pendingLink = url
            activeWorkspace = MimiWorkspaceDestination.from(deepLink: url)
        }
        .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
            handlePaymentReturn(showInvalidLink: false) {
                try paymentHandoff.handleUniversalLinkActivity(activity, session: session)
            }
        }
        .alert("支付交接", isPresented: Binding(
            get: { paymentMessage != nil }, set: { if !$0 { paymentMessage = nil } }
        )) {
            Button("确定") { paymentMessage = nil }
        } message: {
            Text(paymentMessage ?? "")
        }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("com.mimi.ios.appIntentPrompt"))) { note in
            guard let prompt = note.userInfo?["prompt"] as? String else { return }
            let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return }
            activeWorkspace = nil
            chat.draft = trimmed
            if chat.isConnected {
                Task { await chat.sendFromComposer() }
            }
        }
        .sheet(item: $sheet, onDismiss: {
            if session.isAuthenticated {
                Task { await chat.connect(baseURL: session.remoteBaseURL, token: session.sessionToken) }
            }
        }) { selected in
            switch selected {
            case .connection:
                ConnectionSheetView(session: session)
            case .device:
                ExecutionDeviceSheet(session: session, conversationID: chat.selectedID)
            }
        }
    }

    private func handlePaymentReturn(
        showInvalidLink: Bool = true,
        resolve: () throws -> PaymentHandoffReturnEvent
    ) {
        guard let baseURL = session.remoteBaseURL, let token = session.sessionToken else { return }
        do {
            let event = try resolve()
            Task {
                do {
                    _ = try await paymentHandoff.submitReturnToHost(baseURL: baseURL, sessionToken: token, event: event)
                    try paymentHandoff.acknowledgeReturn(event)
                    paymentMessage = "已返回，等待商家核验订单。"
                } catch {
                    paymentMessage = "暂无法确认工作区已收到支付返回。请在商家页面查询订单状态。"
                }
            }
        } catch PaymentHandoffBridgeError.nonceReplayDetected {
            return
        } catch {
            if showInvalidLink { paymentMessage = "无法验证此支付返回。请在商家页面查询订单状态。" }
        }
    }
}

/// Seamless Web Workspace container with zero duplicate native `NavigationStack` chrome.
/// Renders full-screen on iPhone (with interactive left-edge swipe-back + subtle floating pill)
/// and inline inside the floating right pane on iPad.
private struct MimiWorkspaceSurfaceView: View {
    @ObservedObject var session: SessionManager
    @ObservedObject var notifications: NotificationManager
    @Binding var sharePayload: [Any]?
    let pendingDeepLinkURL: URL?
    let conversationID: String?
    let workspaceDestination: MimiWorkspaceDestination
    let isInline: Bool
    let isSidebarVisible: Bool
    @ObservedObject var paymentHandoffBridge: PaymentHandoffBridge
    let registerForPush: () -> Void
    let onPaymentReturn: (URL) -> Void
    let onToggleSidebar: () -> Void
    let onClose: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @MimiViewState private var edgeSwipeOffset: CGFloat = 0

    private var dark: Bool { colorScheme == .dark }
    private var pillBackground: Color {
        dark ? Color(red: 23/255, green: 26/255, blue: 33/255) : Color(red: 248/255, green: 250/255, blue: 252/255)
    }
    private var pillBorder: Color {
        dark ? Color.white.opacity(0.12) : Color.black.opacity(0.10)
    }

    var body: some View {
        ZStack(alignment: .top) {
            MimiWebView(
                session: session,
                notifications: notifications,
                sharePayload: $sharePayload,
                pendingDeepLinkURL: pendingDeepLinkURL,
                conversationID: conversationID,
                workspaceDestination: workspaceDestination,
                paymentHandoffBridge: paymentHandoffBridge,
                registerForPush: registerForPush,
                onPaymentReturn: onPaymentReturn,
                onCloseWorkspace: onClose
            )
            .ignoresSafeArea(.container, edges: isInline ? [] : .all)

            // Subtle floating pill placed in the empty top-center gap of the WebView's header (zero double topbar).
            floatingControlPill
                .padding(.top, isInline ? 10 : 8)

            // Interactive left-edge swipe-back gesture on iPhone full-screen cover.
            if !isInline {
                HStack(spacing: 0) {
                    Color.clear
                        .frame(width: 20)
                        .padding(.top, 64)
                        .contentShape(Rectangle())
                        .gesture(
                            DragGesture(minimumDistance: 18, coordinateSpace: .global)
                                .onChanged { value in
                                    guard value.translation.width > 0,
                                          abs(value.translation.width) > abs(value.translation.height) * 1.25 else { return }
                                    edgeSwipeOffset = min(value.translation.width, 160)
                                }
                                .onEnded { value in
                                    let shouldDismiss = value.translation.width > 76 || value.predictedEndTranslation.width > 120
                                    edgeSwipeOffset = 0
                                    if shouldDismiss { onClose() }
                                }
                        )
                    Spacer()
                }
            }
        }
        .offset(x: isInline ? 0 : edgeSwipeOffset * 0.35)
        .sheet(isPresented: Binding(
            get: { sharePayload != nil },
            set: { if !$0 { sharePayload = nil } }
        )) {
            if let items = sharePayload { ShareSheet(activityItems: items) }
        }
    }

    private var floatingControlPill: some View {
        HStack(spacing: 0) {
            if isInline && !isSidebarVisible {
                Button(action: onToggleSidebar) {
                    Image(systemName: "sidebar.left")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(.primary)
                        .padding(.horizontal, 10)
                        .frame(height: 32)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("展开侧边栏")

                Rectangle()
                    .fill(pillBorder)
                    .frame(width: 0.75, height: 14)
            }

            Button(action: onClose) {
                HStack(spacing: 4) {
                    Image(systemName: "chevron.left")
                        .font(.system(size: 11, weight: .semibold))
                    Text("秘秘")
                        .font(.caption.weight(.semibold))
                }
                .foregroundStyle(.primary)
                .padding(.horizontal, 12)
                .frame(height: 32)
                .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("返回秘秘对话")
        }
        .background {
            if reduceTransparency {
                Capsule().fill(pillBackground)
            } else {
                Capsule()
                    .fill(.ultraThinMaterial)
                    .overlay(Capsule().fill(pillBackground.opacity(0.55)))
            }
        }
        .overlay(Capsule().strokeBorder(pillBorder, lineWidth: 0.75))
        .shadow(color: .black.opacity(dark ? 0.32 : 0.08), radius: 6, y: 2)
    }
}

struct ConnectionSheetView: View {
    @ObservedObject var session: SessionManager
    @Environment(\.dismiss) private var dismiss
    @MimiViewState private var serverURLText = ""
    @MimiViewState private var passwordText = ""

    var body: some View {
        NavigationStack {
            Form {
                if session.isAuthenticated {
                    Section("当前连接") {
                        LabeledContent("服务器", value: session.remoteBaseURL?.host ?? "—")
                        LabeledContent("账号", value: session.boundPrincipal ?? "—")
                        Button("刷新设备列表") {
                            Task { await session.refreshDevices() }
                        }
                        Button("撤销本机访问", role: .destructive) {
                            Task {
                                await session.revokeDevice(deviceId: session.deviceId)
                                dismiss()
                            }
                        }
                    }

                    if !session.devices.isEmpty {
                        Section("已授权设备") {
                            ForEach(session.devices, id: \.tokenId) { (device: RemoteDeviceRecord) in
                                HStack {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(device.deviceName).font(.subheadline.weight(.medium))
                                        Text(device.revoked ? "已撤销" : "有效")
                                            .font(.caption)
                                            .foregroundStyle(device.revoked ? Color.secondary : Color.green)
                                    }
                                    Spacer()
                                    if !device.revoked {
                                        Button("撤销", role: .destructive) {
                                            Task { await session.revokeDevice(tokenId: device.tokenId, deviceId: device.deviceId) }
                                        }
                                        .buttonStyle(.borderless)
                                    }
                                }
                            }
                        }
                    }
                } else {
                    Section("连接远程 HTTPS 工作区") {
                        TextField("https://mimi.example.com", text: $serverURLText)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        SecureField("访问密码", text: $passwordText)
                        if let err = session.errorMessage {
                            Text(err).font(.footnote).foregroundStyle(.red)
                        }
                        Button {
                            let pwd = passwordText
                            passwordText = ""
                            Task {
                                await session.signIn(serverURLString: serverURLText, password: pwd)
                                if session.isAuthenticated { dismiss() }
                            }
                        } label: {
                            if session.isConnecting {
                                ProgressView()
                            } else {
                                Text("安全连接")
                            }
                        }
                        .disabled(session.isConnecting)
                    }
                }

                Section {
                    Text("AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("工作区连接")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button("完成") { dismiss() }
                }
            }
            .onAppear {
                serverURLText = session.remoteBaseURL?.absoluteString ?? ""
                if session.isAuthenticated {
                    Task { await session.refreshDevices() }
                }
            }
        }
    }
}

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
    case connection, workspace, device
    var id: Self { self }
}

private struct ChatConnection: Equatable {
    let url: URL?
    let token: String?
}

struct MimiRootView: View {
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
    @MimiViewState private var sharePayload: [Any]?
    @MimiViewState private var pendingLink: URL?

    var body: some View {
        NativeChatScreen(
            store: chat,
            onConnect: { sheet = .connection },
            onWorkspace: { sheet = .workspace },
            onDevice: { sheet = session.isAuthenticated ? .device : .connection }
        )
        .task(id: ChatConnection(url: session.remoteBaseURL, token: session.sessionToken)) {
            await chat.connect(baseURL: session.remoteBaseURL, token: session.sessionToken)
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
            sheet = .workspace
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
            chat.draft = trimmed
            if chat.isConnected {
                Task { await chat.sendFromComposer() }
            }
        }
        .sheet(item: $sheet, onDismiss: {
            pendingLink = nil
            if session.isAuthenticated {
                Task { await chat.connect(baseURL: session.remoteBaseURL, token: session.sessionToken) }
            }
        }) { selected in
            switch selected {
            case .connection:
                ConnectionSheetView(session: session)
            case .device:
                ExecutionDeviceSheet(session: session, conversationID: chat.selectedID)
            case .workspace:
                NavigationStack {
                    MimiWebView(
                        session: session, notifications: notifications,
                        sharePayload: $sharePayload, pendingDeepLinkURL: pendingLink,
                        conversationID: pendingLink == nil ? chat.selectedID : nil,
                        paymentHandoffBridge: paymentHandoff, registerForPush: registerForPush,
                        onPaymentReturn: { url in
                            handlePaymentReturn { try paymentHandoff.consumePendingReturn(url, session: session) }
                        }
                    )
                        .navigationTitle("工作区")
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbar {
                            ToolbarItem(placement: .cancellationAction) {
                                Button("关闭") { sheet = nil }
                            }
                        }
                        .sheet(isPresented: Binding(
                            get: { sharePayload != nil }, set: { if !$0 { sharePayload = nil } }
                        )) {
                            if let items = sharePayload { ShareSheet(activityItems: items) }
                        }
                }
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

struct ConnectionSheetView: View {
    @ObservedObject var session: SessionManager
    @Environment(\.dismiss) private var dismiss
    @MimiViewState private var serverURLText = ""
    @MimiViewState private var passwordText = ""

    var body: some View {
        NavigationStack {
            Form {
                if session.isAuthenticated {
                    Section("当前连接 / Active Connection") {
                        LabeledContent("服务器 / Server", value: session.remoteBaseURL?.host ?? "—")
                        LabeledContent("账号 / Principal", value: session.boundPrincipal ?? "—")
                        Button("刷新设备列表 / Refresh devices") {
                            Task { await session.refreshDevices() }
                        }
                        Button("撤销本机访问 / Revoke this device", role: .destructive) {
                            Task {
                                await session.revokeDevice(deviceId: session.deviceId)
                                dismiss()
                            }
                        }
                    }

                    if !session.devices.isEmpty {
                        Section("已授权设备 / Authorized Devices") {
                            ForEach(session.devices, id: \.tokenId) { (device: RemoteDeviceRecord) in
                                HStack {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(device.deviceName).font(.subheadline.weight(.medium))
                                        Text(device.revoked ? "已撤销 / Revoked" : "有效 / Active")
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
                    Section("连接远程 HTTPS 工作区 / Remote HTTPS Workspace") {
                        TextField("https://mimi.example.com", text: $serverURLText)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        SecureField("访问密码 / Passcode", text: $passwordText)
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
                                Text("安全连接 / Connect")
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

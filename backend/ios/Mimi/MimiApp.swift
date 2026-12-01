import SwiftUI

typealias MimiViewState<Value> = SwiftUI.State<Value>

@main
struct MimiApp: App {
    @StateObject private var session = SessionManager(channel: "appstore")
    @StateObject private var notifications = NotificationManager()

    var body: some Scene {
        WindowGroup {
            MimiRootView(session: session, notifications: notifications)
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
    @StateObject private var chat = NativeChatStore()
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
            guard url.scheme?.lowercased() == "mimi" else { return }
            pendingLink = url
            sheet = .workspace
        }
        .sheet(item: $sheet, onDismiss: { pendingLink = nil }) { selected in
            switch selected {
            case .connection:
                ConnectionSheetView(session: session)
            case .device:
                ExecutionDeviceSheet(session: session, conversationID: chat.selectedID)
            case .workspace:
                NavigationStack {
                    MimiWebView(session: session, notifications: notifications,
                                sharePayload: $sharePayload, pendingDeepLinkURL: pendingLink)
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

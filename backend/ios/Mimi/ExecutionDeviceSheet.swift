import SwiftUI
import Foundation

/// Execution targets come only from desktop_target, never from the account's login devices.
@MainActor
struct ExecutionDeviceSheet: View {
    @ObservedObject var session: SessionManager
    let conversationID: String?
    @StateObject private var model = ExecutionDeviceModel()
    @MimiViewState private var revision = 0
    @Environment(\.dismiss) private var dismiss

    private var context: ExecutionDeviceContext? {
        ExecutionDeviceContext(session: session, conversationID: conversationID)
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("为当前对话选择执行设备。这里仅显示服务器提供的执行目标，与账号的登录设备列表不同。")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Section("当前状态") {
                    if !session.isAuthenticated {
                        Text("尚未连接工作区，请先登录。")
                    } else if context == nil {
                        Text("尚未绑定对话，请先打开一个对话。")
                    } else {
                        Text(model.message)
                            .accessibilityIdentifier("executionDevice.status")
                        if model.busy {
                            ProgressView("正在与服务器同步")
                        }
                    }
                }
                if context != nil {
                    Section("执行设备") {
                        if model.loaded {
                            if model.targets.isEmpty {
                                Text("暂无可用执行设备。请检查 Mac 是否已连接工作区。")
                                    .foregroundStyle(.secondary)
                            }
                            ForEach(model.targets) { target in
                                Button {
                                    guard let context else { return }
                                    model.select(target.id, context: context, session: session)
                                } label: {
                                    HStack {
                                        Text(target.name).foregroundStyle(.primary)
                                        Spacer()
                                        if model.selectedID == target.id {
                                            Image(systemName: "checkmark.circle.fill")
                                                .accessibilityHidden(true)
                                        }
                                    }
                                }
                                .accessibilityLabel(target.name)
                                .accessibilityValue(model.selectedID == target.id ? "已选择" : "未选择")
                                .accessibilityHint("为当前对话选择此执行设备")
                                .disabled(model.busy)
                            }
                            if let selected = model.selectedID,
                               !model.targets.contains(where: { $0.id == selected }) {
                                Text("已绑定的执行设备当前不可用，可清除绑定或刷新后重试。")
                            }
                            Button("清除执行设备绑定", role: .destructive) {
                                guard let context else { return }
                                model.select(nil, context: context, session: session)
                            }
                            .disabled(model.busy || model.selectedID == nil)
                            .accessibilityHint("仅清除当前对话的执行设备，不撤销账号登录设备")
                        }
                        Button("刷新执行设备") {
                            guard let context else { return }
                            model.refresh(context: context, session: session)
                        }
                        .disabled(model.busy)
                    }
                }
            }
            .navigationTitle("执行设备")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button("完成") { dismiss() }
                }
            }
            // Invalidates even an A → B → A account change before an old response returns.
            .onReceive(session.objectWillChange) { _ in
                model.invalidate()
                revision &+= 1
            }
            .onChange(of: conversationID) { _ in
                model.invalidate()
                revision &+= 1
            }
            .task(id: ExecutionDeviceLoadKey(context: context, revision: revision)) {
                guard let context else { model.invalidate(); return }
                await model.load(context: context, session: session)
            }
            .onDisappear { model.invalidate() }
        }
    }
}

private struct ExecutionDeviceLoadKey: Equatable {
    let context: ExecutionDeviceContext?
    let revision: Int
}

private struct ExecutionDeviceContext: Equatable {
    let baseURL: URL
    let token: String
    let principal: String?
    let profile: String?
    let conversationID: String

    @MainActor
    init?(session: SessionManager, conversationID: String?) {
        guard let raw = session.remoteBaseURL,
              let base = SessionValidation.sanitizeRemoteBaseURL(raw.absoluteString),
              let token = session.sessionToken, !token.isEmpty,
              !token.contains("\r"), !token.contains("\n"),
              let conversationID,
              !conversationID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        self.baseURL = base
        self.token = token
        self.principal = session.boundPrincipal
        self.profile = session.boundProfile
        self.conversationID = conversationID
    }

    @MainActor
    func matches(_ session: SessionManager) -> Bool {
        self == ExecutionDeviceContext(session: session, conversationID: conversationID)
    }
}

private struct ExecutionDeviceTarget: Decodable, Identifiable {
    let id: String
    let name: String
}

private struct ExecutionDeviceEnvelope: Decodable {
    let targets: [ExecutionDeviceTarget]
    let selectedID: String?

    enum CodingKeys: String, CodingKey {
        case targets
        case selectedID = "selected_id"
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        targets = try container.decode([ExecutionDeviceTarget].self, forKey: .targets)
        // Missing selection is malformed, distinct from an explicit JSON null.
        guard container.contains(.selectedID) else { throw ExecutionDeviceError.invalidResponse }
        selectedID = try container.decodeIfPresent(String.self, forKey: .selectedID)
        guard Set(targets.map(\.id)).count == targets.count,
              targets.allSatisfy({ !$0.id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                  && !$0.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }),
              selectedID == nil || !(selectedID?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        else { throw ExecutionDeviceError.invalidResponse }
    }
}

private enum ExecutionDeviceError: Error {
    case invalidResponse, redirect, unauthenticated, forbidden, unavailable, rejected(Int)

    var message: String {
        switch self {
        case .invalidResponse: return "服务器返回的执行设备信息无效，请刷新重试。"
        case .redirect: return "服务器尝试重定向，已停止请求。请检查工作区地址。"
        case .unauthenticated: return "登录已失效，请重新连接工作区。"
        case .forbidden: return "当前账号无权访问此对话的执行设备。"
        case .unavailable: return "执行设备服务暂不可用，请稍后刷新。"
        case .rejected(let status): return "服务器未接受请求（\(status)），请刷新确认。"
        }
    }
}

/// Refuse every redirect, including same-origin redirects, before credentials can be forwarded.
private final class ExecutionDeviceRedirectGuard: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

private struct ExecutionDeviceClient {
    func targets(context: ExecutionDeviceContext) async throws -> ExecutionDeviceEnvelope {
        let request = try makeRequest(context: context, targetID: nil, selecting: false)
        let data = try await send(request, context: context)
        do { return try JSONDecoder().decode(ExecutionDeviceEnvelope.self, from: data) }
        catch { throw ExecutionDeviceError.invalidResponse }
    }

    func select(_ targetID: String?, context: ExecutionDeviceContext) async throws {
        let request = try makeRequest(context: context, targetID: targetID, selecting: true)
        _ = try await send(request, context: context)
    }

    func makeRequest(context: ExecutionDeviceContext, targetID: String?, selecting: Bool) throws -> URLRequest {
        let path = selecting ? "api/features/desktop_target/select" : "api/features/desktop_target/targets"
        guard var components = URLComponents(url: context.baseURL.appendingPathComponent(path),
                                             resolvingAgainstBaseURL: false) else {
            throw ExecutionDeviceError.invalidResponse
        }
        if !selecting {
            components.queryItems = [URLQueryItem(name: "session_id", value: context.conversationID)]
            // Query parsers treat a literal plus as a space; preserve opaque conversation IDs.
            components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        guard let url = components.url,
              url.scheme?.lowercased() == "https",
              SessionValidation.isAuthorizedOrigin(url, expectedBase: context.baseURL) else {
            throw ExecutionDeviceError.invalidResponse
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.httpMethod = selecting ? "POST" : "GET"
        request.setValue("Bearer \(context.token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if selecting {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue("1", forHTTPHeaderField: "X-Mimi-CSRF")
            request.setValue(context.baseURL.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")),
                             forHTTPHeaderField: "Origin")
            // JSON null explicitly clears selection; omission would have different semantics.
            request.httpBody = try JSONSerialization.data(withJSONObject: [
                "session_id": context.conversationID,
                "target_id": targetID.map { $0 as Any } ?? NSNull()
            ])
        }
        return request
    }

    private func send(_ request: URLRequest, context: ExecutionDeviceContext) async throws -> Data {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        let transport = URLSession(configuration: configuration, delegate: ExecutionDeviceRedirectGuard(), delegateQueue: nil)
        defer { transport.invalidateAndCancel() }
        let (data, response) = try await transport.data(for: request)
        try Task.checkCancellation()
        guard let http = response as? HTTPURLResponse,
              http.url?.scheme?.lowercased() == "https",
              SessionValidation.isAuthorizedOrigin(http.url, expectedBase: context.baseURL) else {
            throw ExecutionDeviceError.invalidResponse
        }
        switch http.statusCode {
        case 200..<300: return data
        case 300..<400: throw ExecutionDeviceError.redirect
        case 401: throw ExecutionDeviceError.unauthenticated
        case 403: throw ExecutionDeviceError.forbidden
        case 404, 405, 501, 503: throw ExecutionDeviceError.unavailable
        default: throw ExecutionDeviceError.rejected(http.statusCode)
        }
    }
}

@MainActor
private final class ExecutionDeviceModel: ObservableObject {
    @Published private(set) var targets: [ExecutionDeviceTarget] = []
    @Published private(set) var selectedID: String?
    @Published private(set) var loaded = false
    @Published private(set) var busy = false
    @Published private(set) var message = "正在读取执行设备。"
    private var generation = UUID()
    private var operation: Task<Void, Never>?
    private let client = ExecutionDeviceClient()

    func invalidate() {
        generation = UUID()
        operation?.cancel()
        operation = nil
        targets = []
        selectedID = nil
        loaded = false
        busy = false
        message = "正在读取执行设备。"
    }

    func load(context: ExecutionDeviceContext, session: SessionManager) async {
        invalidate()
        guard context.matches(session), !Task.isCancelled else { return }
        await read(context: context, session: session, attempt: generation)
    }

    private func read(context: ExecutionDeviceContext, session: SessionManager, attempt: UUID) async {
        guard current(attempt, context, session) else { return }
        busy = true
        do {
            let result = try await client.targets(context: context)
            guard current(attempt, context, session) else { return }
            apply(result)
        } catch {
            guard current(attempt, context, session) else { return }
            message = readable(error)
        }
        if current(attempt, context, session) { busy = false }
    }

    func refresh(context: ExecutionDeviceContext, session: SessionManager) {
        guard !busy else { return }
        invalidate()
        guard context.matches(session) else { return }
        let attempt = generation
        busy = true
        operation = Task { await read(context: context, session: session, attempt: attempt) }
    }

    func select(_ targetID: String?, context: ExecutionDeviceContext, session: SessionManager) {
        guard loaded, !busy, context.matches(session),
              targetID == nil || targets.contains(where: { $0.id == targetID }) else { return }
        let attempt = generation
        busy = true
        message = "正在保存执行设备选择。"
        operation = Task {
            do {
                try await client.select(targetID, context: context)
                guard current(attempt, context, session) else { return }
                let result = try await client.targets(context: context)
                guard current(attempt, context, session) else { return }
                apply(result)
                if result.selectedID != targetID {
                    message = "服务器当前选择与请求不同，请确认设备状态后重试。"
                }
            } catch {
                guard current(attempt, context, session) else { return }
                // A lost response does not prove that a write failed. Require a fresh read.
                targets = []
                selectedID = nil
                loaded = false
                message = "保存结果尚未确认，请刷新后查看。" + readable(error)
            }
            if current(attempt, context, session) { busy = false }
        }
    }

    private func current(_ attempt: UUID, _ context: ExecutionDeviceContext, _ session: SessionManager) -> Bool {
        generation == attempt && context.matches(session) && !Task.isCancelled
    }

    private func apply(_ result: ExecutionDeviceEnvelope) {
        targets = result.targets
        selectedID = result.selectedID
        loaded = true
        if let selected = selectedID {
            if let target = targets.first(where: { $0.id == selected }) {
                message = "当前执行设备：\(target.name)"
            } else {
                message = "已绑定的执行设备当前不可用。"
            }
        } else {
            message = "当前对话未绑定执行设备。"
        }
    }

    private func readable(_ error: Error) -> String {
        if let error = error as? ExecutionDeviceError { return error.message }
        return "连接失败，请检查网络或 HTTPS 证书后重试。"
    }
}

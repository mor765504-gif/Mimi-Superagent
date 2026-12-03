import Foundation
import UIKit

struct RemoteDeviceRecord: Codable, Identifiable, Equatable {
    let tokenId: String
    let deviceId: String
    let deviceName: String
    let profile: String?
    let issuedAt: Double
    let expiresAt: Double
    let revoked: Bool

    var id: String { tokenId }

    enum CodingKeys: String, CodingKey {
        case tokenId = "token_id"
        case deviceId = "device_id"
        case deviceName = "device_name"
        case profile
        case issuedAt = "issued_at"
        case expiresAt = "expires_at"
        case revoked
    }
}

enum SessionValidation {
    /// Ensures remote host URLs use HTTPS and contain no embedded credentials or query strings.
    static func sanitizeRemoteBaseURL(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let components = URLComponents(string: trimmed),
              components.scheme?.lowercased() == "https",
              let host = components.host, !host.isEmpty,
              components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil else {
            return nil
        }
        var clean = URLComponents()
        clean.scheme = "https"
        clean.host = host
        clean.port = components.port
        return clean.url
    }

    /// Validates that a script message or navigation origin matches the configured remote HTTPS host.
    static func isAuthorizedOrigin(_ url: URL?, expectedBase: URL?) -> Bool {
        guard let url, let expectedBase else { return false }
        return url.scheme?.lowercased() == expectedBase.scheme?.lowercased()
            && url.host?.lowercased() == expectedBase.host?.lowercased()
            && (url.port ?? defaultPort(for: url.scheme)) == (expectedBase.port ?? defaultPort(for: expectedBase.scheme))
    }

    /// Builds a normalized origin URL from WKSecurityOrigin components, omitting port when <= 0 (default port).
    static func originURL(protocol proto: String, host: String, port: Int) -> URL? {
        guard !proto.isEmpty, !host.isEmpty else { return nil }
        let portSuffix = port > 0 ? ":\(port)" : ""
        return URL(string: "\(proto)://\(host)\(portSuffix)")
    }

    private static func defaultPort(for scheme: String?) -> Int {
        switch scheme?.lowercased() {
        case "https": return 443
        case "http": return 80
        default: return -1
        }
    }
}

/// Credential requests do not redirect, including password POSTs and same-origin hops.
/// Per-task delegation also protects callers that inject a session with another delegate.
final class SessionCredentialRequestDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
final class SessionManager: ObservableObject {
    @Published private(set) var remoteBaseURL: URL?
    @Published private(set) var sessionToken: String?
    @Published private(set) var boundPrincipal: String?
    @Published private(set) var boundProfile: String?
    @Published private(set) var devices: [RemoteDeviceRecord] = []
    @Published private(set) var isConnecting = false
    @Published var errorMessage: String?

    let channel: String
    private let keychain: any SessionCredentialStore
    private let defaults: UserDefaults
    private let urlSession: URLSession
    private let credentialRequestDelegate = SessionCredentialRequestDelegate()
    // Rotated at sign-in start, successful account replacement, and logout.
    private var generation = UUID()

    private static func credentialSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.urlCache = nil
        return URLSession(configuration: config)
    }

    private enum Keys {
        static let remoteURL = "mimi.remote.https.url"
        static let deviceID = "mimi.remote.device.id"
        static let sessionToken = "remote_session_token"
        static let boundPrincipal = "remote_bound_principal"
        static let boundProfile = "remote_bound_profile"
    }

    init(
        keychain: any SessionCredentialStore = KeychainStore(),
        defaults: UserDefaults = .standard,
        channel: String = "appstore",
        urlSession: URLSession? = nil
    ) {
        self.keychain = keychain
        self.defaults = defaults
        self.channel = channel
        self.urlSession = urlSession ?? Self.credentialSession()

        if let rawURL = defaults.string(forKey: Keys.remoteURL) {
            self.remoteBaseURL = SessionValidation.sanitizeRemoteBaseURL(rawURL)
        }
        self.sessionToken = keychain.get(forKey: Keys.sessionToken)
        self.boundPrincipal = keychain.get(forKey: Keys.boundPrincipal)
        self.boundProfile = keychain.get(forKey: Keys.boundProfile)
    }

    var isAuthenticated: Bool {
        remoteBaseURL != nil && !(sessionToken ?? "").isEmpty
    }

    var deviceId: String {
        if let existing = defaults.string(forKey: Keys.deviceID), !existing.isEmpty {
            return existing
        }
        let created = "ios-" + UUID().uuidString.lowercased()
        defaults.set(created, forKey: Keys.deviceID)
        return created
    }

    func signIn(serverURLString: String, password: String) async {
        generation = UUID()
        let attempt = generation
        isConnecting = false
        guard let baseURL = SessionValidation.sanitizeRemoteBaseURL(serverURLString) else {
            errorMessage = "Please enter a valid HTTPS server address. / 请输入有效的 HTTPS 服务地址。"
            return
        }
        guard !password.isEmpty else {
            errorMessage = "Password is required. / 请输入访问密码。"
            return
        }
        isConnecting = true
        errorMessage = nil
        defer { if generation == attempt { isConnecting = false } }

        var request = URLRequest(url: baseURL.appendingPathComponent("api/remote/session"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(baseURL.absoluteString, forHTTPHeaderField: "Origin")
        request.setValue("1", forHTTPHeaderField: "X-Mimi-CSRF")

        let payload: [String: String] = [
            "password": password,
            "device_id": deviceId,
            "device_name": UIDevice.current.name,
        ]
        request.httpBody = try? JSONSerialization.data(withJSONObject: payload)

        do {
            let (data, response) = try await urlSession.data(for: request, delegate: credentialRequestDelegate)
            guard generation == attempt else { return }
            guard let http = response as? HTTPURLResponse else {
                errorMessage = "Could not connect to server. / 无法连接服务器。"
                return
            }
            guard http.statusCode == 200,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let token = obj["token"] as? String,
                  token.hasPrefix("mimi_rt_") else {
                errorMessage = "Sign-in was rejected. Please verify your password and server status. / 登录未通过，请确认密码及服务状态。"
                return
            }
            try keychain.set(token, forKey: Keys.sessionToken)
            let principal = obj["principal"] as? String
            let profile = obj["profile"] as? String
            if let principal {
                try keychain.set(principal, forKey: Keys.boundPrincipal)
            } else {
                keychain.delete(forKey: Keys.boundPrincipal)
            }
            if let profile {
                try keychain.set(profile, forKey: Keys.boundProfile)
            } else {
                keychain.delete(forKey: Keys.boundProfile)
            }
            self.boundPrincipal = principal
            self.boundProfile = profile
            self.devices = []
            defaults.set(baseURL.absoluteString, forKey: Keys.remoteURL)
            self.remoteBaseURL = baseURL
            self.sessionToken = token
            isConnecting = false
            // Also fence requests started with the old token while sign-in was pending.
            generation = UUID()
        } catch {
            guard generation == attempt else { return }
            errorMessage = "Connection failed. Please check network access and TLS certificate. / 连接失败，请检查网络或安全证书。"
        }
    }

    func refreshDevices() async {
        guard let baseURL = remoteBaseURL, let token = sessionToken else { return }
        let attempt = generation
        var request = URLRequest(url: baseURL.appendingPathComponent("api/remote/devices"))
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        do {
            let (data, response) = try await urlSession.data(for: request, delegate: credentialRequestDelegate)
            guard generation == attempt else { return }
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
                if (response as? HTTPURLResponse)?.statusCode == 401 {
                    signOutLocal()
                }
                return
            }
            struct Envelope: Codable { let devices: [RemoteDeviceRecord] }
            if let decoded = try? JSONDecoder().decode(Envelope.self, from: data) {
                devices = decoded.devices
            }
        } catch {
            // Preserve existing state without exposing raw transport errors.
        }
    }

    func revokeDevice(tokenId: String? = nil, deviceId targetDeviceId: String? = nil) async {
        guard let baseURL = remoteBaseURL, let token = sessionToken else { return }
        let attempt = generation
        var request = URLRequest(url: baseURL.appendingPathComponent("api/remote/devices/revoke"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("1", forHTTPHeaderField: "X-Mimi-CSRF")
        var body: [String: String] = ["reason": "ios_user_revoked"]
        if let tokenId { body["token_id"] = tokenId }
        if let targetDeviceId { body["device_id"] = targetDeviceId }
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)

        _ = try? await urlSession.data(for: request, delegate: credentialRequestDelegate)
        guard generation == attempt else { return }
        if targetDeviceId == nil || targetDeviceId == deviceId {
            signOutLocal()
        } else {
            await refreshDevices()
        }
    }

    func signOutLocal() {
        generation = UUID()
        isConnecting = false
        errorMessage = nil
        keychain.delete(forKey: Keys.sessionToken)
        keychain.delete(forKey: Keys.boundPrincipal)
        keychain.delete(forKey: Keys.boundProfile)
        sessionToken = nil
        boundPrincipal = nil
        boundProfile = nil
        devices = []
    }
}

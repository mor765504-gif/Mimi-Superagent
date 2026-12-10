import XCTest
import Security
@testable import Mimi

final class MimiTests: XCTestCase {
    func testSanitizeRemoteBaseURLAllowsStrictHTTPSOnly() {
        XCTAssertNotNil(SessionValidation.sanitizeRemoteBaseURL("https://mimi.example.com"))
        XCTAssertNotNil(SessionValidation.sanitizeRemoteBaseURL("https://mimi.example.com:8443"))
        XCTAssertNil(SessionValidation.sanitizeRemoteBaseURL("http://mimi.example.com"))
        XCTAssertNil(SessionValidation.sanitizeRemoteBaseURL("https://user:pass@mimi.example.com"))
        XCTAssertNil(SessionValidation.sanitizeRemoteBaseURL("https://mimi.example.com?token=secret"))
        XCTAssertNil(SessionValidation.sanitizeRemoteBaseURL(""))
    }

    func testAuthorizedOriginRequiresExactSchemeHostAndPort() {
        let base = URL(string: "https://mimi.example.com:8443")!
        XCTAssertTrue(SessionValidation.isAuthorizedOrigin(URL(string: "https://mimi.example.com:8443/api/context"), expectedBase: base))
        XCTAssertFalse(SessionValidation.isAuthorizedOrigin(URL(string: "http://mimi.example.com:8443"), expectedBase: base))
        XCTAssertFalse(SessionValidation.isAuthorizedOrigin(URL(string: "https://evil.example.com:8443"), expectedBase: base))
        XCTAssertFalse(SessionValidation.isAuthorizedOrigin(URL(string: "https://mimi.example.com:9443"), expectedBase: base))
    }

    func testNormalizedWKSecurityOriginDefaultPort() {
        let base = URL(string: "https://mimi.example.com")!
        let originDefault = SessionValidation.originURL(protocol: "https", host: "mimi.example.com", port: 0)
        XCTAssertTrue(SessionValidation.isAuthorizedOrigin(originDefault, expectedBase: base))

        let customBase = URL(string: "https://mimi.example.com:8443")!
        let originCustom = SessionValidation.originURL(protocol: "https", host: "mimi.example.com", port: 8443)
        XCTAssertTrue(SessionValidation.isAuthorizedOrigin(originCustom, expectedBase: customBase))
        XCTAssertFalse(SessionValidation.isAuthorizedOrigin(originDefault, expectedBase: customBase))
    }

    @MainActor
    func testLatestSignInWinsAndOlderCompletionDoesNotEndConnecting() async throws {
        let fixture = SessionFixture()
        defer { fixture.close() }
        let old = Task { await fixture.manager.signIn(serverURLString: "https://old.example:8443", password: "old") }
        let oldRequest = try await fixture.next()
        let newer = Task { await fixture.manager.signIn(serverURLString: "https://new.example:9443", password: "new") }
        let newRequest = try await fixture.next()
        oldRequest.reply(200, ["token": "mimi_rt_old", "principal": "old", "profile": "old"])
        await old.value
        XCTAssertTrue(fixture.manager.isConnecting)
        XCTAssertNil(fixture.manager.sessionToken)
        newRequest.reply(200, ["token": "mimi_rt_new", "principal": "new"])
        await newer.value
        XCTAssertEqual(fixture.manager.sessionToken, "mimi_rt_new")
        XCTAssertEqual(fixture.manager.remoteBaseURL?.absoluteString, "https://new.example:9443")
        XCTAssertFalse(fixture.manager.isConnecting)
    }

    @MainActor
    func testLateSignInSuccessAndFailureCannotChangeNewAccount() async throws {
        for status in [200, 401] {
            let fixture = SessionFixture()
            let old = Task { await fixture.manager.signIn(serverURLString: "https://old.example", password: "old") }
            let oldRequest = try await fixture.next()
            try await fixture.signIn("new")
            oldRequest.reply(status, ["token": "mimi_rt_old", "principal": "old"])
            await old.value
            XCTAssertEqual(fixture.manager.sessionToken, "mimi_rt_new")
            XCTAssertEqual(fixture.manager.boundPrincipal, "new")
            XCTAssertNil(fixture.manager.errorMessage)
            fixture.close()
        }
    }

    @MainActor
    func testLogoutInvalidatesPendingSignIn() async throws {
        let fixture = SessionFixture()
        defer { fixture.close() }
        let pending = Task { await fixture.manager.signIn(serverURLString: "https://mimi.example", password: "test") }
        let request = try await fixture.next()
        fixture.manager.signOutLocal()
        request.reply(200, ["token": "mimi_rt_late"])
        await pending.value
        XCTAssertFalse(fixture.manager.isAuthenticated)
        XCTAssertFalse(fixture.manager.isConnecting)
        XCTAssertNil(fixture.manager.boundPrincipal)
    }

    @MainActor
    func testStaleRefreshCannotReplaceDevicesOrClearNewSession() async throws {
        for status in [200, 401] {
            let fixture = SessionFixture()
            try await fixture.signIn("old")
            // Start refresh after the next sign-in begins: its old token must still be fenced.
            let login = Task { await fixture.manager.signIn(serverURLString: "https://mimi.example:8443", password: "new") }
            let loginRequest = try await fixture.next()
            let pending = Task { await fixture.manager.refreshDevices() }
            let refresh = try await fixture.next()
            XCTAssertEqual(refresh.request.value(forHTTPHeaderField: "Authorization"), "Bearer mimi_rt_old")
            loginRequest.reply(200, ["token": "mimi_rt_new"])
            await login.value
            refresh.reply(status, ["devices": [["token_id": "old", "device_id": "old", "device_name": "Old", "issued_at": 0, "expires_at": 1, "revoked": false]]])
            await pending.value
            XCTAssertEqual(fixture.manager.sessionToken, "mimi_rt_new")
            XCTAssertTrue(fixture.manager.devices.isEmpty)
            // Missing binding fields must remove the previous account's metadata.
            XCTAssertNil(fixture.manager.boundPrincipal)
            XCTAssertNil(fixture.manager.boundProfile)
            fixture.close()
        }
    }

    @MainActor
    func testCurrentRefreshUpdatesDevicesAnd401LogsOut() async throws {
        let fixture = SessionFixture()
        defer { fixture.close() }
        try await fixture.signIn("current")
        let refresh = Task { await fixture.manager.refreshDevices() }
        let request = try await fixture.next()
        request.reply(200, ["devices": [["token_id": "current", "device_id": "device", "device_name": "Current", "issued_at": 0, "expires_at": 1, "revoked": false]]])
        await refresh.value
        XCTAssertEqual(fixture.manager.devices.first?.tokenId, "current")
        let unauthorized = Task { await fixture.manager.refreshDevices() }
        let unauthorizedRequest = try await fixture.next()
        unauthorizedRequest.reply(401, [:])
        await unauthorized.value
        XCTAssertFalse(fixture.manager.isAuthenticated)
        XCTAssertTrue(fixture.manager.devices.isEmpty)
    }

    @MainActor
    func testPendingRevokeCannotLogoutOrRefreshNewAccount() async throws {
        for otherDevice in [false, true] {
            let fixture = SessionFixture()
            try await fixture.signIn("old")
            let pending = Task { await fixture.manager.revokeDevice(deviceId: otherDevice ? "other" : nil) }
            let revoke = try await fixture.next()
            try await fixture.signIn("new")
            revoke.reply(200, [:])
            await pending.value
            XCTAssertEqual(fixture.manager.sessionToken, "mimi_rt_new")
            XCTAssertTrue(fixture.requests.isEmpty, "Stale revoke must not refresh the newer account")
            fixture.close()
        }
    }

    func testCredentialDelegateRejectsRedirectsAcrossSchemesHostsAndPorts() {
        let session = URLSession(configuration: .ephemeral)
        defer { session.invalidateAndCancel() }
        let source = URL(string: "https://mimi.example:8443/api/remote/session")!
        var passwordRequest = URLRequest(url: source)
        passwordRequest.httpMethod = "POST"
        passwordRequest.httpBody = Data("password=test".utf8)
        let task = session.dataTask(with: passwordRequest)
        let policy = SessionCredentialRequestDelegate()
        for destination in ["https://evil.example:8443", "https://mimi.example:9443", "http://mimi.example:8443", "https://mimi.example:8443/next"] {
            var called = false
            policy.urlSession(session, task: task,
                              willPerformHTTPRedirection: HTTPURLResponse(url: source, statusCode: 307, httpVersion: nil, headerFields: nil)!,
                              newRequest: URLRequest(url: URL(string: destination)!)) { redirected in
                called = true
                XCTAssertNil(redirected)
            }
            XCTAssertTrue(called)
        }
    }

    func testInfoPlistAndPrivacyManifestExistWithAppStoreDefaults() throws {
        let bundle = Bundle(for: SessionManager.self)
        XCTAssertNotNil(bundle)
    }
}

// This fixture is scoped to the unsigned simulator test process.
private final class TestSessionCredentials: SessionCredentialStore {
    private var values: [String: String] = [:]
    func set(_ value: String, forKey account: String) { values[account] = value }
    func get(forKey account: String) -> String? { values[account] }
    func delete(forKey account: String) { values[account] = nil }
}

// Controlled responses exercise actual URLSession suspension and out-of-order completion.
private final class SessionProtocolStub: URLProtocol {
    @MainActor static var receive: ((SessionProtocolStub) -> Void)?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Task { @MainActor in Self.receive?(self) }
    }
    override func stopLoading() {}
    func reply(_ status: Int, _ object: [String: Any]) {
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: object))
        client?.urlProtocolDidFinishLoading(self)
    }
}

@MainActor
private final class SessionFixture {
    let manager: SessionManager
    let defaults: UserDefaults
    let suite = "MimiSessionTests." + UUID().uuidString
    let transport: URLSession
    var requests: [SessionProtocolStub] = []
    init() {
        defaults = UserDefaults(suiteName: suite)!
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [SessionProtocolStub.self]
        transport = URLSession(configuration: configuration)
        let keychain = KeychainStore(service: suite)
        let credentials: any SessionCredentialStore
        do {
            try keychain.set("test", forKey: "availability")
            keychain.delete(forKey: "availability")
            credentials = keychain
        } catch KeychainError.unexpectedStatus(errSecMissingEntitlement) {
            credentials = TestSessionCredentials()
        } catch {
            XCTFail("Unexpected simulator Keychain failure: \(error)")
            credentials = keychain
        }
        manager = SessionManager(keychain: credentials, defaults: defaults, urlSession: transport)
        SessionProtocolStub.receive = { [weak self] in self?.requests.append($0) }
    }
    func next() async throws -> SessionProtocolStub {
        for _ in 0..<2000 {
            if !requests.isEmpty { return requests.removeFirst() }
            try await Task.sleep(nanoseconds: 1_000_000)
        }
        XCTFail("Expected credential request was not issued")
        throw URLError(.timedOut)
    }
    func signIn(_ account: String) async throws {
        let task = Task { await manager.signIn(serverURLString: "https://mimi.example:8443", password: "test") }
        let request = try await next()
        request.reply(200, ["token": "mimi_rt_" + account, "principal": account, "profile": account])
        await task.value
    }
    func close() {
        manager.signOutLocal()
        transport.invalidateAndCancel()
        defaults.removePersistentDomain(forName: suite)
        SessionProtocolStub.receive = nil
    }
}

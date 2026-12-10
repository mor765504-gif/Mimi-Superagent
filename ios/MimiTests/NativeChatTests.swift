import CoreGraphics
import Foundation
import XCTest
@testable import Mimi

@MainActor
private final class ChatTransportStub: NativeChatTransport {
    var requests: [([String], [String: Any]?)] = []
    var handle: (([String], [String: Any]?) async throws -> [String: Any])?
    var handleRequest: (([String], String, [URLQueryItem], [String: Any]?) async throws -> [String: Any])?
    func requestJSON(_ path: [String], method: String, query: [URLQueryItem], body: [String: Any]?) async throws -> [String: Any] {
        if let handleRequest { return try await handleRequest(path, method, query, body) }
        return try await json(path, body: body)
    }
    var frames: [NativeChatEvent] = []
    var streaming: ((@escaping @MainActor (NativeChatEvent) async throws -> Void) async throws -> Void)?
    func json(_ path: [String], body: [String: Any]?) async throws -> [String: Any] {
        requests.append((path, body))
        if let handle { return try await handle(path, body) }
        if path.last == "bootstrap" { return ["routes": []] }
        if path.last == "sessions" { return ["data": [["id": "a", "title": "A"], ["id": "b", "title": "B"]]] }
        if path.last == "messages" { return ["data": []] }
        return [:]
    }
    func stream(_ path: [String], body: [String: Any], event: @escaping @MainActor (NativeChatEvent) async throws -> Void) async throws {
        requests.append((path, body))
        if let streaming { try await streaming(event); return }
        for frame in frames { try await event(frame) }
    }
}

// URLSession integration fixture: real API/store code, no sockets or TLS override.
private final class ChatURLProtocol: URLProtocol {
    static var respond: ((URLRequest) throws -> (Int, String, [Data]))?
    override class func canInit(with request: URLRequest) -> Bool { request.url?.host == "mimi.example" }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        do {
            let (status, type, chunks) = try Self.respond!(request)
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status,
                httpVersion: "HTTP/1.1", headerFields: ["Content-Type": type])!, cacheStoragePolicy: .notAllowed)
            for chunk in chunks { client?.urlProtocol(self, didLoad: chunk) }
            client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}

final class NativeChatTests: XCTestCase {
    @MainActor
    func testHTTPSAndHeaderInjectionProtection() async throws {
        let good = URL(string: "https://mimi.example:8443/")!
        XCTAssertTrue(NativeChatAPI.validate(baseURL: good, token: "test-token"))
        for value in ["http://mimi.example", "https://user:pass@mimi.example", "https://mimi.example?x=1", "https://mimi.example/other", "https://mimi.example#fragment"] {
            XCTAssertFalse(NativeChatAPI.validate(baseURL: URL(string: value)!, token: "test-token"))
        }
        XCTAssertFalse(NativeChatAPI.validate(baseURL: good, token: "x\r\nHost: evil"))
        let api = try NativeChatAPI(baseURL: good, token: "test-token")
        let request = try api.request(["target_role", "sessions", "a/b?x#y", "chat", "stream"], body: ["message": "hello"])
        XCTAssertEqual(request.url?.host, "mimi.example")
        XCTAssertTrue(request.url!.absoluteString.contains("a%2Fb%3Fx%23y"))
        XCTAssertEqual(request.value(forHTTPHeaderField: "Origin"), "https://mimi.example:8443")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test-token")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Mimi-CSRF"), "1")
        XCTAssertThrowsError(try api.request([".."], body: nil))
    }

    func testSSECompleteMultilineFrameAndIncompleteTail() async throws {
        var parser = NativeSSEParser()
        XCTAssertNil(try parser.consume("\u{feff}: comment"))
        XCTAssertNil(try parser.consume("event: assistant.delta"))
        XCTAssertNil(try parser.consume("data: {\"delta\":"))
        XCTAssertNil(try parser.consume("data: \"你好\"}"))
        let frame = try XCTUnwrap(parser.consume(""))
        XCTAssertEqual(frame.name, "assistant.delta")
        XCTAssertEqual(frame.payload["delta"] as? String, "你好")
        XCTAssertNil(try parser.consume("data: {\"delta\":\"unfinished\"}"))
    }

    func testMalformedSSEIsNotSilentlyAccepted() async throws {
        var parser = NativeSSEParser()
        _ = try parser.consume("data: invalid-json")
        XCTAssertThrowsError(try parser.consume(""))
    }

    @MainActor
    func testDesktopImageReferenceOnlyFoldsVerifiedBytesFromSameTurn() throws {
        let capture: [String: Any] = ["id": "t", "role": "tool", "tool_name": "desktop_gui", "content": [
            ["type": "image_url", "image_url": ["url": "data:image/png;base64,YWJj"]]
        ]]
        let reply: [String: Any] = ["id": "a", "role": "assistant",
            "content": "窗口截图已返回。\n```mimi-ui\n<Image ref=\"guishot:ba7816bf8f01cfea\" alt=\"窗口\"/>\n```"]
        let matches = try NativeChatAPI.historyMessages([capture, reply])
        XCTAssertNil(matches[0].imageData)
        XCTAssertEqual(matches[1].imageData, Data("abc".utf8))
        XCTAssertEqual(matches[1].text, "窗口截图已返回。")
        let next: [String: Any] = ["id": "u", "role": "user", "content": "下一轮"]
        let separated = try NativeChatAPI.historyMessages([capture, next, reply])
        XCTAssertNil(separated[2].imageData)
        XCTAssertTrue(separated[2].text.contains("mimi-ui"))
    }

    @MainActor
    func testServerSuppliedImageBlocksOnly() async throws {
        let bytes = Data([137, 80, 78, 71])
        let row: [String: Any] = ["id": 4, "role": "assistant", "content": [
            ["type": "text", "text": "截图"],
            ["type": "image_url", "image_url": ["url": "data:image/png;base64," + bytes.base64EncodedString()]]
        ]]
        let message = try NativeChatAPI.message(row)
        XCTAssertEqual(message.id, "4")
        XCTAssertEqual(message.text, "截图")
        XCTAssertEqual(message.imageData, bytes)
        XCTAssertNil(NativeChatAPI.inlineImage("https://evil.example/screenshot.png"))
    }

    @MainActor
    private func connected(_ stub: ChatTransportStub) async -> NativeChatStore {
        let store = NativeChatStore(makeAPI: { _, _ in stub })
        await store.connect(baseURL: URL(string: "https://mimi.example")!, token: "test-token")
        return store
    }

    @MainActor
    func testActualProfileCreationEnvelopeAndRequestKeyReuse() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        var keys: [String] = []
        stub.handle = { path, body in
            if path == ["mimi_profiles", "mimi", "sessions"] {
                keys.append(body!["request_key"] as! String)
                if keys.count == 1 { throw NativeChatError.http(503) }
                return ["route": ["state": "active", "native_sid": "new"], "session": ["id": "new"]]
            }
            if path.last == "sessions" { return ["data": [["id": "new", "title": "New"]]] }
            return ["data": []]
        }
        await store.newChat()
        await store.newChat()
        XCTAssertEqual(keys.count, 2)
        XCTAssertEqual(keys.first, keys.last)
        XCTAssertEqual(store.selectedID, "new")
        XCTAssertTrue(store.isConnected)
    }

    @MainActor
    func testSelectionRaceCannotOverwriteNewHistoryAndDraftsSurvive() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        store.draft = "draft A"
        var waiting: CheckedContinuation<[String: Any], Error>?
        stub.handle = { path, _ in
            if path.contains("a") { return try await withCheckedThrowingContinuation { waiting = $0 } }
            return ["data": [["id": "b-message", "role": "assistant", "content": "B"]]]
        }
        let pending = Task { await store.select("a") }
        while waiting == nil { await Task.yield() }
        await store.select("b")
        waiting!.resume(returning: ["data": [["id": "stale", "role": "assistant", "content": "A"]]])
        await pending.value
        XCTAssertEqual(store.selectedID, "b")
        XCTAssertEqual(store.messages.first?.text, "B")
        stub.handle = { _, _ in ["data": []] }
        await store.select("a")
        XCTAssertEqual(store.draft, "draft A")
    }

    @MainActor
    func testIncompleteStreamKeepsPartialTextAndNeverReposts() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        stub.frames = [NativeChatEvent(name: "run.started", payload: ["run_id": "r"]),
                       NativeChatEvent(name: "assistant.delta", payload: ["run_id": "r", "message_id": "m", "delta": "partial"])]
        stub.handle = { _, _ in throw NativeChatError.http(503) }
        store.draft = "hello"
        await store.send()
        XCTAssertEqual(store.messages.last?.text, "partial")
        XCTAssertFalse(store.isStreaming)
        XCTAssertNotNil(store.errorText)
        store.draft = "again"
        await store.send()
        XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, 1)
    }

    @MainActor
    func testMimiUIEnvelopeDedupeAndFinalReadback() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        func frame(_ type: String, _ seq: Int, _ p: [String: Any]) -> NativeChatEvent {
            NativeChatEvent(name: "message", payload: ["contract": "mimi-ui/1", "type": type, "run_id": "r", "message_id": "m", "seq": seq, "payload": p])
        }
        stub.streaming = { event in
            try await event(frame("turn.started", 0, [:]))
            try await event(frame("text.delta", 1, ["delta": "hi"]))
            try await event(frame("text.delta", 1, ["delta": "hi"]))
            XCTAssertEqual(store.messages.last?.text, "hi")
            try await event(frame("turn.completed", 2, ["content": "final"]))
            XCTAssertEqual(store.messages.last?.text, "final")
        }
        stub.handle = { _, _ in ["data": [["id": "canonical", "role": "assistant", "content": "final"]]] }
        store.draft = "hello"
        await store.send()
        XCTAssertEqual(store.draft, "")
        XCTAssertEqual(store.messages.first?.id, "canonical")
        XCTAssertNil(store.errorText)
    }

    @MainActor
    func testStopWaitsForRunIDAndChecksAuthoritativeRun() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        stub.handle = { path, _ in
            if path.last == "stop" { return ["status": "stopping"] }
            if path.last == "r" { return ["status": "cancelled"] }
            return ["data": []]
        }
        stub.streaming = { event in
            await store.stop()
            XCTAssertTrue(store.isStreaming)
            try await event(NativeChatEvent(name: "run.started", payload: ["run_id": "r"]))
        }
        store.draft = "hello"
        await store.send()
        XCTAssertTrue(stub.requests.contains { $0.0 == ["target_role", "sessions", "a", "runs", "r", "stop"] })
        XCTAssertTrue(stub.requests.contains { $0.0.last == "r" && $0.1 == nil })
        XCTAssertFalse(store.isStreaming)
        XCTAssertNil(store.errorText)
    }
    @MainActor
    func testRefreshKeepsSelectionAndDraftWithoutBootstrappingAgain() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        await store.select("b")
        store.draft = "keep me"
        await store.connect(baseURL: URL(string: "https://mimi.example")!, token: "test-token")
        XCTAssertEqual(store.selectedID, "b")
        XCTAssertEqual(store.draft, "keep me")
        XCTAssertEqual(stub.requests.filter { $0.0.last == "bootstrap" }.count, 1)
    }

    @MainActor
    func testDisconnectFencesLateHistoryResponse() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        var waiting: CheckedContinuation<[String: Any], Error>?
        stub.handle = { _, _ in try await withCheckedThrowingContinuation { waiting = $0 } }
        let pending = Task { await store.select("a") }
        while waiting == nil { await Task.yield() }
        await store.connect(baseURL: nil, token: nil)
        waiting!.resume(returning: ["data": [["id": "stale", "role": "assistant", "content": "private old history"]]])
        await pending.value
        XCTAssertFalse(store.isConnected)
        XCTAssertTrue(store.messages.isEmpty)
        XCTAssertNil(store.selectedID)
    }

    @MainActor
    func testBootstrapFailureRetriesSameKeyOnRefresh() async throws {
        let stub = ChatTransportStub()
        var keys: [String] = []
        stub.handle = { path, body in
            if path.last == "bootstrap" {
                keys.append(body!["request_key"] as! String)
                if keys.count == 1 { throw NativeChatError.http(503) }
                return ["routes": []]
            }
            return ["data": []]
        }
        let store = await connected(stub)
        XCTAssertFalse(store.isConnected)
        await store.connect(baseURL: URL(string: "https://mimi.example")!, token: "test-token")
        XCTAssertTrue(store.isConnected)
        XCTAssertEqual(keys.count, 2)
        XCTAssertEqual(keys.first, keys.last)
    }

    @MainActor
    private func transportAPI() throws -> NativeChatAPI {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [ChatURLProtocol.self]
        return try NativeChatAPI(baseURL: URL(string: "https://mimi.example")!, token: "fixture-token", configuration: config)
    }

    @MainActor
    func testTransportPreservesBlankFramesAndSplitUTF8ForEveryNewline() async throws {
        defer { ChatURLProtocol.respond = nil }
        for newline in ["\n", "\r\n", "\r"] {
            let wire = "\u{feff}: comment" + newline + "event: assistant.delta" + newline +
                "data: {\"delta\":\"你好🌍\"}" + newline + newline +
                "data: {\"tail\":true}" // No delimiter: must never dispatch.
            ChatURLProtocol.respond = { _ in (200, "text/event-stream", Array(wire.utf8).map { Data([$0]) }) }
            let api = try transportAPI()
            var frames: [NativeChatEvent] = []
            try await api.stream(["test"], body: [:]) { frames.append($0) }
            XCTAssertEqual(frames.count, 1)
            XCTAssertEqual(frames.first?.name, "assistant.delta")
            XCTAssertEqual(frames.first?.payload["delta"] as? String, "你好🌍")
        }
    }

    @MainActor
    func testTransportBoundsUnterminatedLinesAndRejectsMalformedUTF8() async throws {
        defer { ChatURLProtocol.respond = nil }
        for bytes in [Data(repeating: 97, count: 2 * 1024 * 1024 + 1), Data([0xff, 10])] {
            ChatURLProtocol.respond = { _ in (200, "text/event-stream", [bytes]) }
            do {
                try await transportAPI().stream(["test"], body: [:]) { _ in XCTFail("Invalid frame dispatched") }
                XCTFail("Invalid bytes accepted")
            } catch NativeChatError.oversizedEvent { XCTAssertGreaterThan(bytes.count, 2 * 1024 * 1024) }
              catch NativeChatError.invalidResponse { XCTAssertEqual(bytes.first, 0xff) }
        }
    }

    @MainActor
    func testAPIStoreRejectedPostCanRetryButUnknownOutcomeCannot() async throws {
        defer { ChatURLProtocol.respond = nil }
        for status in [400, 401, 403, 503, 0] {
            var posts = 0
            ChatURLProtocol.respond = { request in
                let path = request.url!.path
                if path.hasSuffix("/stream") {
                    posts += 1
                    if posts == 1, status == 0 { throw URLError(.networkConnectionLost) }
                    return (posts == 1 ? status : 400, "application/json", [Data("{}".utf8)])
                }
                let json: String
                if path.hasSuffix("/bootstrap") { json = "{\"routes\":[]}" }
                else if path.hasSuffix("/sessions") { json = "{\"data\":[{\"id\":\"a\"}]}" }
                else { json = "{\"data\":[]}" }
                return (200, "application/json", [Data(json.utf8)])
            }
            let api = try transportAPI()
            let store = NativeChatStore(makeAPI: { _, _ in api })
            let base = URL(string: "https://mimi.example")!
            await store.connect(baseURL: base, token: "fixture-token")
            store.draft = "keep failed post"
            await store.sendFromComposer()
            XCTAssertEqual(store.draft, "keep failed post")
            if status == 401 || status == 403 { await store.connect(baseURL: base, token: "fixture-token") }
            await store.sendFromComposer()
            XCTAssertEqual(posts, [0, 503].contains(status) ? 1 : 2)
        }
    }

    @MainActor
    func testAPIStoreReceivesRunAndFreshHistory() async throws {
        defer { ChatURLProtocol.respond = nil }
        var posted = false
        ChatURLProtocol.respond = { request in
            if request.url!.path.hasSuffix("/stream") {
                posted = true
                let wire = "event: run.started\r\ndata: {\"run_id\":\"r\"}\r\n\r\n" +
                    "event: run.completed\r\ndata: {\"run_id\":\"r\"}\r\n\r\n"
                return (200, "text/event-stream", Array(wire.utf8).map { Data([$0]) })
            }
            let json: String
            if request.url!.path.hasSuffix("/bootstrap") { json = "{\"routes\":[]}" }
            else if request.url!.path.hasSuffix("/sessions") { json = "{\"data\":[{\"id\":\"a\"}]}" }
            else { json = posted ? "{\"data\":[{\"id\":\"m\",\"role\":\"assistant\",\"content\":\"canonical\"}]}" : "{\"data\":[]}" }
            return (200, "application/json", [Data(json.utf8)])
        }
        let api = try transportAPI()
        let store = NativeChatStore(makeAPI: { _, _ in api })
        await store.connect(baseURL: URL(string: "https://mimi.example")!, token: "fixture-token")
        store.draft = "hello"
        await store.sendFromComposer()
        XCTAssertEqual(store.draft, "")
        XCTAssertEqual(store.messages.first?.text, "canonical")
        XCTAssertNil(store.errorText)
    }

    @MainActor
    func testComposerCreationPreservesDraftAndFencesEditsAccountAndSelection() async throws {
        for change in ["none", "edit", "account", "selection", "failure"] {
            let stub = ChatTransportStub()
            stub.handle = { path, _ in path.last == "bootstrap" ? ["routes": []] : ["data": []] }
            let store = await connected(stub)
            store.draft = "original"
            var waiting: CheckedContinuation<[String: Any], Error>?
            stub.handle = { path, _ in
                if path == ["mimi_profiles", "mimi", "sessions"] {
                    return try await withCheckedThrowingContinuation { waiting = $0 }
                }
                if path.last == "sessions" { return ["data": [["id": "new"], ["id": "other"]]] }
                return ["data": []]
            }
            stub.streaming = { _ in throw NativeChatError.http(400) }
            let pending = Task { await store.sendFromComposer() }
            while waiting == nil { await Task.yield() }
            if change == "edit" { store.draft = "edited" }
            if change == "account" {
                await store.connect(baseURL: URL(string: "https://other.example")!, token: "other-fixture-token")
                store.draft = "new account draft"
            }
            if change == "selection" {
                store.sessions = [MimiChatSession(id: "other", title: "Other")]
                await store.select("other")
                store.draft = "other draft"
            }
            if change == "failure" { waiting!.resume(throwing: NativeChatError.http(400)) }
            else { waiting!.resume(returning: ["route": ["state": "active", "native_sid": "new"]]) }
            await pending.value
            XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, change == "none" ? 1 : 0)
            XCTAssertEqual(store.draft, ["edit": "edited", "account": "new account draft", "selection": "other draft"][change] ?? "original")
        }
    }

    @MainActor
    func testComposerEditsDuringCreatedSessionHistoryAreNotSentOrLost() async throws {
        let stub = ChatTransportStub()
        stub.handle = { path, _ in path.last == "bootstrap" ? ["routes": []] : ["data": []] }
        let store = await connected(stub)
        store.draft = "original"
        var waiting: CheckedContinuation<[String: Any], Error>?
        stub.handle = { path, _ in
            if path == ["mimi_profiles", "mimi", "sessions"] { return ["route": ["state": "active", "native_sid": "new"]] }
            if path.last == "sessions" { return ["data": [["id": "new"]]] }
            if path.last == "messages" { return try await withCheckedThrowingContinuation { waiting = $0 } }
            return [:]
        }
        let pending = Task { await store.sendFromComposer() }
        while waiting == nil { await Task.yield() }
        XCTAssertEqual(store.selectedID, "new")
        XCTAssertEqual(store.draft, "original")
        store.draft = "edit while history loads"
        waiting!.resume(returning: ["data": []])
        await pending.value
        XCTAssertEqual(store.draft, "edit while history loads")
        XCTAssertFalse(stub.requests.contains { $0.0.last == "stream" })
    }

    @MainActor
    func testAcceptedRunWithRejectionErrorStillRequiresReadback() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        stub.streaming = { event in
            try await event(NativeChatEvent(name: "run.started", payload: [:]))
            throw NativeChatError.http(400)
        }
        store.draft = "first"
        await store.send()
        store.draft = "second"
        await store.send()
        XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, 1)
    }

    @MainActor
    func testToolAndAssistantCaptureEnvelopesDoNotExposeRawMetadata() async throws {
        let bytes = Data([137, 80, 78, 71])
        let envelope: [String: Any] = ["content": [
            ["type": "text", "text": "private path /secret token=fixture"],
            ["type": "image", "mimeType": "image/png", "data": bytes.base64EncodedString()]
        ], "debug": "private diagnostic"]
        let raw = String(data: try JSONSerialization.data(withJSONObject: envelope), encoding: .utf8)!
        for role in ["tool", "assistant"] {
            let message = try NativeChatAPI.message(["id": "capture", "role": role, "content": raw])
            XCTAssertEqual(message.text, "截图")
            XCTAssertEqual(message.imageData, bytes)
        }
        // Matches desktop_gui._format_tool_response, including sensitive summary/meta.
        let actual: [String: Any] = ["_multimodal": true, "content": [
            ["type": "text", "text": "{\"screenshot_path\":\"/private/capture.png\",\"binding\":{\"session_id\":\"private\"}}"],
            ["type": "image_url", "image_url": ["url": "data:image/png;base64," + bytes.base64EncodedString()]]
        ], "meta": ["screenshot_path": "/private/capture.png"]]
        for role in ["tool", "assistant"] {
            let raw = String(data: try JSONSerialization.data(withJSONObject: actual), encoding: .utf8)!
            for content: Any in [actual, raw] {
                let message = try NativeChatAPI.message(["id": "actual", "role": role, "content": content])
                XCTAssertEqual(message.imageData, bytes)
                XCTAssertEqual(message.text, "截图")
            }
        }
        let remoteCapture = "{\"_multimodal\":true,\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"https://private.invalid/image?token=fixture\"}}],\"meta\":{\"screenshot_path\":\"/private/image\"}}"
        let rejected = try NativeChatAPI.message(["id": "remote", "role": "assistant", "content": remoteCapture])
        XCTAssertNil(rejected.imageData)
        XCTAssertEqual(rejected.text, "工具执行结果")
        let tool = try NativeChatAPI.message(["id": "x", "role": "tool", "content": "private raw diagnostics"])
        XCTAssertEqual(tool.text, "工具执行结果")
        let canonical = try NativeChatAPI.message(["id": "x", "role": "assistant", "content": [["type": "text", "text": "duplicated"]], "ui": ["record": ["text": "canonical"]]])
        XCTAssertEqual(canonical.text, "canonical")
    }

    @MainActor
    func testMultiAgentSSEUpdatesStoreWithoutInterruptingStreamingText() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        func frame(_ type: String, _ seq: Int, _ payload: [String: Any]) -> NativeChatEvent {
            NativeChatEvent(name: "message", payload: [
                "contract": "mimi-ui/1",
                "type": type,
                "origin_session_id": "a",
                "run_id": "r-collab",
                "message_id": "m-collab",
                "seq": seq,
                "payload": payload
            ])
        }
        stub.streaming = { event in
            try await event(frame("turn.started", 0, [:]))
            try await event(frame("collab.plan", 1, [
                "run_id": "r-collab",
                "summary": "并行检索并汇总",
                "total_count": 2,
                "completed_count": 0,
                "tasks": [
                    ["task_id": "t1", "run_id": "r-collab", "agent_name": "检索席", "status": "idle", "summary": "检索资料"],
                    ["task_id": "t2", "run_id": "r-collab", "agent_name": "写作席", "status": "thinking", "model": "gpt-5"]
                ]
            ]))
            XCTAssertEqual(store.turnActivities["r-collab"]?.tasks.count, 2)
            try await event(frame("text.delta", 2, ["delta": "正在"]))
            try await event(frame("subagent.thinking", 3, ["subagent_id": "hidden", "text": "cot"]))
            try await event(frame("collab.worker.status", 4, [
                "task_id": "t1",
                "attempt_id": "att-1",
                "run_id": "r-collab",
                "status": "done",
                "progress": "1/1"
            ]))
            // Duplicate seq 4 must be ignored; late regression seq 5 must respect terminal dominance.
            try await event(frame("collab.worker.status", 4, ["task_id": "t1", "run_id": "r-collab", "status": "blocked"]))
            try await event(frame("collab.worker.status", 5, ["task_id": "t1", "run_id": "r-collab", "status": "running"]))
            try await event(frame("text.delta", 6, ["delta": "整理中"]))
            XCTAssertEqual(store.messages.last?.text, "正在整理中")
            XCTAssertEqual(store.turnActivities["r-collab"]?.tasks.first?.status, .done)
            try await event(frame("collab.completed", 7, [
                "run_id": "r-collab",
                "status": "done",
                "total_count": 2,
                "completed_count": 2
            ]))
            try await event(frame("turn.completed", 8, ["content": "最终答复"]))
        }
        // History omits collab_runs: store must preserve live turnActivities across messages overwrite.
        stub.handle = { _, _ in ["data": [["id": "m-collab", "role": "assistant", "content": "最终答复", "run_id": "r-collab"]]] }
        store.draft = "开始协同"
        await store.send()
        XCTAssertEqual(store.messages.last?.text, "最终答复")
        XCTAssertEqual(store.turnActivityOrder, ["r-collab"])
        let card = try XCTUnwrap(store.turnActivities["r-collab"])
        XCTAssertTrue(card.isCompleted)
        XCTAssertEqual(card.completed_count, 2)
        XCTAssertEqual(card.total_count, 2)
        XCTAssertEqual(card.tasks.map(\.status), [.done, .done])
    }

    @MainActor
    func testMultiAgentHistoryHydrationFromCollabRunsAndUIBlocks() async throws {
        let stub = ChatTransportStub()
        let historyResponse: [String: Any] = [
            "collab_runs": [
                "run-cold": [
                    "run_id": "run-cold",
                    "status": "running",
                    "total_count": 1,
                    "tasks": [
                        ["task_id": "t-cold", "run_id": "run-cold", "agent_name": "离线席", "status": "running"]
                    ]
                ],
                "run-live": [
                    "run_id": "run-live",
                    "status": "running",
                    "disconnect_policy": "client_disconnect_preserves_workers",
                    "quiet": false,
                    "total_count": 1,
                    "tasks": [
                        ["task_id": "t-live", "attempt_id": "att-live", "run_id": "run-live", "phase": "RUNNING", "quiet": false, "status": "running"]
                    ]
                ]
            ],
            "data": [
                [
                    "id": "m-block",
                    "role": "assistant",
                    "content": "历史汇总",
                    "run_id": "run-block",
                    "ui": [
                        "record": [
                            "text": "历史汇总",
                            "blocks": [
                                [
                                    "type": "collab_card",
                                    "run_id": "run-block",
                                    "status": "done",
                                    "completed_count": 1,
                                    "total_count": 1,
                                    "tasks": [
                                        ["task_id": "t-block", "run_id": "run-block", "agent_name": "审计席", "status": "done", "model": "claude-sonnet"]
                                    ]
                                ]
                            ]
                        ]
                    ]
                ]
            ]
        ]
        let payload = try NativeChatAPI.historyPayload(from: historyResponse)
        XCTAssertEqual(payload.messages.first?.runID, "run-block")
        XCTAssertEqual(payload.collabRuns["run-cold"]?.tasks.first?.status, .blocked)
        XCTAssertEqual(payload.collabRuns["run-live"]?.tasks.first?.status, .running)
        XCTAssertEqual(payload.collabRuns["run-block"]?.isCompleted, true)
        XCTAssertEqual(payload.collabRuns["run-block"]?.tasks.first?.model, "claude-sonnet")

        stub.handle = { path, _ in
            if path.contains("b") { return historyResponse }
            if path.last == "bootstrap" { return ["routes": []] }
            if path.last == "sessions" { return ["data": [["id": "a", "title": "A"], ["id": "b", "title": "B"]]] }
            return ["data": []]
        }
        let store = await connected(stub)
        XCTAssertTrue(store.turnActivities.isEmpty)
        await store.select("b")
        XCTAssertEqual(store.turnActivities["run-cold"]?.tasks.first?.status, .blocked)
        XCTAssertEqual(store.turnActivities["run-live"]?.tasks.first?.status, .running)
        XCTAssertEqual(store.turnActivities["run-block"]?.isCompleted, true)
        await store.select("a")
        XCTAssertTrue(store.turnActivities.isEmpty)
    }

    @MainActor
    func testMultiAgentStopSettlesActiveTasksAndPreservesCard() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        stub.handle = { path, _ in
            if path.last == "stop" { return ["status": "stopping"] }
            if path.last == "r-stop" { return ["status": "cancelled"] }
            return ["data": []]
        }
        stub.streaming = { event in
            try await event(NativeChatEvent(name: "run.started", payload: ["run_id": "r-stop"]))
            try await event(NativeChatEvent(name: "collab.plan", payload: [
                "run_id": "r-stop",
                "total_count": 1,
                "tasks": [["task_id": "t-stop", "run_id": "r-stop", "status": "running"]]
            ]))
            await store.stop()
        }
        store.draft = "stop test"
        await store.send()
        XCTAssertEqual(store.turnActivities["r-stop"]?.isCompleted, true)
        XCTAssertEqual(store.turnActivities["r-stop"]?.tasks.first?.status, .cancelled)
    }

}

extension NativeChatTests {
    @MainActor
    func testNativeGenUIProjectsHistoryFencesAndStructuredBlocks() throws {
        let markup = """
        <Card title="Summary & status">
          <Table cols="Name|Count"><Tr hl>In flight|4</Tr></Table>
          <DataList layout="kv"><DataItem label="Owner" value="Mimi"/></DataList>
          <Form><TextInput name="notes"/><NumberInput name="count" value={4}/></Form>
          <Stat label="Jobs" value="4"/><Status status="ready"/>
          <Actions><Button turn="Show jobs" primary>Details</Button></Actions>
          <MediaList><Image ref="asset:jobs" alt="Jobs chart"/></MediaList>
        </Card>
        """
        let fenced = "Summary text\n```mimi-ui\n" + markup + "\n```\nEnd"
        let message = try NativeChatAPI.message([
            "id": 10, "role": "assistant", "content": fenced, "session_id": "a",
            "display_metadata": ["mimi_media_evidence_v1": [
                "schema": "mimi_media_evidence_v1", "bindings": [
                    "asset:jobs": ["ref": "asset:jobs", "kind": "image", "verified": true, "status": "active",
                                   "scope": ["session_id": "a"], "image_url": "https://example.com/jobs.png"],
                    "asset:other": ["ref": "asset:other", "kind": "image", "verified": true, "status": "active",
                                    "scope": ["session_id": "b"], "image_url": "https://example.com/private.png"]
                ]
            ]],
            "ui": ["record": ["blocks": [
                ["block_id": "ui_0", "raw_markup": markup],
                ["type": "table", "columns": ["A", "B"], "rows": [[1, "two"]]],
                ["type": "collab_card", "run_id": "r"]
            ]]]
        ])
        XCTAssertEqual(message.presentation.text, "Summary text\n\nEnd")
        XCTAssertEqual(message.presentation.blocks.count, 2)
        let card = try XCTUnwrap(message.presentation.blocks.first?.nodes.first)
        XCTAssertEqual(card.label, "Summary & status")
        XCTAssertEqual(card.children.map(\.kind), [.table, .keyValues, .form, .metric, .status, .actions, .mediaList])
        XCTAssertEqual(card.children[0].children.first?.content, "In flight|4")
        XCTAssertEqual(card.children[2].children.map(\.kind), [.textInput, .numberInput])
        XCTAssertEqual(card.children[5].children.first?.first("turn"), "Show jobs")
        XCTAssertEqual(card.children[6].children.first?.first("ref"), "asset:jobs")
        XCTAssertTrue(message.actionText.contains("Owner"))
        XCTAssertEqual(message.genUIReferences["asset:jobs"]?.image?.absoluteString, "https://example.com/jobs.png")
        XCTAssertNil(message.genUIReferences["asset:other"])
        XCTAssertEqual(message.presentation.blocks[1].nodes[0].children[0].content, "1|two")
        XCTAssertTrue(NativeGenUIBlock.extract(from: "````text\n\(fenced)\n````").blocks.isEmpty)
        XCTAssertTrue(NativeGenUIBlock.extract(from: "```mimi-ui\n<Card/>").blocks.isEmpty)
    }

    @MainActor
    func testGenUIEventsReachAssistantMessageDuringStreaming() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        store.draft = "show stats"
        stub.streaming = { emit in
            try await emit(.init(name: "run.started", payload: ["run_id": "r"]))
            try await emit(.init(name: "genui.block", payload: [
                "contract": "mimi-ui/1", "type": "genui.block", "run_id": "r", "message_id": "wire",
                "payload": ["markup": "<Stat label='Count' value='42'/>"]
            ]))
            let card = try XCTUnwrap(store.messages.last?.presentation.blocks.first?.nodes.first)
            XCTAssertEqual(card.kind, .metric)
            XCTAssertEqual(card.value, "42")
            try await emit(.init(name: "run.completed", payload: ["run_id": "r"]))
        }
        await store.send()
    }

    @MainActor
    func testQueueAndSteerTransportUsesExactHTTPRoutes() async throws {
        let api = try transportAPI()
        defer { ChatURLProtocol.respond = nil }
        ChatURLProtocol.respond = { request in
            let path = request.url!.path
            let target = "/api/features/target_role/sessions/a"
            let response: [String: Any]
            switch (request.httpMethod, path) {
            case ("GET", target + "/queue"):
                response = ["session_id": "a", "items": [], "active_status": "running", "active_run_id": "r"]
            case ("POST", target + "/queue"):
                XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
                response = ["session_id": "a", "item": ["queue_id": "q", "status": "queued", "request_key": "key"]]
            case ("DELETE", target + "/queue/q"):
                XCTAssertNil(request.value(forHTTPHeaderField: "Content-Type"))
                response = ["session_id": "a", "cancelled": true, "item": ["queue_id": "q", "status": "cancelled"]]
            case ("DELETE", target + "/queue"):
                XCTAssertEqual(request.url?.query, "all=true")
                response = ["session_id": "a", "cancelled_count": 0]
            case ("POST", target + "/runs/r/steer"):
                XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
                response = ["run_id": "r", "accepted": true, "confirmed": true, "consumed": true]
            default:
                XCTFail("Unexpected request \(request.httpMethod ?? "") \(path)")
                throw NativeChatError.invalidResponse
            }
            return (200, "application/json", [try JSONSerialization.data(withJSONObject: response)])
        }
        let snapshot = try await api.queue("a")
        XCTAssertEqual(snapshot.activeRunID, "r")
        let item = try await api.enqueue("a", body: ["message": "next"], key: "key")
        XCTAssertEqual(item.id, "q")
        try await api.deleteQueue("a", item: item.id)
        try await api.deleteQueue("a")
        try await api.steer("a", run: "r", text: "adjust", key: "steer-key")
    }

    @MainActor
    func testTypingDuringRunQueuesAndSteersWithoutImplicitStopAndRetainsRejectedDraft() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        var queue: [[String: Any]] = []
        var attempts: [String] = []
        var active = true
        stub.handle = { path, body in
            switch path.last {
            case "queue":
                if let body {
                    let key = try XCTUnwrap(body["request_key"] as? String)
                    XCTAssertEqual(body["message"] as? String, "next")
                    XCTAssertEqual(body["mode"] as? String, "queue")
                    let item = ["queue_id": "q", "status": "queued", "text": body["message"] as? String ?? "", "request_key": key]
                    queue = [item]
                    return ["session_id": "a", "item": item]
                }
                var snapshot: [String: Any] = ["session_id": "a", "active_status": active ? "running" : "idle", "items": queue]
                if active { snapshot["active_run_id"] = "r" }
                return snapshot
            case "steer":
                attempts.append(try XCTUnwrap(body?["request_key"] as? String))
                XCTAssertEqual(body?["text"] as? String, "adjust")
                return ["run_id": "r", "accepted": true, "confirmed": true, "consumed": attempts.count > 1]
            case "messages": return ["data": []]
            default: throw NativeChatError.invalidResponse
            }
        }
        stub.handleRequest = { path, method, _, _ in
            XCTAssertEqual(path, ["target_role", "sessions", "a", "queue", "q"])
            XCTAssertEqual(method, "DELETE")
            queue = []
            return ["session_id": "a", "cancelled": true, "item": ["queue_id": "q", "status": "cancelled"]]
        }
        store.draft = "first"
        stub.streaming = { emit in
            try await emit(.init(name: "run.started", payload: ["run_id": "r"]))
            XCTAssertTrue(store.isStreaming)
            XCTAssertEqual(store.activeRunId, "r")
            store.draft = "adjust"
            await store.steerActiveRun()
            XCTAssertEqual(store.draft, "adjust")
            await store.steerActiveRun()
            XCTAssertEqual(store.draft, "")
            XCTAssertEqual(attempts.first, attempts.last)
            store.draft = "next"
            await store.enqueueMessage()
            XCTAssertEqual(store.queuedMessages.map(\.text), ["next"])
            XCTAssertEqual(store.draft, "")
            XCTAssertTrue(store.isStreaming)
            await store.deleteQueuedMessage("q")
            XCTAssertTrue(store.queuedMessages.isEmpty)
            active = false
            try await emit(.init(name: "run.completed", payload: ["run_id": "r"]))
        }
        await store.send()
        XCTAssertFalse(store.isStreaming)
        XCTAssertNil(store.activeRunId)
        XCTAssertFalse(stub.requests.contains { $0.0.last == "stop" })
    }

    @MainActor
    func testAttachmentUploadRetryDeleteAndBindToCanonicalUserMessage() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        var uploads: [String] = []
        var history: [[String: Any]] = []
        let refFor: (String) -> [String: Any] = { key in
            ["sha256": "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
             "source_ref": ["session_id": "a", "request_key": key], "mime": "text/plain"]
        }
        stub.handleRequest = { path, method, query, _ in
            XCTAssertEqual(path, ["attachments", "policy"])
            XCTAssertEqual(method, "GET")
            XCTAssertEqual(query, [.init(name: "session_id", value: "a")])
            return ["allowed_mimes": ["text/plain"], "max_bytes": 1024]
        }
        stub.handle = { path, body in
            switch path.last {
            case "upload":
                let key = try XCTUnwrap(body?["request_key"] as? String)
                uploads.append(key)
                XCTAssertEqual(body?["original_name"] as? String, "draft.txt")
                XCTAssertEqual(body?["declared_mime"] as? String, "text/plain")
                XCTAssertEqual(body?["content_base64"] as? String, "aGVsbG8=")
                if uploads.count == 1 {
                    XCTAssertEqual(store.pendingAttachments.first?.phase, .uploading)
                    throw NativeChatError.http(400)
                }
                return ["session_id": "a", "request_key": key, "status": "registered", "material_ref": refFor(key)]
            case "cancel":
                return ["session_id": "a", "request_key": try XCTUnwrap(body?["request_key"]), "status": "cancelled"]
            case "messages": return ["data": history]
            case "bind":
                let key = try XCTUnwrap(uploads.last)
                XCTAssertEqual(body?["request_keys"] as? [String], [key])
                XCTAssertEqual(body?["message_id"] as? String, "91")
                return ["session_id": "a", "message_id": "91", "attachments": [["request_key": key, "status": "bound"]]]
            default: return [:]
            }
        }
        let bytes = Data("hello".utf8)
        await store.addAttachment(data: bytes, name: "draft.txt", mime: "text/plain", scope: store.attachmentScope)
        let file = try XCTUnwrap(store.pendingAttachments.first)
        guard case .failed = file.phase else { return XCTFail("Expected failure") }
        XCTAssertFalse(store.canSubmit)
        await store.retryAttachment(file.id)
        XCTAssertEqual(uploads, [file.id, file.id])
        XCTAssertEqual(store.pendingAttachments.first?.phase, .ready)
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.url.path))
        await store.deleteAttachment(file.id)
        XCTAssertTrue(store.pendingAttachments.isEmpty)
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.url.path))

        await store.addAttachment(data: bytes, name: "draft.txt", mime: "text/plain", scope: store.attachmentScope)
        let next = try XCTUnwrap(store.pendingAttachments.first)
        let encoded = try JSONSerialization.data(withJSONObject: [refFor(next.id)])
        history = [["id": 91, "role": "user", "content": "please read\n\n```mimi-materials\n" +
                    String(decoding: encoded, as: UTF8.self) + "\n```"]]
        stub.frames = [.init(name: "run.started", payload: ["run_id": "r"]),
                       .init(name: "run.completed", payload: ["run_id": "r"])]
        store.draft = "please read"
        await store.send()
        let posted = try XCTUnwrap(stub.requests.last(where: { $0.0.last == "stream" })?.1)
        let attachments = try XCTUnwrap(posted["attachments"] as? [[String: Any]])
        XCTAssertEqual(attachments.first?["request_key"] as? String, next.id)
        XCTAssertEqual((attachments.first?["material_ref"] as? [String: Any])?["mime"] as? String, "text/plain")
        XCTAssertTrue(store.pendingAttachments.isEmpty)
        XCTAssertEqual(stub.requests.filter { $0.0.last == "bind" }.count, 1)
        XCTAssertEqual(store.messages.first?.text, "please read")
    }

    @MainActor
    func testQuoteEditRegenerateAndVersionedRatingsUseCanonicalMessages() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        let history = try [
            NativeChatAPI.message(["id": 40, "role": "user", "content": "Original prompt", "run_id": "r"]),
            NativeChatAPI.message(["id": 41, "role": "user", "content": "Another prompt", "run_id": "other"]),
            NativeChatAPI.message(["id": 42, "role": "assistant", "content": "First\nSecond", "run_id": "r", "session_id": "effective"])
        ]
        store.messages = history
        let reply = history[2]
        var version = 2
        var rating: Any = "down"
        stub.handleRequest = { path, method, query, _ in
            XCTAssertEqual(path, ["chat_feedback", "ratings"])
            XCTAssertEqual(method, "GET")
            XCTAssertEqual(query, [.init(name: "session_id", value: "effective"), .init(name: "message_id", value: "42")])
            return ["feedback": [["session_id": "effective", "message_id": "42", "version": version, "rating": rating]]]
        }
        stub.handle = { path, body in
            if path.last == "rating" {
                XCTAssertEqual(body?["session_id"] as? String, "effective")
                XCTAssertEqual(body?["message_id"] as? String, "42")
                XCTAssertEqual(body?["expected_version"] as? Int, version)
                rating = try XCTUnwrap(body?["rating"])
                version += 1
                return ["request_key": try XCTUnwrap(body?["request_key"]), "applied": true,
                        "feedback": ["session_id": "effective", "message_id": "42", "version": version, "rating": rating]]
            }
            return path.last == "messages" ? ["data": []] : [:]
        }
        await store.rateMessage(reply, value: "up")
        XCTAssertEqual(store.ratingValue(reply), "up")
        await store.rateMessage(reply, value: "up")
        XCTAssertNil(store.ratingValue(reply))
        XCTAssertTrue(rating is NSNull)

        store.quoteMessage(reply)
        XCTAssertEqual(store.quote, "> First\n> Second")
        store.editMessage(history[0])
        XCTAssertEqual(store.draft, "Original prompt")
        store.draft = "Edited"
        stub.frames = [.init(name: "run.started", payload: ["run_id": "next"]),
                       .init(name: "run.completed", payload: ["run_id": "next"])]
        await store.send()
        let edit = try XCTUnwrap(stub.requests.last(where: { $0.0.last == "stream" })?.1)
        XCTAssertEqual(edit["message"] as? String, "Edited")
        XCTAssertEqual(edit["quote"] as? String, "> First\n> Second")
        XCTAssertNil(store.quote)

        store.messages = history
        store.draft = "Unrelated draft"
        await store.regenerateMessage(reply)
        let regenerate = try XCTUnwrap(stub.requests.last(where: { $0.0.last == "stream" })?.1)
        XCTAssertEqual(regenerate["message"] as? String, "Original prompt")
        XCTAssertEqual(store.draft, "Unrelated draft")
    }

    @MainActor
    func testRefreshDuringActiveStreamPreservesLiveTranscriptWithoutWiping() async throws {
        let stub = ChatTransportStub()
        let store = await connected(stub)
        stub.handle = { path, _ in
            if path.last == "sessions" {
                return ["data": [["id": "a", "title": "A"], ["id": "mac-new", "title": "Mac Session"]]]
            }
            if path.last == "messages" {
                return ["data": [["id": "m-final", "role": "assistant", "content": "done"]]]
            }
            return ["session_id": "a", "active_status": "idle", "items": []]
        }
        stub.streaming = { emit in
            try await emit(.init(name: "run.started", payload: ["run_id": "r-live"]))
            try await emit(.init(name: "assistant.delta", payload: ["run_id": "r-live", "message_id": "m-live", "delta": "streaming"]))
            await store.refresh()
            XCTAssertTrue(store.sessions.contains(where: { $0.id == "mac-new" }))
            XCTAssertEqual(store.messages.last?.text, "streaming")
            try await emit(.init(name: "run.completed", payload: ["run_id": "r-live"]))
        }
        store.draft = "hello from ios"
        await store.send()
        XCTAssertEqual(store.messages.last?.text, "done")
    }

    @MainActor
    func testSameSessionRefreshPreservesMessagesOnTransientErrorAndUpdatesOnRecovery() async throws {
        let stub = ChatTransportStub()
        var failHistory = false
        var remoteMessages: [[String: Any]] = [["id": "m1", "role": "user", "content": "from mac"]]
        stub.handle = { path, _ in
            if path.last == "bootstrap" { return ["routes": []] }
            if path.last == "sessions" { return ["data": [["id": "a", "title": "Shared"]]] }
            if path.last == "messages" {
                if failHistory { throw URLError(.networkConnectionLost) }
                return ["data": remoteMessages]
            }
            if path.last == "queue" { return ["session_id": "a", "active_status": "idle", "items": []] }
            return [:]
        }
        let store = await connected(stub)
        XCTAssertEqual(store.messages.map(\.text), ["from mac"])

        failHistory = true
        await store.refresh()
        XCTAssertEqual(store.messages.map(\.text), ["from mac"])
        XCTAssertNotNil(store.errorText)

        failHistory = false
        remoteMessages.append(["id": "m2", "role": "assistant", "content": "mac reply"])
        await store.refresh()
        XCTAssertEqual(store.messages.map(\.text), ["from mac", "mac reply"])
        XCTAssertNil(store.errorText)
    }

    @MainActor
    func testReconnectAfterUncertainDropClearsLockOnlyAfterAuthoritativeIdleReadback() async throws {
        let stub = ChatTransportStub()
        var queueStatus = "running"
        var activeRun: String? = "r-lost"
        var runStatusCode = 404
        var messages: [[String: Any]] = [["id": "m1", "role": "user", "content": "mac seed"]]
        stub.handle = { path, _ in
            if path.last == "bootstrap" { return ["routes": []] }
            if path.last == "sessions" { return ["data": [["id": "a", "title": "Shared"]]] }
            if path.last == "messages" { return ["data": messages] }
            if path.last == "r-lost" {
                if runStatusCode == 404 { throw NativeChatError.http(404) }
                return ["status": "running"]
            }
            if path.last == "queue" {
                var snap: [String: Any] = ["session_id": "a", "active_status": queueStatus, "items": []]
                if let activeRun { snap["active_run_id"] = activeRun }
                return snap
            }
            return [:]
        }
        let store = await connected(stub)
        // Simulate stream disconnect after run_id was received, before terminal event.
        stub.streaming = { emit in
            try await emit(.init(name: "run.started", payload: ["run_id": "r-lost"]))
            throw URLError(.networkConnectionLost)
        }
        store.draft = "ios action"
        await store.send()
        XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, 1)

        // Immediate retry without reconnect must still be blocked (zero duplicate POST).
        store.draft = "duplicate attempt"
        await store.send()
        XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, 1)

        // Reconnect while server still reports running: lock stays set even if run record returned 404.
        await store.refresh()
        XCTAssertNotNil(store.errorText)
        await store.send()
        XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, 1)

        // Server settles to idle and persists the turn: refresh clears the lock cleanly.
        queueStatus = "idle"
        activeRun = nil
        messages.append(["id": "m2", "role": "user", "content": "ios action"])
        await store.refresh()
        XCTAssertNil(store.errorText)
        XCTAssertEqual(store.messages.map(\.id), ["m1", "m2"])

        // Next intentional send now succeeds.
        stub.streaming = { emit in
            try await emit(.init(name: "run.started", payload: ["run_id": "r-next"]))
            try await emit(.init(name: "run.completed", payload: ["run_id": "r-next"]))
        }
        store.draft = "follow up"
        await store.send()
        XCTAssertEqual(stub.requests.filter { $0.0.last == "stream" }.count, 2)
    }

    func testAdaptiveLayoutMetricsAndWorkspaceDestinationRouting() {
        XCTAssertEqual(NativeChatLayoutMetrics.iPadSidebarWidth, 280)
        XCTAssertEqual(NativeChatLayoutMetrics.readingColumnMaxWidth, 680)
        XCTAssertEqual(NativeChatLayoutMetrics.headerHeight, 50)

        // iPad portrait/landscape regular size class uses persistent dual-column split view.
        XCTAssertTrue(NativeChatLayoutMetrics.isWide(width: 834, horizontalIsCompact: false, verticalIsCompact: false))
        XCTAssertTrue(NativeChatLayoutMetrics.isWide(width: 680, horizontalIsCompact: false, verticalIsCompact: false))
        // Compact iPhone portrait/landscape or narrow iPad Slide Over uses full-bleed mobile layout.
        XCTAssertFalse(NativeChatLayoutMetrics.isWide(width: 393, horizontalIsCompact: true, verticalIsCompact: false))
        XCTAssertFalse(NativeChatLayoutMetrics.isWide(width: 679, horizontalIsCompact: false, verticalIsCompact: false))
        XCTAssertFalse(NativeChatLayoutMetrics.isWide(width: 852, horizontalIsCompact: false, verticalIsCompact: true))

        // iPhone slide-over drawer is 82% width capped at 320pt.
        XCTAssertEqual(NativeChatLayoutMetrics.drawerWidth(for: 375), 375 * 0.82, accuracy: 0.001)
        XCTAssertEqual(NativeChatLayoutMetrics.drawerWidth(for: 430), 320, accuracy: 0.001)

        // Deep links map cleanly to unified workspace destinations.
        XCTAssertEqual(MimiWorkspaceDestination.from(deepLink: URL(string: "mimi://settings/capabilities")!), .capabilities)
        XCTAssertEqual(MimiWorkspaceDestination.from(deepLink: URL(string: "mimi://settings/plugins")!), .capabilities)
        XCTAssertEqual(MimiWorkspaceDestination.from(deepLink: URL(string: "mimi://workshop")!), .workshop)
        XCTAssertEqual(MimiWorkspaceDestination.from(deepLink: URL(string: "mimi://library")!), .library)
        XCTAssertEqual(MimiWorkspaceDestination.from(deepLink: URL(string: "mimi://settings/migration")!), .chat)
    }
}

import Foundation
import CryptoKit

struct MimiChatSession: Identifiable, Equatable {
    let id: String
    var title: String
}

struct MimiChatMessage: Identifiable, Equatable {
    let id: String
    var role: String
    var text: String
    var imageData: Data? = nil
    var runID: String? = nil
}

struct MimiHistoryPayload: Equatable {
    var messages: [MimiChatMessage]
    var collabRuns: [String: MultiAgentTurnCard]
    var runOrder: [String]
}

enum NativeChatError: LocalizedError {
    case invalidConnection, invalidResponse, http(Int), incompleteStream, oversizedEvent
    var errorDescription: String? {
        switch self {
        case .invalidConnection: return "需要有效的 HTTPS 服务地址和访问令牌。"
        case .invalidResponse: return "服务响应格式不正确。"
        case .http(let status): return "服务请求失败（HTTP \(status)）。"
        case .incompleteStream: return "连接中断，运行结果尚未确认；请刷新回读，勿重复发送。"
        case .oversizedEvent: return "流式事件超过大小限制。"
        }
    }
}

struct NativeChatEvent {
    var name: String
    var payload: [String: Any]
}

// Only complete, blank-line-terminated frames are dispatched, just like the web parser.
struct NativeSSEParser {
    private var name = "message"
    private var data: [String] = []
    private var size = 0
    private var firstLine = true
    mutating func consume(_ input: String) throws -> NativeChatEvent? {
        var line = input
        if firstLine { firstLine = false; if line.first == "\u{feff}" { line.removeFirst() } }
        if line.isEmpty {
            defer { name = "message"; data = []; size = 0 }
            guard !data.isEmpty else { return nil }
            guard let bytes = data.joined(separator: "\n").data(using: .utf8),
                  let object = try JSONSerialization.jsonObject(with: bytes) as? [String: Any] else {
                throw NativeChatError.invalidResponse
            }
            return NativeChatEvent(name: name, payload: object)
        }
        size += line.utf8.count
        guard size <= 2 * 1024 * 1024 else { throw NativeChatError.oversizedEvent }
        if line.hasPrefix(":") { return nil }
        let parts = line.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
        var value = parts.count > 1 ? String(parts[1]) : ""
        if value.first == " " { value.removeFirst() }
        if parts[0] == "event" { name = value }
        if parts[0] == "data" { data.append(value) }
        return nil
    }
}

// Frame raw bytes: AsyncBytes.lines discards the empty lines SSE depends on.
// Decode only after a whole line, so split UTF-8 scalars survive network chunks.
struct NativeSSEFramer {
    private var line: [UInt8] = []
    private var skipLF = false
    private var parser = NativeSSEParser()

    mutating func consume(_ byte: UInt8) throws -> NativeChatEvent? {
        if skipLF {
            skipLF = false
            if byte == 10 { return nil }
        }
        if byte == 13 || byte == 10 {
            skipLF = byte == 13
            guard let text = String(bytes: line, encoding: .utf8) else { throw NativeChatError.invalidResponse }
            line.removeAll(keepingCapacity: true)
            return try parser.consume(text)
        }
        guard line.count < 2 * 1024 * 1024 else { throw NativeChatError.oversizedEvent }
        line.append(byte)
        return nil
    }
}

@MainActor
protocol NativeChatTransport: AnyObject {
    func json(_ path: [String], body: [String: Any]?) async throws -> [String: Any]
    func stream(_ path: [String], body: [String: Any], event: @escaping @MainActor (NativeChatEvent) async throws -> Void) async throws
}

// Refuse every redirect, including same-origin redirects: never replay bearer POSTs.
private final class NativeChatRedirectGuard: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
final class NativeChatAPI: NativeChatTransport {
    private let baseURL: URL
    private let token: String
    private let session: URLSession
    private let redirectGuard = NativeChatRedirectGuard()

    static func validate(baseURL: URL, token: String) -> Bool {
        guard let c = URLComponents(url: baseURL, resolvingAgainstBaseURL: false),
              c.scheme?.lowercased() == "https", let host = c.host, !host.isEmpty,
              c.user == nil, c.password == nil, c.query == nil, c.fragment == nil,
              c.path.isEmpty || c.path == "/", (c.port == nil || (1...65535).contains(c.port!)),
              !token.isEmpty, token.utf8.count <= 8192 else { return false }
        return token.unicodeScalars.allSatisfy { $0.value >= 33 && $0.value <= 126 }
    }

    init(baseURL: URL, token: String, configuration: URLSessionConfiguration = .ephemeral) throws {
        guard Self.validate(baseURL: baseURL, token: token) else { throw NativeChatError.invalidConnection }
        self.baseURL = baseURL
        self.token = token
        let config = configuration.copy() as! URLSessionConfiguration
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 60
        config.timeoutIntervalForResource = 600
        session = URLSession(configuration: config, delegate: redirectGuard, delegateQueue: nil)
    }

    deinit { session.invalidateAndCancel() }

    func request(_ path: [String], body: [String: Any]?, streaming: Bool = false) throws -> URLRequest {
        // Encode each identifier as a single segment. Dots cannot traverse the API root.
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-_"))
        guard !path.isEmpty, path.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }) else {
            throw NativeChatError.invalidResponse
        }
        let encoded = try path.map { part -> String in
            guard let result = part.addingPercentEncoding(withAllowedCharacters: allowed) else { throw NativeChatError.invalidResponse }
            return result
        }.joined(separator: "/")
        var c = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)!
        c.percentEncodedPath = "/api/features/" + encoded
        guard let url = c.url else { throw NativeChatError.invalidResponse }
        var req = URLRequest(url: url)
        req.httpMethod = body == nil ? "GET" : "POST"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("1", forHTTPHeaderField: "X-Mimi-CSRF")
        var origin = URLComponents()
        origin.scheme = c.scheme; origin.host = c.host; origin.port = c.port
        req.setValue(origin.string, forHTTPHeaderField: "Origin")
        req.setValue(streaming ? "text/event-stream" : "application/json", forHTTPHeaderField: "Accept")
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        return req
    }

    private func check(_ response: URLResponse, streaming: Bool = false) throws {
        guard let http = response as? HTTPURLResponse else { throw NativeChatError.invalidResponse }
        guard (200..<300).contains(http.statusCode) else { throw NativeChatError.http(http.statusCode) }
        let type = http.value(forHTTPHeaderField: "Content-Type")?.lowercased() ?? ""
        guard type.hasPrefix(streaming ? "text/event-stream" : "application/json") else { throw NativeChatError.invalidResponse }
    }

    func json(_ path: [String], body: [String: Any]? = nil) async throws -> [String: Any] {
        let (data, response) = try await session.data(for: request(path, body: body))
        try check(response)
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw NativeChatError.invalidResponse }
        return obj
    }

    func stream(_ path: [String], body: [String: Any], event: @escaping @MainActor (NativeChatEvent) async throws -> Void) async throws {
        let (bytes, response) = try await session.bytes(for: request(path, body: body, streaming: true))
        try check(response, streaming: true)
        var framer = NativeSSEFramer()
        for try await byte in bytes {
            try Task.checkCancellation()
            if let frame = try framer.consume(byte) { try await event(frame) }
        }
    }

    static func historyPayload(from response: [String: Any]) throws -> MimiHistoryPayload {
        guard let rows = response["data"] as? [[String: Any]] else { throw NativeChatError.invalidResponse }
        let messages = try historyMessages(rows)
        var rawRuns: [[String: Any]] = []
        var runOrder: [String] = []

        func appendRuns(_ candidate: Any?) {
            if let array = candidate as? [[String: Any]] {
                for item in array {
                    rawRuns.append(item)
                    if let rid = item["run_id"] as? String, !rid.isEmpty, !runOrder.contains(rid) {
                        runOrder.append(rid)
                    }
                }
            } else if let map = candidate as? [String: Any] {
                let entries: [(String, [String: Any])] = map.compactMap { key, value in
                    guard var dict = value as? [String: Any] else { return nil }
                    if (dict["run_id"] as? String)?.isEmpty ?? true {
                        dict["run_id"] = key
                    }
                    return (key, dict)
                }.sorted { lhs, rhs in
                    let lts = (lhs.1["updated_at"] as? Double) ?? (lhs.1["updated_at"] as? Int).map(Double.init) ?? 0
                    let rts = (rhs.1["updated_at"] as? Double) ?? (rhs.1["updated_at"] as? Int).map(Double.init) ?? 0
                    if lts != rts { return lts < rts }
                    return lhs.0 < rhs.0
                }
                for (key, dict) in entries {
                    rawRuns.append(dict)
                    let rid = (dict["run_id"] as? String) ?? key
                    if !rid.isEmpty, !runOrder.contains(rid) {
                        runOrder.append(rid)
                    }
                }
            }
        }

        appendRuns(response["collab_runs"])
        for row in rows {
            appendRuns(row["collab_runs"])
            if let displayMeta = row["display_metadata"] as? [String: Any] {
                appendRuns(displayMeta["mimi_collab_runs_v1"])
            }
            if let record = (row["ui"] as? [String: Any])?["record"] as? [String: Any],
               let blocks = record["blocks"] as? [[String: Any]] {
                for block in blocks where block["type"] as? String == "collab_card" {
                    var normalized = block
                    if (normalized["run_id"] as? String)?.isEmpty ?? true,
                       let rowRunID = (row["run_id"] as? String) ?? (record["run_id"] as? String) {
                        normalized["run_id"] = rowRunID
                    }
                    appendRuns([normalized])
                }
            }
        }

        let hydrated = MultiAgentActivityReducer.hydrateFromHistory(rawRuns)
        let orderedKeys = runOrder.filter { hydrated[$0] != nil } + hydrated.keys.filter { !runOrder.contains($0) }.sorted()
        return MimiHistoryPayload(messages: messages, collabRuns: hydrated, runOrder: orderedKeys)
    }

    // A native screenshot block may be referenced later in the same assistant turn.
    // Only fold matching, server-supplied image bytes. Leave ordinary Markdown intact.
    static func historyMessages(_ rows: [[String: Any]]) throws -> [MimiChatMessage] {
        var messages = try rows.map(message)
        var captures: [String: [Int]] = [:]
        let block = try NSRegularExpression(pattern: #"(?s)`{3}mimi-ui\s*<Image\s+[^<>]*?ref="(guishot:[0-9a-f]{16})"[^<>]*?/>\s*`{3}"#)
        for index in messages.indices {
            let item = messages[index]
            if item.role == "user" { captures.removeAll(); continue }
            if item.role == "tool", rows[index]["tool_name"] as? String == "desktop_gui", let bytes = item.imageData {
                let digest = SHA256.hash(data: bytes).prefix(8).map { String(format: "%02x", $0) }.joined()
                captures["guishot:" + digest, default: []].append(index)
            }
            guard item.role == "assistant", item.imageData == nil else { continue }
            let source = item.text as NSString
            let matches = block.matches(in: item.text, range: NSRange(location: 0, length: source.length))
            guard matches.count == 1, let match = matches.first,
                  let origins = captures.removeValue(forKey: source.substring(with: match.range(at: 1))),
                  let origin = origins.last else { continue }
            messages[index].imageData = messages[origin].imageData
            messages[index].text = source.replacingCharacters(in: match.range, with: "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            for pos in origins { messages[pos].imageData = nil; messages[pos].text = "" }
        }
        return messages
    }

    static func message(_ row: [String: Any]) throws -> MimiChatMessage {
        guard let rawID = row["id"], let role = row["role"] as? String else { throw NativeChatError.invalidResponse }
        let content = row["content"]
        let record = (row["ui"] as? [String: Any])?["record"] as? [String: Any]
        var text = record?["text"] as? String ?? content as? String ?? ""
        var image: Data?
        var blocks = record?["blocks"] as? [[String: Any]] ?? content as? [[String: Any]] ?? []
        // Tool capture results may be JSON strings in persisted tool/assistant rows.
        // Inspect only the image envelope, never expose raw tool diagnostics/paths.
        var capture = content as? [String: Any]
        if let raw = content as? String, raw.utf8.count <= 12 * 1024 * 1024,
           let bytes = raw.data(using: .utf8) {
            capture = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any]
        }
        if let capture {
            blocks += capture["content"] as? [[String: Any]] ?? []
            image = inlineImage(capture["screenshot"] as? String)
        }
        for block in blocks {
            if record?["text"] == nil, !(content is String),
               block["type"] as? String == "text", let value = block["text"] as? String,
               role != "tool" {
                // Capture text blocks contain serialized binding/path metadata.
                let object = value.data(using: .utf8).flatMap { (try? JSONSerialization.jsonObject(with: $0)) as? [String: Any] }
                if object?["screenshot_path"] == nil, object?["binding"] == nil, object?["artifact_id"] == nil { text += value }
            }
            if block["type"] as? String == "image_url" {
                let url = (block["image_url"] as? [String: Any])?["url"] as? String ?? block["image_url"] as? String
                image = image ?? inlineImage(url)
            }
            if block["type"] as? String == "image" {
                let source = block["source"] as? [String: Any]
                let mime = block["mimeType"] as? String ?? source?["media_type"] as? String
                let data = block["data"] as? String ?? source?["data"] as? String
                if let mime, let data { image = image ?? inlineImage("data:\(mime);base64,\(data)") }
            }
        }
        image = image ?? inlineImage(row["screenshot"] as? String)
        let captureEnvelope = capture?["_multimodal"] as? Bool == true ||
            (capture != nil && blocks.contains { ["image", "image_url"].contains($0["type"] as? String ?? "") })
        if role == "tool" || (captureEnvelope && record?["text"] == nil) {
            text = image == nil ? "工具执行结果" : "截图"
        }
        let collabBlockRunID = blocks.first(where: { $0["type"] as? String == "collab_card" })?["run_id"] as? String
        let rowRunID = (row["run_id"] as? String) ?? (record?["run_id"] as? String) ?? collabBlockRunID
        return MimiChatMessage(id: String(describing: rawID), role: role, text: text, imageData: image, runID: rowRunID)
    }

    static func inlineImage(_ value: String?) -> Data? {
        guard let value, value.utf8.count <= 12 * 1024 * 1024,
              let comma = value.firstIndex(of: ","),
              ["data:image/png;base64", "data:image/jpeg;base64", "data:image/webp;base64"].contains(String(value[..<comma])) else { return nil }
        return Data(base64Encoded: String(value[value.index(after: comma)...]))
    }
}

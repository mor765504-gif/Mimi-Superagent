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
    var blocks: [NativeGenUIBlock] = []
    var nativeSessionID: String? = nil
    var isPersisted = false
    var materialKeys: [String] = []
    var genUIReferences: [String: NativeGenUIReference] = [:]

    var presentation: NativeGenUIPresentation {
        let inline = role == "assistant" ? NativeGenUIBlock.extract(from: text) : .init(text: text, blocks: [])
        let existing = Set(blocks.map(\.identity))
        return .init(text: inline.text, blocks: blocks + inline.blocks.filter { !existing.contains($0.identity) })
    }

    var actionText: String {
        let content = presentation
        return ([content.text] + content.blocks.map(\.summary)).filter { !$0.isEmpty }.joined(separator: "\n")
    }
}

struct MimiHistoryPayload: Equatable {
    var messages: [MimiChatMessage]
    var collabRuns: [String: MultiAgentTurnCard]
    var runOrder: [String]
}

enum NativeChatError: LocalizedError {
    case invalidConnection, invalidResponse, http(Int), incompleteStream, oversizedEvent, attachmentType, attachmentSize, steerUnconfirmed
    var errorDescription: String? {
        switch self {
        case .invalidConnection: return "需要有效的 HTTPS 服务地址和访问令牌。"
        case .invalidResponse: return "服务响应格式不正确。"
        case .http(let status): return "服务请求失败（HTTP \(status)）。"
        case .incompleteStream: return "连接中断，运行结果尚未确认；请刷新回读，勿重复发送。"
        case .attachmentType: return "服务不支持此附件类型。"
        case .attachmentSize: return "附件为空或超过大小限制。"
        case .steerUnconfirmed: return "本轮运行尚未确认引导，请核对后再试。"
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
    func requestJSON(_ path: [String], method: String, query: [URLQueryItem], body: [String: Any]?) async throws -> [String: Any]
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

    func request(_ path: [String], body: [String: Any]?, streaming: Bool = false, method: String? = nil, query: [URLQueryItem] = []) throws -> URLRequest {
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
        if !query.isEmpty { c.queryItems = query }
        guard let url = c.url else { throw NativeChatError.invalidResponse }
        var req = URLRequest(url: url)
        req.httpMethod = method ?? (body == nil ? "GET" : "POST")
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
        try await requestJSON(path, method: body == nil ? "GET" : "POST", query: [], body: body)
    }

    func requestJSON(_ path: [String], method: String, query: [URLQueryItem], body: [String: Any]?) async throws -> [String: Any] {
        let (data, response) = try await session.data(for: request(path, body: body, method: method, query: query))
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
        let identity = row["native_message_identity"] as? [String: Any]
        let rowRunID = (row["run_id"] as? String) ?? (identity?["run_id"] as? String)
            ?? (record?["run_id"] as? String) ?? collabBlockRunID
        let nativeSessionID = (identity?["session_id"] as? String) ?? (row["session_id"] as? String)
        var materialKeys: [String] = []
        if role == "user", let raw = content as? String,
           let start = raw.range(of: "\n\n```mimi-materials\n", options: .backwards),
           raw.hasSuffix("\n```"),
           let refs = (try? JSONSerialization.jsonObject(with: Data(raw[start.upperBound...].dropLast(4).utf8))) as? [[String: Any]] {
            materialKeys = refs.compactMap { ($0["source_ref"] as? [String: Any])?["request_key"] as? String }
            if materialKeys.count == refs.count, !materialKeys.isEmpty { text = String(raw[..<start.lowerBound]) }
        }
        let genUI = role == "assistant" ? blocks.compactMap(NativeGenUIBlock.init(record:)) : []
        let metadata = row["display_metadata"] as? [String: Any]
        let evidence = metadata?["mimi_media_evidence_v1"] as? [String: Any]
        let references = NativeGenUIReference.read(evidence, session: nativeSessionID)
        return MimiChatMessage(id: String(describing: rawID), role: role, text: text, imageData: image,
                               runID: rowRunID, blocks: genUI, nativeSessionID: nativeSessionID,
                               isPersisted: row["display_kind"] as? String != "hidden", materialKeys: materialKeys,
                               genUIReferences: references)
    }

    static func inlineImage(_ value: String?) -> Data? {
        guard let value, value.utf8.count <= 12 * 1024 * 1024,
              let comma = value.firstIndex(of: ","),
              ["data:image/png;base64", "data:image/jpeg;base64", "data:image/webp;base64"].contains(String(value[..<comma])) else { return nil }
        return Data(base64Encoded: String(value[value.index(after: comma)...]))
    }
}

struct NativeQueuedMessage: Identifiable, Equatable {
    let id: String
    let text: String
    let status: String

    init?(_ row: [String: Any]) {
        guard let id = row["queue_id"] as? String, let status = row["status"] as? String else { return nil }
        self.id = id
        text = row["text"] as? String ?? ""
        self.status = status
    }
}

struct NativeQueueSnapshot {
    let items: [NativeQueuedMessage]
    let activeRunID: String?
    let status: String
}

extension NativeChatTransport {
    func queue(_ session: String) async throws -> NativeQueueSnapshot {
        let response = try await json(["target_role", "sessions", session, "queue"], body: nil)
        guard let items = response["items"] as? [[String: Any]], let status = response["active_status"] as? String,
              response["session_id"] as? String == session else { throw NativeChatError.invalidResponse }
        return NativeQueueSnapshot(items: items.compactMap(NativeQueuedMessage.init),
                                   activeRunID: response["active_run_id"] as? String, status: status)
    }

    func enqueue(_ session: String, body: [String: Any], key: String) async throws -> NativeQueuedMessage {
        var payload = body
        payload["mode"] = "queue"
        payload["request_key"] = key
        let response = try await json(["target_role", "sessions", session, "queue"], body: payload)
        guard let row = response["item"] as? [String: Any], let item = NativeQueuedMessage(row),
              response["session_id"] as? String == session, row["request_key"] as? String == key else {
            throw NativeChatError.invalidResponse
        }
        return item
    }

    func deleteQueue(_ session: String, item: String? = nil) async throws {
        let root = ["target_role", "sessions", session, "queue"]
        let response = try await requestJSON(item.map { root + [$0] } ?? root, method: "DELETE",
            query: item == nil ? [.init(name: "all", value: "true")] : [], body: nil)
        guard response["session_id"] as? String == session else { throw NativeChatError.invalidResponse }
        if let item {
            guard response["cancelled"] as? Bool == true,
                  let row = response["item"] as? [String: Any], row["queue_id"] as? String == item,
                  row["status"] as? String == "cancelled" else { throw NativeChatError.invalidResponse }
        } else if response["cancelled_count"] as? Int == nil {
            throw NativeChatError.invalidResponse
        }
    }

    func steer(_ session: String, run: String, text: String, key: String) async throws {
        let response = try await json(["target_role", "sessions", session, "runs", run, "steer"],
                                      body: ["text": text, "request_key": key])
        guard response["run_id"] as? String == run, response["accepted"] as? Bool == true,
              response["confirmed"] as? Bool == true, response["consumed"] as? Bool == true else {
            throw NativeChatError.steerUnconfirmed
        }
    }

    func uploadAttachment(_ session: String, key: String, url: URL, mime: String) async throws -> Data {
        let query = [URLQueryItem(name: "session_id", value: session)]
        let policy = try await requestJSON(["attachments", "policy"], method: "GET", query: query, body: nil)
        guard let allowed = policy["allowed_mimes"] as? [String], let limit = policy["max_bytes"] as? Int else {
            throw NativeChatError.invalidResponse
        }
        let aliases = ["audio/x-wav": "audio/wav", "audio/vnd.wave": "audio/wav", "image/jpg": "image/jpeg",
                       "text/x-markdown": "text/markdown"]
        var declared = aliases[mime] ?? mime
        if !allowed.contains(declared), ["text/markdown", "text/csv", "application/json"].contains(declared) {
            declared = "text/plain"
        }
        guard allowed.contains(declared) else { throw NativeChatError.attachmentType }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        guard limit > 0, let bytes = try handle.read(upToCount: min(limit, 100 * 1024 * 1024) + 1),
              !bytes.isEmpty, bytes.count <= min(limit, 100 * 1024 * 1024) else { throw NativeChatError.attachmentSize }
        let payload: [String: Any] = ["session_id": session, "request_key": key, "original_name": url.lastPathComponent,
                                       "declared_mime": declared, "content_base64": bytes.base64EncodedString()]
        let receipt: [String: Any]
        do {
            receipt = try await json(["attachments", "upload"], body: payload)
        } catch NativeChatError.http(let status) where (400..<500).contains(status) {
            throw NativeChatError.http(status)
        } catch {
            receipt = try await attachmentLookup(session, key: key)
        }
        guard receipt["session_id"] as? String == session, receipt["request_key"] as? String == key,
              receipt["status"] as? String == "registered",
              let ref = receipt["material_ref"] as? [String: Any],
              let source = ref["source_ref"] as? [String: Any],
              source["session_id"] as? String == session, source["request_key"] as? String == key,
              ref["sha256"] as? String == SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() else {
            throw NativeChatError.invalidResponse
        }
        return try JSONSerialization.data(withJSONObject: ref, options: [.sortedKeys])
    }

    func attachmentLookup(_ session: String, key: String) async throws -> [String: Any] {
        try await requestJSON(["attachments", "lookup"], method: "GET",
            query: [.init(name: "session_id", value: session), .init(name: "request_key", value: key)], body: nil)
    }

    func cancelAttachment(_ session: String, key: String) async throws {
        do {
            let receipt = try await json(["attachments", "cancel"], body: ["session_id": session, "request_key": key])
            guard receipt["session_id"] as? String == session, receipt["request_key"] as? String == key,
                  receipt["status"] as? String == "cancelled" else { throw NativeChatError.invalidResponse }
        } catch NativeChatError.http(404) {
            // An upload that never registered has no server draft to cancel.
        }
    }

    func bindAttachments(_ session: String, keys: [String], message: String) async throws {
        let receipt = try await json(["attachments", "bind"], body: [
            "session_id": session, "request_keys": keys, "message_id": message
        ])
        guard receipt["session_id"] as? String == session, receipt["message_id"] as? String == message,
              let attachments = receipt["attachments"] as? [[String: Any]],
              Set(attachments.filter { $0["status"] as? String == "bound" }.compactMap { $0["request_key"] as? String }) == Set(keys) else {
            throw NativeChatError.invalidResponse
        }
    }

    func rating(_ session: String, message: String) async throws -> NativeMessageRating {
        let response = try await requestJSON(["chat_feedback", "ratings"], method: "GET",
            query: [.init(name: "session_id", value: session), .init(name: "message_id", value: message)], body: nil)
        guard let feedback = (response["feedback"] as? [[String: Any]])?.first else { throw NativeChatError.invalidResponse }
        return try NativeMessageRating(feedback, session: session, message: message)
    }

    func rate(_ session: String, message: String, value: String?, version: Int, key: String) async throws -> (NativeMessageRating, Bool) {
        let receipt = try await json(["chat_feedback", "rating"], body: [
            "session_id": session, "message_id": message, "rating": value as Any? ?? NSNull(),
            "expected_version": version, "request_key": key
        ])
        guard receipt["request_key"] as? String == key, let applied = receipt["applied"] as? Bool,
              let feedback = (receipt["current_feedback"] ?? receipt["feedback"]) as? [String: Any] else {
            throw NativeChatError.invalidResponse
        }
        return (try NativeMessageRating(feedback, session: session, message: message), applied)
    }
}

struct NativeMessageRating: Equatable {
    let value: String?
    let version: Int

    init(_ feedback: [String: Any], session: String, message: String) throws {
        let rating = feedback["rating"]
        guard feedback["session_id"] as? String == session, String(describing: feedback["message_id"] ?? "") == message,
              let version = feedback["version"] as? Int, version >= 0,
              rating is NSNull || ["up", "down"].contains(rating as? String ?? "") else {
            throw NativeChatError.invalidResponse
        }
        self.version = version
        value = rating as? String
    }
}

struct NativeGenUIReference: Equatable {
    let title: String
    let caption: String
    let source: URL?
    let image: URL?

    static func read(_ evidence: [String: Any]?, session: String?) -> [String: Self] {
        guard let session, evidence?["schema"] as? String == "mimi_media_evidence_v1",
              let bindings = evidence?["bindings"] as? [String: [String: Any]] else { return [:] }
        var references: [String: Self] = [:]
        for (ref, binding) in bindings {
            guard binding["ref"] as? String == ref, binding["verified"] as? Bool == true,
                  binding["unverified"] as? Bool != true,
                  binding["status"] as? String == "active",
                  let scope = binding["scope"] as? [String: Any],
                  scope["session_id"] as? String == session else { continue }
            references[ref] = Self(title: binding["title"] as? String ?? "", caption: binding["caption"] as? String ?? "",
                                   source: httpsURL(binding["source_url"] as? String),
                                   image: binding["kind"] as? String == "image"
                                       ? (httpsURL(binding["thumbnail_url"] as? String) ?? httpsURL(binding["image_url"] as? String))
                                       : nil)
        }
        return references
    }

    static func httpsURL(_ raw: String?) -> URL? {
        guard let raw, let parts = URLComponents(string: raw), parts.scheme?.lowercased() == "https",
              let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil else { return nil }
        return parts.url
    }
}

struct NativeGenUIPresentation {
    let text: String
    let blocks: [NativeGenUIBlock]
}

struct NativeGenUIBlock: Equatable {
    let nodes: [NativeGenUINode]
    let identity: String
    let fallback: String

    var summary: String {
        fallback.isEmpty ? nodes.map(\.summary).filter { !$0.isEmpty }.joined(separator: "\n") : fallback
    }

    private init(nodes: [NativeGenUINode], identity: String, fallback: String) {
        self.nodes = nodes
        self.identity = identity
        self.fallback = fallback
    }

    private init(markup: String, fallback: String = "") {
        self.init(nodes: NativeGenUIParser.parse(markup), identity: markup.trimmingCharacters(in: .whitespacesAndNewlines),
                  fallback: fallback)
    }

    init?(record: [String: Any]) {
        guard !["collab_card", "text"].contains(record["type"] as? String ?? "") else { return nil }
        let fallback = record["plain_text"] as? String ?? ""
        if let markup = (record["raw_markup"] ?? record["markup"]) as? String {
            let result = Self.extract(from: markup)
            if let block = result.blocks.first, result.text.isEmpty {
                self.init(markup: block.identity, fallback: fallback)
            } else {
                self.init(markup: markup, fallback: fallback)
            }
        } else if let node = NativeGenUINode(record: record) {
            self.init(nodes: [node], identity: record["block_id"] as? String ?? record["id"] as? String ?? node.summary,
                      fallback: fallback)
        } else {
            return nil
        }
        guard !nodes.isEmpty || !fallback.isEmpty else { return nil }
    }

    private static let fence = try! NSRegularExpression(pattern: #"^ {0,3}(`{3,}|~{3,})(.*)$"#)

    static func extract(from text: String) -> NativeGenUIPresentation {
        var open: (marker: String, genUI: Bool, start: String.Index, content: String.Index)?
        var blocks: [NativeGenUIBlock] = []
        var prose = ""
        var cursor = text.startIndex
        var preserved = cursor
        while cursor < text.endIndex {
            let line = text.rangeOfCharacter(from: .newlines, range: cursor..<text.endIndex)?.lowerBound ?? text.endIndex
            let next = line == text.endIndex ? line : text.index(after: line)
            let body = String(text[cursor..<line])
            if let match = fence.firstMatch(in: body, range: NSRange(body.startIndex..., in: body)),
               let markerRange = Range(match.range(at: 1), in: body), let infoRange = Range(match.range(at: 2), in: body) {
                let marker = String(body[markerRange])
                let info = body[infoRange].trimmingCharacters(in: .whitespaces)
                if let current = open {
                    if marker.first == current.marker.first, marker.count >= current.marker.count, info.isEmpty {
                        if current.genUI {
                            let block = NativeGenUIBlock(markup: String(text[current.content..<cursor]))
                            if !block.nodes.isEmpty {
                                blocks.append(block)
                                prose += text[preserved..<current.start]
                                // Preserve a paragraph break at the position of the native block.
                                if next < text.endIndex { prose += "\n" }
                                preserved = next
                            }
                        }
                        open = nil
                    }
                } else {
                    open = (marker, info == "mimi-ui", cursor, next)
                }
            }
            cursor = next
        }
        prose += text[preserved...]
        return .init(text: prose.trimmingCharacters(in: .whitespacesAndNewlines), blocks: blocks)
    }
}

struct NativeGenUINode: Equatable {
    enum Kind: String {
        case card, row, metric, text, slider, choice, checklist, item, table, tableRow, chart, point, conditional
        case actions, button, app, media, mediaList, citation, sources, artifact, tool, grid, tabs, tab, fold
        case textInput, numberInput, keyValues, keyValue, form, status, detail

        init(_ tag: String) {
            switch tag.lowercased().replacingOccurrences(of: "_", with: "") {
            case "card", "githubcard": self = .card
            case "row": self = .row
            case "stat", "metric": self = .metric
            case "status", "badge": self = .status
            case "text": self = .text
            case "slider": self = .slider
            case "choice", "select": self = .choice
            case "checklist": self = .checklist
            case "item": self = .item
            case "table": self = .table
            case "tr", "tablerow": self = .tableRow
            case "chart", "bars", "series": self = .chart
            case "bar", "point": self = .point
            case "if": self = .conditional
            case "actions": self = .actions
            case "button", "action", "actionbutton": self = .button
            case "app": self = .app
            case "image", "imageurl", "mediaitem", "media", "video", "audio": self = .media
            case "medialist", "gallery": self = .mediaList
            case "cite": self = .citation
            case "sources": self = .sources
            case "artifact": self = .artifact
            case "toolcard": self = .tool
            case "grid": self = .grid
            case "tabs": self = .tabs
            case "tab", "tabpanel": self = .tab
            case "fold": self = .fold
            case "textinput": self = .textInput
            case "numberinput": self = .numberInput
            case "datalist", "keyvaluelist", "keyvalues", "kv": self = .keyValues
            case "dataitem", "keyvalue": self = .keyValue
            case "form": self = .form
            default: self = .detail
            }
        }
    }

    let tag: String
    var attributes: [String: String] = [:]
    var text = ""
    var children: [NativeGenUINode] = []

    var kind: Kind { Kind(tag) }
    var label: String { first("title", "label", "name", "key", "alt", "caption", "ref") ?? "" }
    var content: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    var value: String { first("value", "status") ?? content }
    var subtitle: String { first("sub", "subtitle", "summary", "description", "caption", "hint", "meta") ?? "" }
    var summary: String {
        var parts: [String] = []
        for part in [label, value, subtitle] where !part.isEmpty && !parts.contains(part) { parts.append(part) }
        return (parts + children.map(\.summary).filter { !$0.isEmpty }).joined(separator: "\n")
    }

    func first(_ keys: String...) -> String? {
        keys.lazy.compactMap { attributes[$0] }.first { !$0.isEmpty }
    }

    init(tag: String, attributes: [String: String] = [:]) {
        self.tag = tag
        self.attributes = attributes
    }

    init?(record: [String: Any], depth: Int = 0) {
        guard depth < 14, let type = (record["type"] ?? record["tag"]) as? String else { return nil }
        if type == "image", record["data"] != nil || record["source"] != nil { return nil }
        tag = type
        var props = record
        if type == "image_url" {
            let url = (record["image_url"] as? [String: Any])?["url"] as? String ?? record["image_url"] as? String
            guard let url, !url.hasPrefix("data:") else { return nil }
            props["url"] = url
        }
        if let fields = record["props"] as? [String: Any] { props.merge(fields) { _, value in value } }
        attributes = props.compactMapValues {
            if let value = $0 as? String { return value }
            if let value = $0 as? NSNumber { return value.stringValue }
            if JSONSerialization.isValidJSONObject($0),
               let bytes = try? JSONSerialization.data(withJSONObject: $0) { return String(data: bytes, encoding: .utf8) }
            return nil
        }
        text = (props["text"] ?? props["content"]) as? String ?? ""
        let rows = (props["children"] ?? props["blocks"] ?? props["actions"] ?? props["fields"]) as? [[String: Any]] ?? []
        children = rows.prefix(100).compactMap { NativeGenUINode(record: $0, depth: depth + 1) }
        if kind == .form {
            children = rows.prefix(100).compactMap { row in
                var field = row
                switch row["type"] as? String {
                case "number": field["type"] = "NumberInput"
                case "text", nil: field["type"] = "TextInput"
                default: break
                }
                return NativeGenUINode(record: field, depth: depth + 1)
            }
        }
        if kind == .table, let dataRows = props["rows"] as? [[Any]] {
            children += dataRows.prefix(100).map { row in
                var node = NativeGenUINode(tag: "Tr")
                node.text = row.prefix(24).map { String(describing: $0) }.joined(separator: "|")
                return node
            }
            if let headings = (props["columns"] ?? props["headers"]) as? [String] {
                attributes["cols"] = headings.prefix(24).joined(separator: "|")
            }
        }
    }
}

private enum NativeGenUIParser {
    // The catalog accepts boolean shorthand and braced values in addition to quoted strings.
    private static let tags = try! NSRegularExpression(
        pattern: #"<(/?)([A-Za-z][\w-]*)((?:[^>"'{}]|"[^"]*"|'[^']*'|\{[^}]*\})*)>"#
    )
    private static let props = try! NSRegularExpression(
        pattern: #"([A-Za-z_][\w-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^}]*)\}))?"#
    )

    static func parse(_ markup: String) -> [NativeGenUINode] {
        guard markup.utf8.count <= 512 * 1024, !markup.contains("<!DOCTYPE"), !markup.contains("<!ENTITY") else { return [] }
        let opaque = markup.replacingOccurrences(of: #"(?is)(<App\b[^>]*>).*?(</App\s*>)"#,
                                                   with: "$1$2", options: .regularExpression)
        let source = opaque as NSString
        let matches = tags.matches(in: opaque, range: NSRange(location: 0, length: source.length))
        guard matches.count <= 800 else { return [] }
        var stack = [NativeGenUINode(tag: "root")]
        var offset = 0
        for match in matches {
            let preceding = NSRange(location: offset, length: match.range.location - offset)
            stack[stack.count - 1].text += decodeEntities(source.substring(with: preceding))
            offset = NSMaxRange(match.range)
            let tag = source.substring(with: match.range(at: 2))
            let raw = source.substring(with: match.range(at: 3)).trimmingCharacters(in: .whitespacesAndNewlines)
            if match.range(at: 1).length != 0 {
                guard stack.count > 1, stack.last?.tag == tag else { return [] }
                let node = stack.removeLast()
                stack[stack.count - 1].children.append(node)
                continue
            }
            let attributes = raw as NSString
            var values: [String: String] = [:]
            for prop in props.matches(in: raw, range: NSRange(location: 0, length: attributes.length)) {
                let key = attributes.substring(with: prop.range(at: 1))
                let value = (2...4).lazy.map { prop.range(at: $0) }.first { $0.location != NSNotFound }
                values[key] = value.map { decodeEntities(attributes.substring(with: $0)) } ?? "true"
            }
            let node = NativeGenUINode(tag: tag, attributes: values)
            if raw.hasSuffix("/") { stack[stack.count - 1].children.append(node) }
            else {
                guard stack.count < 15 else { return [] }
                stack.append(node)
            }
        }
        guard stack.count == 1 else { return [] }
        return stack[0].children
    }

    private static func decodeEntities(_ text: String) -> String {
        text.replacingOccurrences(of: "&quot;", with: "\"")
            .replacingOccurrences(of: "&apos;", with: "'")
            .replacingOccurrences(of: "&lt;", with: "<")
            .replacingOccurrences(of: "&gt;", with: ">")
            .replacingOccurrences(of: "&amp;", with: "&")
    }
}

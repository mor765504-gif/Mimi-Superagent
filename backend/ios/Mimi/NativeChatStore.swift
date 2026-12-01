import Foundation
import Combine

@MainActor
final class NativeChatStore: ObservableObject {
    @Published var sessions: [MimiChatSession] = []
    @Published var messages: [MimiChatMessage] = []
    @Published var turnActivities: [String: MultiAgentTurnCard] = [:]
    @Published var turnActivityOrder: [String] = []
    @Published var draft = ""
    @Published var selectedID: String?
    @Published var isStreaming = false
    @Published var isConnected = false
    @Published var errorText: String?

    private var api: NativeChatTransport?
    private let makeAPI: (URL, String) throws -> NativeChatTransport
    private var connection = UUID()
    private var operation = UUID()
    private var connectedURL: URL?
    private var connectedToken: String?
    private var selection = UUID()
    private var streamTask: Task<Void, Never>?
    private var activeSession: String?
    private var runID: String?
    private var stopRequested = false
    private var stopping = false
    private var terminal = false
    private var observedRun = false
    private var bootstrapKey = UUID().uuidString
    private var bootstrapped = false
    private var stopKey = UUID().uuidString
    private var createKey: String?
    private var creating = false
    private var drafts: [String: String] = [:]
    private var uncertainSessions: Set<String> = []
    private var uncertainRuns: [String: String] = [:]
    private var sequences: [String: Int] = [:]
    private var activitySequences: [String: Int] = [:]

    init() { makeAPI = { try NativeChatAPI(baseURL: $0, token: $1) } }
    init(makeAPI: @escaping (URL, String) throws -> NativeChatTransport) { self.makeAPI = makeAPI }

    func connect(baseURL: URL?, token: String?) async {
        if let client = api, let baseURL, let token, baseURL == connectedURL, token == connectedToken {
            let generation = connection
            errorText = nil
            do {
                if !bootstrapped {
                    _ = try await client.json(["mimi_profiles", "bootstrap"], body: ["request_key": bootstrapKey])
                    guard connection == generation else { return }
                    bootstrapped = true
                }
                try await loadSessions(client, generation: generation)
                guard connection == generation else { return }
                isConnected = true
                let id = sessions.first(where: { $0.id == selectedID })?.id ?? sessions.first?.id
                if let id { await select(id) }
                else { selectedID = nil; messages = []; turnActivities = [:]; turnActivityOrder = []; activitySequences = [:]; draft = "" }
            } catch { if connection == generation { record(error) } }
            return
        }
        connection = UUID(); selection = UUID(); operation = UUID()
        connectedURL = nil; connectedToken = nil
        let generation = connection
        streamTask?.cancel(); streamTask = nil
        api = nil; sessions = []; messages = []; turnActivities = [:]; turnActivityOrder = []; activitySequences = [:]
        drafts = [:]; draft = ""; selectedID = nil
        isStreaming = false; isConnected = false; errorText = nil
        activeSession = nil; runID = nil; stopRequested = false; stopping = false; creating = false
        uncertainSessions = []; uncertainRuns = [:]; createKey = nil; bootstrapKey = UUID().uuidString; bootstrapped = false
        guard let baseURL, let token else { return }
        do {
            let client = try makeAPI(baseURL, token)
            api = client; connectedURL = baseURL; connectedToken = token
            let result = try await client.json(["mimi_profiles", "bootstrap"], body: ["request_key": bootstrapKey])
            guard connection == generation else { return }
            bootstrapped = true
            if let routes = result["routes"] as? [[String: Any]], routes.contains(where: { $0["state"] as? String != "active" }) {
                errorText = "部分席位尚未就绪，已保留可用会话。"
            }
            try await loadSessions(client, generation: generation)
            guard connection == generation else { return }
            isConnected = true
            if let first = sessions.first { await select(first.id) }
        } catch { if connection == generation { record(error) } }
    }

    private func loadSessions(_ client: NativeChatTransport, generation: UUID) async throws {
        let result = try await client.json(["target_role", "sessions"], body: nil)
        guard let rows = result["data"] as? [[String: Any]] else { throw NativeChatError.invalidResponse }
        let parsed = try rows.map { row -> MimiChatSession in
            guard let id = row["id"] as? String else { throw NativeChatError.invalidResponse }
            return MimiChatSession(id: id, title: row["title"] as? String ?? "新会话")
        }
        if connection == generation { sessions = parsed }
    }

    func newChat() async {
        _ = await createChat(preservingComposer: false)
    }

    private func createChat(preservingComposer: Bool) async -> (String, UUID)? {
        guard let client = api, isConnected, !creating else { return nil }
        guard !isStreaming else { errorText = "请先停止当前回复。"; return nil }
        creating = true
        let generation = connection, view = selection
        let key = createKey ?? UUID().uuidString
        createKey = key
        defer { if generation == connection { creating = false } }
        do {
            let result = try await client.json(["mimi_profiles", "mimi", "sessions"], body: ["request_key": key])
            guard connection == generation else { return nil }
            let route = result["route"] as? [String: Any] ?? [:]
            guard route["state"] as? String == "active", let id = route["native_sid"] as? String else {
                errorText = "会话创建结果尚未确认；重试会沿用原请求标识。"; return nil
            }
            createKey = nil
            try await loadSessions(client, generation: generation)
            if connection == generation, selection == view {
                let selectedView = await select(id, composerDraft: preservingComposer ? draft : nil)
                if connection == generation, selection == selectedView { return (id, selectedView) }
            }
        } catch { if generation == connection { record(error) } }
        return nil
    }

    func select(_ id: String) async {
        _ = await select(id, composerDraft: nil)
    }

    private func select(_ id: String, composerDraft: String?) async -> UUID {
        guard let client = api, isConnected, sessions.contains(where: { $0.id == id }) else { return selection }
        if let old = selectedID { drafts[old] = draft }
        selection = UUID()
        let view = selection, generation = connection
        selectedID = id; draft = composerDraft ?? drafts[id] ?? ""; messages = []
        turnActivities = [:]; turnActivityOrder = []; activitySequences = [:]; errorText = nil
        // Keep the accepted run alive when switching sessions; it cannot mutate this history.
        do {
            let payload = try await historyPayload(client, id: id)
            guard generation == connection, view == selection else { return view }
            messages = payload.messages
            mergeTurnActivities(from: payload)
            if let rid = uncertainRuns[id] {
                let run = try await client.json(["target_role", "sessions", id, "runs", rid], body: nil)
                if generation == connection, ["completed", "failed", "cancelled", "interrupted", "stopped"].contains(run["canonical_status"] as? String ?? run["status"] as? String ?? "") {
                    uncertainSessions.remove(id); uncertainRuns[id] = nil
                }
            }
            guard generation == connection, view == selection else { return view }
            messages = payload.messages
            mergeTurnActivities(from: payload)
            if uncertainSessions.contains(id) { errorText = "此前运行结果尚未确认，请核对历史；不会自动重发。" }
        } catch { if generation == connection, view == selection { record(error) } }
        return view
    }

    private func historyPayload(_ client: NativeChatTransport, id: String) async throws -> MimiHistoryPayload {
        let result = try await client.json(["target_role", "sessions", id, "messages"], body: nil)
        return try NativeChatAPI.historyPayload(from: result)
    }

    private func mergeTurnActivities(from payload: MimiHistoryPayload) {
        MultiAgentActivityReducer.mergeHistory(payload.collabRuns, into: &turnActivities)
        for rid in payload.runOrder where turnActivities[rid] != nil && !turnActivityOrder.contains(rid) {
            turnActivityOrder.append(rid)
        }
    }

    // Creation may suspend across account changes, selection changes and composer edits.
    // Only the unchanged submission in the same account/selection may proceed.
    func sendFromComposer() async {
        guard !Task.isCancelled, isConnected, !isStreaming, !creating,
              !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        let generation = connection, original = draft
        if selectedID == nil {
            guard let (id, view) = await createChat(preservingComposer: true),
                  connection == generation, selection == view, selectedID == id,
                  draft == original else { return }
        }
        guard !Task.isCancelled, connection == generation, draft == original else { return }
        await send()
    }

    func send() async {
        guard let client = api, isConnected, let id = selectedID, !isStreaming else { return }
        guard !uncertainSessions.contains(id) else { errorText = "运行结果未确认，刷新历史后请先核对服务端状态。"; return }
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        let generation = connection, view = selection, originalDraft = draft
        operation = UUID()
        let sendOperation = operation
        isStreaming = true; errorText = nil; activeSession = id; runID = nil
        stopRequested = false; stopping = false; terminal = false; observedRun = false; sequences = [:]; stopKey = UUID().uuidString
        let task = Task { [weak self] in
            guard let self else { return }
            defer {
                if self.connection == generation, self.operation == sendOperation {
                    self.isStreaming = false; self.streamTask = nil; self.activeSession = nil
                }
            }
            do {
                try await client.stream(["target_role", "sessions", id, "chat", "stream"], body: ["message": text]) { [weak self] event in
                    guard let self, self.connection == generation else { throw CancellationError() }
                    try await self.receive(event, client: client, session: id, view: view, generation: generation, draft: originalDraft)
                }
                guard self.connection == generation else { return }
                if !self.terminal { throw NativeChatError.incompleteStream }
            } catch {
                if self.connection == generation, !self.terminal {
                    let rejected: Bool
                    if case NativeChatError.http(let status) = error {
                        rejected = [400, 401, 403].contains(status) && !self.observedRun
                    } else { rejected = false }
                    if !rejected {
                        self.uncertainSessions.insert(id)
                        self.uncertainRuns[id] = self.runID
                    }
                    self.record(error is CancellationError ? NativeChatError.incompleteStream : error)
                }
            }
            guard self.connection == generation, !Task.isCancelled else { return }
            let readView = self.selection
            do {
                let payload = try await self.historyPayload(client, id: id)
                if self.connection == generation, self.selection == readView, self.selectedID == id {
                    self.messages = payload.messages
                    self.mergeTurnActivities(from: payload)
                }
            } catch { if self.connection == generation, self.selection == view { self.record(error) } }
        }
        streamTask = task
        await withTaskCancellationHandler(operation: { await task.value }, onCancel: { task.cancel() })
    }

    private func receive(_ event: NativeChatEvent, client: NativeChatTransport, session id: String, view: UUID,
                         generation: UUID, draft submitted: String) async throws {
        let envelope = event.payload
        let p = envelope["contract"] as? String == "mimi-ui/1" ? envelope["payload"] as? [String: Any] ?? envelope : envelope
        let name = envelope["type"] as? String ?? (event.name == "message" ? envelope["event"] as? String ?? event.name : event.name)
        let sid = envelope["origin_session_id"] as? String ?? p["origin_session_id"] as? String
        if let sid, sid != id { return }
        let rid = envelope["run_id"] as? String ?? p["run_id"] as? String
        if let existing = runID, let rid, existing != rid { return }
        observedRun = true
        if let rid { runID = rid }
        let seq = envelope["seq"] as? Int ?? p["seq"] as? Int
        if let seq, let rid {
            if let previous = sequences[rid], seq <= previous { return }
            sequences[rid] = seq
        }
        let visible = selectedID == id
        let effectiveRunID = rid ?? runID ?? id
        if visible, MultiAgentActivityReducer.apply(
            eventName: name,
            payload: envelope,
            runID: effectiveRunID,
            seq: seq,
            state: &turnActivities,
            sequences: &activitySequences
        ) {
            if !turnActivityOrder.contains(effectiveRunID) {
                turnActivityOrder.append(effectiveRunID)
            }
        }
        if ["run.started", "turn.started"].contains(name) {
            if visible, draft == submitted { draft = ""; drafts[id] = "" }
            else if drafts[id] == submitted { drafts[id] = "" }
            let userID = "\(runID ?? id):user"
            if visible, !messages.contains(where: { $0.id == userID }) {
                messages.append(MimiChatMessage(id: userID, role: "user", text: submitted, runID: rid ?? runID))
            }
        }
        if ["assistant.delta", "message.delta", "text.delta", "assistant.completed", "turn.completed"].contains(name), visible {
            let mid = envelope["message_id"] ?? p["message_id"] ?? "\(runID ?? id):assistant"
            let key = String(describing: mid)
            if !messages.contains(where: { $0.id == key }) {
                messages.append(MimiChatMessage(id: key, role: "assistant", text: "", runID: rid ?? runID))
            }
            if let index = messages.firstIndex(where: { $0.id == key }) {
                if messages[index].runID == nil { messages[index].runID = rid ?? runID }
                if ["assistant.completed", "turn.completed"].contains(name), let content = p["content"] as? String { messages[index].text = content }
                else { messages[index].text += p["delta"] as? String ?? p["text"] as? String ?? "" }
            }
        }
        if ["run.completed", "turn.completed", "run.cancelled", "run.interrupted", "run.failed", "turn.failed"].contains(name) {
            terminal = true; uncertainSessions.remove(id)
            if name.hasSuffix("failed") || p["failed"] as? Bool == true || p["unfinished"] as? Bool == true || p["error"] != nil { errorText = "服务端运行失败，请核对历史。" }
            if visible, var card = turnActivities[effectiveRunID], !card.isCompleted {
                if name == "run.cancelled" || name == "run.interrupted" {
                    card.tasks = card.tasks.map { settleTask($0, to: .cancelled) }
                    card.isCompleted = true
                } else if name.hasSuffix("failed") {
                    card.tasks = card.tasks.map { settleTask($0, to: .blocked) }
                    card.isCompleted = true
                }
                card.completed_count = card.tasks.filter { $0.status == .done }.count
                turnActivities[effectiveRunID] = card
            }
        }
        if stopRequested, runID != nil, !terminal, !stopping {
            await stop()
            if terminal { throw CancellationError() }
        }
    }

    private func settleTask(_ task: MultiAgentTaskItem, to status: MultiAgentTaskStatus) -> MultiAgentTaskItem {
        guard !task.status.isTerminal else { return task }
        var updated = task
        updated.status = status
        return updated
    }

    func stop() async {
        guard isStreaming, let client = api, let id = activeSession, !stopping else { return }
        stopRequested = true
        guard let rid = runID else { errorText = "已请求停止，等待服务端返回运行标识。"; return }
        stopRequested = false
        stopping = true
        let requestKey = stopKey
        let generation = connection, stopOperation = operation
        defer { if generation == connection, operation == stopOperation { stopping = false } }
        do {
            do {
                _ = try await client.json(["target_role", "sessions", id, "runs", rid, "stop"], body: ["scope": "current_turn", "request_key": requestKey])
            } catch NativeChatError.http(let status) where status == 404 || status == 409 {
                // Completion can win a concurrent stop; authoritative readback decides.
            }
            for attempt in 0..<8 {
                guard connection == generation, operation == stopOperation else { return }
                let run = try await client.json(["target_role", "sessions", id, "runs", rid], body: nil)
                guard connection == generation, operation == stopOperation else { return }
                let status = run["canonical_status"] as? String ?? run["status"] as? String ?? "unknown"
                if ["completed", "failed", "cancelled", "interrupted", "stopped"].contains(status) {
                    terminal = true; uncertainSessions.remove(id); errorText = nil
                    let readView = selection
                    do {
                        let payload = try await historyPayload(client, id: id)
                        if connection == generation, operation == stopOperation, selection == readView, selectedID == id {
                            messages = payload.messages
                            mergeTurnActivities(from: payload)
                            if var card = turnActivities[rid], !card.isCompleted, ["cancelled", "stopped", "interrupted"].contains(status) {
                                card.tasks = card.tasks.map { settleTask($0, to: .cancelled) }
                                card.isCompleted = true
                                card.completed_count = card.tasks.filter { $0.status == .done }.count
                                turnActivities[rid] = card
                            }
                        }
                    } catch { if connection == generation, operation == stopOperation { record(error) } }
                    if connection == generation, operation == stopOperation { streamTask?.cancel() }
                    return
                }
                if attempt < 7 { try await Task.sleep(nanoseconds: 150_000_000) }
            }
            throw NativeChatError.incompleteStream
        } catch { if connection == generation, operation == stopOperation { uncertainSessions.insert(id); uncertainRuns[id] = rid; record(error) } }
    }

    private func record(_ error: Error) {
        // Do not publish URLs, tokens, provider payloads or raw transport diagnostics.
        errorText = (error as? NativeChatError)?.errorDescription ?? "网络请求失败，请检查连接后刷新回读。"
        if case NativeChatError.http(let status) = error, status == 401 || status == 403 { isConnected = false }
    }
}

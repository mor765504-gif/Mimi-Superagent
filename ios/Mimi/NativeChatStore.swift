import Foundation
import Combine
import UniformTypeIdentifiers

@MainActor
final class NativeChatStore: ObservableObject {
    @Published var sessions: [MimiChatSession] = []
    @Published var messages: [MimiChatMessage] = []
    @Published var turnActivities: [String: MultiAgentTurnCard] = [:]
    @Published var turnActivityOrder: [String] = []
    @Published var draft = ""
    @Published var selectedID: String?
    @Published private var localStreaming = false
    @Published private var queueStatus = "idle"
    @Published private var queuedRunID: String?
    @Published private(set) var queuedMessages: [NativeQueuedMessage] = []
    @Published private(set) var pendingAttachments: [NativePendingAttachment] = []
    @Published private(set) var quote: String?
    @Published private(set) var ratings: [String: NativeMessageRating] = [:]
    @Published private(set) var composerBusy = false
    @Published private var remoteStopping = false

    var isStreaming: Bool {
        localStreaming || !["idle", "reconciling"].contains(queueStatus) || (queueStatus == "idle" && !queuedMessages.isEmpty)
    }
    var activeRunId: String? {
        if localStreaming, activeSession == selectedID { return terminal ? nil : runID }
        return queuedRunID
    }
    var canStop: Bool {
        localStreaming ? !terminal && !stopping : queuedRunID != nil && !remoteStopping
    }
    var canSubmit: Bool {
        isConnected && !composerBusy && !creating && queueStatus != "reconciling"
            && pendingAttachments.allSatisfy { $0.phase == .ready }
            && (awaitingAdmission == nil || (pendingAttachments.isEmpty && awaitingAdmission?.draft != draft))
            && (!draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !pendingAttachments.isEmpty)
    }
    var canSteer: Bool {
        isConnected && !composerBusy && activeRunId != nil && pendingAttachments.isEmpty && quote == nil
            && awaitingAdmission?.draft != draft && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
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
    @Published private var runID: String?
    private var stopRequested = false
    @Published private var awaitingAdmission: Submission?
    @Published private var stopping = false
    @Published private var terminal = false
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
    private var savedQuotes: [String: String] = [:]
    private var fileDrafts: [String: [NativePendingAttachment]] = [:]
    private var materialBatches: [String: Set<[String]>] = [:]
    private var bindingSessions: Set<String> = []
    private var queueWatch: Task<Void, Never>?
    private var queueRevision = UUID()
    private var queueCommands: [String: (submission: Submission, key: String)] = [:]
    private var queueMutation: UUID?
    private var steerCommand: (run: String, text: String, key: String)?
    private var ratingCommands: [String: (value: String?, version: Int, key: String)] = [:]
    private var ratingInFlight: Set<String> = []
    private var remoteStopKeys: [String: String] = [:]
    private var stagingDirectory: URL?

    init() { makeAPI = { try NativeChatAPI(baseURL: $0, token: $1) } }
    init(makeAPI: @escaping (URL, String) throws -> NativeChatTransport) { self.makeAPI = makeAPI }

    deinit {
        queueWatch?.cancel()
        if let stagingDirectory { try? FileManager.default.removeItem(at: stagingDirectory) }
    }

    func refresh() async {
        guard let url = connectedURL, let token = connectedToken else { return }
        await connect(baseURL: url, token: token)
    }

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
                if let id {
                    if !(localStreaming && activeSession == id) {
                        await select(id)
                    }
                } else if !localStreaming {
                    selectedID = nil; messages = []; turnActivities = [:]; turnActivityOrder = []; activitySequences = [:]; draft = ""
                }
            } catch { if connection == generation { record(error) } }
            return
        }
        connection = UUID(); selection = UUID(); operation = UUID()
        connectedURL = nil; connectedToken = nil
        let generation = connection
        streamTask?.cancel(); streamTask = nil
        api = nil; sessions = []; messages = []; turnActivities = [:]; turnActivityOrder = []; activitySequences = [:]
        drafts = [:]; draft = ""; selectedID = nil
        localStreaming = false; isConnected = false; errorText = nil
        queueWatch?.cancel(); queueWatch = nil
        resetQueue(); queueMutation = nil; queueCommands = [:]; steerCommand = nil
        remoteStopping = false; remoteStopKeys = [:]; composerBusy = false
        if let stagingDirectory { try? FileManager.default.removeItem(at: stagingDirectory) }
        stagingDirectory = nil
        pendingAttachments = []; fileDrafts = [:]; materialBatches = [:]; bindingSessions = []
        quote = nil; savedQuotes = [:]; ratings = [:]; ratingCommands = [:]; ratingInFlight = []
        activeSession = nil; runID = nil; awaitingAdmission = nil; stopRequested = false; stopping = false; creating = false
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
        let sameSession = selectedID == id
        let carriedQuote = composerDraft == nil ? nil : quote
        if let old = selectedID {
            drafts[old] = draft
            savedQuotes[old] = quote
        }
        queueWatch?.cancel(); queueWatch = nil
        resetQueue()
        selection = UUID()
        let view = selection, generation = connection
        selectedID = id; draft = composerDraft ?? drafts[id] ?? ""
        quote = carriedQuote ?? savedQuotes[id]
        pendingAttachments = fileDrafts[id] ?? []
        errorText = nil
        if !sameSession {
            messages = []
            turnActivities = [:]; turnActivityOrder = []; activitySequences = [:]
        }
        // Keep the accepted run alive when switching sessions; it cannot mutate this history.
        var historyLoaded = false
        do {
            let payload = try await historyPayload(client, id: id)
            guard generation == connection, view == selection else { return view }
            historyLoaded = true
            messages = payload.messages
            mergeTurnActivities(from: payload)
            if let rid = uncertainRuns[id] {
                do {
                    let run = try await client.json(["target_role", "sessions", id, "runs", rid], body: nil)
                    if generation == connection, ["completed", "failed", "cancelled", "interrupted", "stopped"].contains(run["canonical_status"] as? String ?? run["status"] as? String ?? "") {
                        uncertainSessions.remove(id); uncertainRuns[id] = nil
                    }
                } catch NativeChatError.http(404) {
                    // Run table may have been evicted after host restart; rely on authoritative idle queue check below.
                    if generation == connection { uncertainRuns[id] = nil }
                }
            }
            guard generation == connection, view == selection else { return view }
            await reconcileMaterials(client, session: id, messages: payload.messages, generation: generation)
        } catch { if generation == connection, view == selection { record(error) } }
        if generation == connection, view == selection {
            let queueConfirmedIdle = await readQueue(scheduleWatch: true)
            if generation == connection, view == selection, historyLoaded {
                if uncertainSessions.contains(id), uncertainRuns[id] == nil, queueConfirmedIdle {
                    uncertainSessions.remove(id)
                }
                if uncertainSessions.contains(id) {
                    errorText = "此前运行结果尚未确认，请核对历史；不会自动重发。"
                }
            }
        }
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
        guard !Task.isCancelled, canSubmit, !isStreaming else { return }
        let generation = connection, original = draft, originalQuote = quote
        if selectedID == nil {
            guard let (id, view) = await createChat(preservingComposer: true),
                  connection == generation, selection == view, selectedID == id,
                  draft == original, quote == originalQuote else { return }
        }
        guard !Task.isCancelled, connection == generation, draft == original, quote == originalQuote else { return }
        await send()
    }

    func send() async {
        guard canSubmit, let client = api, let id = selectedID, !isStreaming else { return }
        await send(submission(), consumingComposer: true, client: client, id: id)
    }

    private func send(_ submission: Submission, consumingComposer: Bool, client: NativeChatTransport, id: String) async {
        guard !isStreaming, !composerBusy, queueStatus != "reconciling" else { return }
        guard !uncertainSessions.contains(id) else { errorText = "运行结果未确认，刷新历史后请先核对服务端状态。"; return }
        let generation = connection, view = selection
        operation = UUID()
        let sendOperation = operation
        localStreaming = true; errorText = nil; activeSession = id; runID = nil
        stopRequested = false; stopping = false; terminal = false; observedRun = false; sequences = [:]; stopKey = UUID().uuidString
        awaitingAdmission = consumingComposer ? submission : nil
        let task = Task { [weak self] in
            guard let self else { return }
            defer {
                if self.connection == generation, self.operation == sendOperation, self.localStreaming {
                    self.localStreaming = false; self.streamTask = nil; self.activeSession = nil; self.awaitingAdmission = nil
                }
            }
            do {
                try await client.stream(["target_role", "sessions", id, "chat", "stream"], body: try submission.body()) { [weak self] event in
                    guard let self, self.connection == generation else { throw CancellationError() }
                    try await self.receive(event, session: id, submission: submission)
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
                        if consumingComposer { self.rememberMaterials(submission, session: id) }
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
                await self.reconcileMaterials(client, session: id, messages: payload.messages, generation: generation)
            } catch { if self.connection == generation, self.selection == view { self.record(error) } }
            guard self.connection == generation, self.operation == sendOperation else { return }
            await self.refreshQueue()
        }
        streamTask = task
        await withTaskCancellationHandler(operation: { await task.value }, onCancel: { task.cancel() })
    }

    private func receive(_ event: NativeChatEvent, session id: String, submission: Submission) async throws {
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
            if let submitted = awaitingAdmission {
                awaitingAdmission = nil
                consume(submitted, session: id)
                rememberMaterials(submitted, session: id)
            }
            let userID = "\(runID ?? id):user"
            if visible, !messages.contains(where: { $0.id == userID }) {
                messages.append(MimiChatMessage(id: userID, role: "user", text: submission.message, runID: rid ?? runID))
            }
        }
        let hasMediaReferences = name == "genui.state" && (envelope["state_key"] ?? p["state_key"]) as? String == "mimi_media_evidence_v1"
        if visible, hasMediaReferences || ["assistant.delta", "message.delta", "text.delta", "assistant.completed",
                                            "turn.completed", "genui.block"].contains(name) {
            let mid = envelope["message_id"] ?? p["message_id"] ?? "\(runID ?? id):assistant"
            let key = String(describing: mid)
            if !messages.contains(where: { $0.id == key }) {
                messages.append(MimiChatMessage(id: key, role: "assistant", text: "", runID: rid ?? runID))
            }
            if let index = messages.firstIndex(where: { $0.id == key }) {
                if messages[index].runID == nil { messages[index].runID = rid ?? runID }
                if hasMediaReferences {
                    let state = (p["state"] ?? envelope["state"]) as? [String: Any]
                    let effectiveSession = (envelope["session_id"] ?? p["session_id"]) as? String ?? id
                    let refs = NativeGenUIReference.read(state, session: effectiveSession)
                    messages[index].genUIReferences.merge(refs) { _, new in new }
                } else if name == "genui.block" {
                    var record = p["block"] as? [String: Any] ?? p
                    record["markup"] = record["markup"] ?? record["delta"]
                    if let block = NativeGenUIBlock(record: record), !messages[index].blocks.contains(block) {
                        messages[index].blocks.append(block)
                    }
                } else if ["assistant.completed", "turn.completed"].contains(name), let content = p["content"] as? String {
                    messages[index].text = content
                } else {
                    messages[index].text += p["delta"] as? String ?? p["text"] as? String ?? ""
                }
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
        guard let client = api else { return }
        if !localStreaming {
            await stopQueuedRun(client)
            return
        }
        guard let id = activeSession, !stopping, !terminal else { return }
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
                        await reconcileMaterials(client, session: id, messages: payload.messages, generation: generation)
                    } catch { if connection == generation, operation == stopOperation { record(error) } }
                    if connection == generation, operation == stopOperation {
                        streamTask?.cancel()
                        await refreshQueue()
                    }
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

struct NativePendingAttachment: Identifiable, Equatable {
    enum Phase: Equatable { case uploading, ready, failed(String), deleting, deleteFailed }
    let id: String
    let url: URL
    let mime: String
    var phase: Phase = .uploading
    var material: Data?
    var name: String { url.lastPathComponent }
}

extension NativeChatStore {
    private struct Submission: Equatable {
        let draft: String
        let quote: String?
        let attachments: [NativePendingAttachment]

        var message: String {
            let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
            return text.isEmpty ? "请查看附件。" : text
        }

        func body() throws -> [String: Any] {
            var payload: [String: Any] = ["message": message]
            if let quote { payload["quote"] = quote }
            if !attachments.isEmpty {
                payload["attachments"] = try attachments.map { file -> [String: Any] in
                    guard let data = file.material else { throw NativeChatError.invalidResponse }
                    return ["request_key": file.id, "material_ref": try JSONSerialization.jsonObject(with: data)]
                }
            }
            return payload
        }
    }

    private func submission() -> Submission {
        Submission(draft: draft, quote: quote, attachments: pendingAttachments)
    }

    private func consume(_ submission: Submission, session: String) {
        if selectedID == session {
            if draft == submission.draft { draft = ""; drafts[session] = "" }
            if quote == submission.quote { quote = nil; savedQuotes[session] = nil }
        } else {
            if drafts[session] == submission.draft { drafts[session] = "" }
            if savedQuotes[session] == submission.quote { savedQuotes[session] = nil }
        }
        let keys = Set(submission.attachments.map(\.id))
        setFiles((fileDrafts[session] ?? []).filter { !keys.contains($0.id) }, for: session)
        for file in submission.attachments { removeLocalFile(file) }
    }

    private func resetQueue() {
        queuedMessages = []; queuedRunID = nil; queueStatus = "idle"; queueRevision = UUID()
    }

    func refreshQueue() async {
        _ = await readQueue(scheduleWatch: true)
    }

    @discardableResult
    private func readQueue(scheduleWatch: Bool) async -> Bool {
        guard let client = api, let session = selectedID else { return false }
        let generation = connection, view = selection
        let revision = UUID()
        queueRevision = revision
        let wasBusy = queueStatus != "idle" || !queuedMessages.isEmpty
        guard let snapshot = try? await client.queue(session),
              generation == connection, view == selection, queueRevision == revision else { return false }
        let previousItems = Set(queuedMessages.map(\.id))
        if snapshot.items.contains(where: { $0.status == "failed" && previousItems.contains($0.id) }) {
            errorText = "排队消息发送失败，请核对会话。"
        }
        queuedMessages = snapshot.items.filter { $0.status == "queued" }
        queuedRunID = snapshot.activeRunID
        queueStatus = snapshot.status
        if scheduleWatch && (wasBusy || snapshot.status != "idle" || !queuedMessages.isEmpty) {
            watchQueue(generation: generation, view: view)
        }
        if (wasBusy || snapshot.status != "idle"), !localStreaming || terminal,
           let payload = try? await historyPayload(client, id: session),
           generation == connection, view == selection, queueRevision == revision,
           !localStreaming || terminal {
            messages = payload.messages
            mergeTurnActivities(from: payload)
            await reconcileMaterials(client, session: session, messages: payload.messages, generation: generation)
        }
        return snapshot.status == "idle" && snapshot.activeRunID == nil && queuedMessages.isEmpty
    }

    private func watchQueue(generation: UUID, view: UUID) {
        guard queueWatch == nil else { return }
        queueWatch = Task { [weak self] in
            defer {
                if let self, self.connection == generation, self.selection == view { self.queueWatch = nil }
            }
            var idleSamples = 0
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard let self, !Task.isCancelled, self.connection == generation, self.selection == view else { return }
                await self.readQueue(scheduleWatch: false)
                idleSamples = self.queueStatus == "idle" && self.queuedMessages.isEmpty ? idleSamples + 1 : 0
                if idleSamples == 2 { return }
            }
        }
    }

    func enqueueMessage() async {
        guard canSubmit, let client = api, let session = selectedID, queueMutation == nil else { return }
        let generation = connection, view = selection, current = submission()
        let key = queueCommands[session].flatMap { $0.submission == current ? $0.key : nil } ?? UUID().uuidString
        queueCommands[session] = (current, key)
        let mutation = UUID()
        queueMutation = mutation
        composerBusy = true
        defer {
            if connection == generation, queueMutation == mutation {
                queueMutation = nil; composerBusy = false
            }
        }
        do {
            let item = try await client.enqueue(session, body: current.body(), key: key)
            guard generation == connection else { return }
            queueCommands[session] = nil
            if item.status != "cancelled" {
                rememberMaterials(current, session: session)
                consume(current, session: session)
            }
            if view == selection, item.status == "queued", !queuedMessages.contains(where: { $0.id == item.id }) {
                queuedMessages.append(item)
            }
            if view == selection { errorText = item.status == "failed" ? "排队消息发送失败，请核对会话。" : nil }
        } catch {
            if generation == connection {
                if case NativeChatError.http(let status) = error, [400, 401, 403, 413, 422].contains(status) {
                    queueCommands[session] = nil
                }
                if view == selection { record(error) }
            }
        }
        if generation == connection, view == selection { await refreshQueue() }
    }

    func deleteQueuedMessage(_ id: String) async {
        guard let client = api, let session = selectedID, queueMutation == nil else { return }
        let generation = connection, view = selection, mutation = UUID()
        queueMutation = mutation
        defer { if queueMutation == mutation { queueMutation = nil } }
        do {
            try await client.deleteQueue(session, item: id)
            if generation == connection, view == selection { queuedMessages.removeAll { $0.id == id }; errorText = nil }
        } catch {
            if generation == connection, view == selection { record(error) }
        }
        if generation == connection, view == selection { await refreshQueue() }
    }

    func steerActiveRun() async {
        guard canSteer, let client = api, let session = selectedID, let run = activeRunId else { return }
        let generation = connection, view = selection, current = submission()
        let key = steerCommand.flatMap { $0.run == run && $0.text == current.message ? $0.key : nil } ?? UUID().uuidString
        steerCommand = (run, current.message, key)
        composerBusy = true
        defer { if generation == connection { composerBusy = false } }
        do {
            try await client.steer(session, run: run, text: current.message, key: key)
            guard generation == connection else { return }
            steerCommand = nil
            consume(current, session: session)
            if view == selection { errorText = nil }
        } catch {
            if generation == connection, view == selection { record(error) }
        }
    }

    private func stopQueuedRun(_ client: NativeChatTransport) async {
        guard !remoteStopping, let session = selectedID, let run = queuedRunID else { return }
        let generation = connection, view = selection
        remoteStopping = true
        defer { if generation == connection { remoteStopping = false } }
        let key = remoteStopKeys[run] ?? UUID().uuidString
        remoteStopKeys[run] = key
        do {
            _ = try await client.json(["target_role", "sessions", session, "runs", run, "stop"],
                                      body: ["scope": "current_turn", "request_key": key])
        } catch NativeChatError.http(let status) where [404, 409].contains(status) {
            // Refresh the queue when completion wins the stop race.
        } catch {
            if generation == connection, view == selection { record(error) }
        }
        if generation == connection, view == selection { await refreshQueue() }
    }

    var attachmentScope: UUID { selection }

    func addAttachment(url: URL, mime: String? = nil, scope: UUID) async {
        await addAttachment(name: url.lastPathComponent, mime: mime, scope: scope) { destination in
            let granted = url.startAccessingSecurityScopedResource()
            defer { if granted { url.stopAccessingSecurityScopedResource() } }
            try FileManager.default.copyItem(at: url, to: destination)
        }
    }

    func addAttachment(data: Data, name: String, mime: String, scope: UUID) async {
        await addAttachment(name: name, mime: mime, scope: scope) { destination in
            try data.write(to: destination, options: [.atomic, .completeFileProtection])
        }
    }

    private func addAttachment(name: String, mime: String?, scope: UUID, stage: (URL) throws -> Void) async {
        guard scope == selection, isConnected, !composerBusy, let client = api else { return }
        let generation = connection
        if selectedID == nil {
            guard let (_, view) = await createChat(preservingComposer: true), connection == generation, view == selection else { return }
        }
        guard let session = selectedID else { return }
        let safeName = (name as NSString).lastPathComponent
        guard !["", ".", ".."].contains(safeName) else { return }
        let id = UUID().uuidString
        let root = stagingDirectory ?? FileManager.default.temporaryDirectory.appendingPathComponent("mimi-chat-\(UUID())")
        stagingDirectory = root
        let directory = root.appendingPathComponent(id, isDirectory: true)
        let target = directory.appendingPathComponent(safeName)
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            try stage(target)
            let type = mime ?? UTType(filenameExtension: target.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
            let file = NativePendingAttachment(id: id, url: target, mime: type)
            setFiles((fileDrafts[session] ?? []) + [file], for: session)
            await upload(file, client: client, session: session)
        } catch {
            try? FileManager.default.removeItem(at: directory)
            if selectedID == session { errorText = "无法读取此附件。" }
        }
    }

    func attachmentImportFailed(scope: UUID) {
        if scope == selection { errorText = "无法读取此附件。" }
    }

    private func setFiles(_ files: [NativePendingAttachment], for session: String) {
        fileDrafts[session] = files.isEmpty ? nil : files
        if selectedID == session { pendingAttachments = files }
    }

    private func updateFile(_ file: NativePendingAttachment, session: String) {
        guard var files = fileDrafts[session], let index = files.firstIndex(where: { $0.id == file.id }) else { return }
        files[index] = file
        setFiles(files, for: session)
    }

    private func removeLocalFile(_ file: NativePendingAttachment) {
        try? FileManager.default.removeItem(at: file.url.deletingLastPathComponent())
    }

    private func upload(_ file: NativePendingAttachment, client: NativeChatTransport, session: String) async {
        let generation = connection
        var result = file
        result.phase = .uploading
        updateFile(result, session: session)
        do {
            result.material = try await client.uploadAttachment(session, key: file.id, url: file.url, mime: file.mime)
            result.phase = .ready
        } catch {
            result.phase = .failed((error as? NativeChatError)?.errorDescription ?? "登记失败")
        }
        guard generation == connection else { return }
        if fileDrafts[session]?.first(where: { $0.id == file.id })?.phase == .deleting {
            await settleAttachmentDeletion(result, client: client, session: session)
        } else {
            updateFile(result, session: session)
        }
    }

    func retryAttachment(_ id: String) async {
        guard !composerBusy, let client = api, let session = selectedID,
              let file = pendingAttachments.first(where: { $0.id == id }), case .failed = file.phase else { return }
        await upload(file, client: client, session: session)
    }

    func deleteAttachment(_ id: String) async {
        guard !composerBusy, let client = api, let session = selectedID,
              var file = pendingAttachments.first(where: { $0.id == id }),
              file.phase != .deleting,
              queueCommands[session]?.submission.attachments.contains(where: { $0.id == id }) != true,
              awaitingAdmission?.attachments.contains(where: { $0.id == id }) != true,
              !uncertainSessions.contains(session) else { return }
        let uploading = file.phase == .uploading
        file.phase = .deleting
        updateFile(file, session: session)
        if !uploading { await settleAttachmentDeletion(file, client: client, session: session) }
    }

    private func settleAttachmentDeletion(_ file: NativePendingAttachment, client: NativeChatTransport, session: String) async {
        let generation = connection, id = file.id
        do {
            try await client.cancelAttachment(session, key: id)
            guard generation == connection else { return }
            setFiles((fileDrafts[session] ?? []).filter { $0.id != id }, for: session)
            removeLocalFile(file)
        } catch {
            guard generation == connection else { return }
            var failed = file
            failed.phase = .deleteFailed
            updateFile(failed, session: session)
        }
    }

    private func rememberMaterials(_ submission: Submission, session: String) {
        let keys = submission.attachments.map(\.id)
        if !keys.isEmpty { materialBatches[session, default: []].insert(keys) }
    }

    private func reconcileMaterials(_ client: NativeChatTransport, session: String, messages: [MimiChatMessage], generation: UUID) async {
        guard generation == connection, let batches = materialBatches[session], !batches.isEmpty,
              bindingSessions.insert(session).inserted else { return }
        defer { if generation == connection { bindingSessions.remove(session) } }
        for message in messages where message.role == "user" && batches.contains(message.materialKeys) {
            do {
                try await client.bindAttachments(session, keys: message.materialKeys, message: message.id)
                guard generation == connection else { return }
                materialBatches[session]?.remove(message.materialKeys)
            } catch {
                if generation == connection, selectedID == session { errorText = "附件已提交，消息绑定待确认。刷新会话可重试绑定。" }
            }
            if generation != connection { return }
        }
    }

    func quoteMessage(_ message: MimiChatMessage) {
        guard messages.contains(where: { $0.id == message.id }), !message.actionText.isEmpty else { return }
        quote = String(message.actionText.prefix(4000)).split(separator: "\n", omittingEmptySubsequences: false)
            .map { "> " + $0 }.joined(separator: "\n")
    }

    func clearQuote() { quote = nil }

    func editMessage(_ message: MimiChatMessage) {
        guard message.role == "user", messages.contains(where: { $0.id == message.id }) else { return }
        draft = message.text
    }

    func regenerationSource(_ message: MimiChatMessage) -> MimiChatMessage? {
        guard message.role == "assistant", message.isPersisted,
              let index = messages.firstIndex(where: { $0.id == message.id }) else { return nil }
        let prompts = messages[..<index].filter { $0.role == "user" && !$0.text.isEmpty }
        if let run = message.runID, let matched = prompts.last(where: { $0.runID == run }) { return matched }
        return prompts.last
    }

    func regenerateMessage(_ message: MimiChatMessage) async {
        guard let client = api, isConnected, let id = selectedID, let source = regenerationSource(message) else { return }
        await send(Submission(draft: source.text, quote: nil, attachments: []), consumingComposer: false, client: client, id: id)
    }

    private func ratingKey(_ message: MimiChatMessage, session: String) -> String { session + "\u{0}" + message.id }

    func ratingValue(_ message: MimiChatMessage) -> String? {
        guard let session = message.nativeSessionID ?? selectedID else { return nil }
        return ratings[ratingKey(message, session: session)]?.value
    }

    func loadRating(_ message: MimiChatMessage) async {
        guard message.role == "assistant", message.isPersisted, let client = api,
              let session = message.nativeSessionID ?? selectedID else { return }
        let key = ratingKey(message, session: session), generation = connection
        guard ratings[key] == nil, !ratingInFlight.contains(key),
              let rating = try? await client.rating(session, message: message.id),
              generation == connection, ratings[key] == nil, !ratingInFlight.contains(key) else { return }
        ratings[key] = rating
    }

    func rateMessage(_ message: MimiChatMessage, value: String) async {
        guard ["up", "down"].contains(value), isConnected, message.role == "assistant", message.isPersisted,
              messages.contains(where: { $0.id == message.id && $0.isPersisted }),
              let client = api, let session = message.nativeSessionID ?? selectedID else { return }
        let key = ratingKey(message, session: session), generation = connection, view = selection
        guard ratingInFlight.insert(key).inserted else { return }
        defer { if generation == connection { ratingInFlight.remove(key) } }
        do {
            let command: (value: String?, version: Int, key: String)
            if let pending = ratingCommands[key] {
                command = pending
            } else {
                let current: NativeMessageRating
                if let cached = ratings[key] { current = cached }
                else { current = try await client.rating(session, message: message.id) }
                guard generation == connection, view == selection else { return }
                command = (current.value == value ? nil : value, current.version, UUID().uuidString)
                ratingCommands[key] = command
            }
            let (rating, applied) = try await client.rate(session, message: message.id, value: command.value,
                                                         version: command.version, key: command.key)
            guard generation == connection else { return }
            ratingCommands[key] = nil
            ratings[key] = rating
            if view == selection { errorText = applied ? nil : "评价已更新，请重新选择。" }
        } catch {
            guard generation == connection else { return }
            if case NativeChatError.http(let status) = error, (400..<500).contains(status) {
                ratingCommands[key] = nil; ratings[key] = nil
            }
            if view == selection { record(error) }
        }
    }
}

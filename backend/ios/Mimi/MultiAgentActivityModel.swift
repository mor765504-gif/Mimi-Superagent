import Foundation

/// Semantic tone used by Wanzi expressions and multi-agent status badges.
enum WanziSemanticTone: String, Codable, Equatable, Sendable {
    case ok
    case busy
    case warning
    case bad
    case rest
}

/// Seven pixel-art Wanzi expression states mapped to bundled `Mimi-wanzi-*` assets.
enum WanziExpressionState: String, Codable, Equatable, CaseIterable, Sendable {
    case idle
    case thinking
    case running
    case done
    case blocked
    case wait_auth
    case sleeping

    var assetName: String {
        "Mimi-wanzi-\(rawValue)"
    }

    var chineseLabel: String {
        switch self {
        case .idle: return "待派出"
        case .thinking: return "在想"
        case .running: return "运行中"
        case .done: return "已完成"
        case .blocked: return "需处理"
        case .wait_auth: return "等待授权"
        case .sleeping: return "休息中"
        }
    }

    var tone: WanziSemanticTone {
        switch self {
        case .idle, .done: return .ok
        case .thinking, .running: return .busy
        case .wait_auth: return .warning
        case .blocked: return .bad
        case .sleeping: return .rest
        }
    }

    static func from(_ status: MultiAgentTaskStatus) -> WanziExpressionState {
        status.wanziExpression
    }
}

/// Canonical 8-state multi-agent task status defined by `mimi-ui/1`.
enum MultiAgentTaskStatus: String, Codable, Equatable, CaseIterable, Sendable {
    case idle
    case thinking
    case running
    case done
    case blocked
    case wait_auth
    case sleeping
    case cancelled

    var isTerminal: Bool {
        switch self {
        case .done, .blocked, .cancelled:
            return true
        case .idle, .thinking, .running, .wait_auth, .sleeping:
            return false
        }
    }

    var wanziExpression: WanziExpressionState {
        switch self {
        case .idle: return .idle
        case .thinking: return .thinking
        case .running: return .running
        case .done: return .done
        case .blocked: return .blocked
        case .wait_auth: return .wait_auth
        case .sleeping, .cancelled: return .sleeping
        }
    }

    var chineseLabel: String {
        switch self {
        case .idle: return "待派出"
        case .thinking: return "在想"
        case .running: return "运行中"
        case .done: return "已完成"
        case .blocked: return "需处理"
        case .wait_auth: return "等待授权"
        case .sleeping: return "休息中"
        case .cancelled: return "已取消"
        }
    }

    var tone: WanziSemanticTone {
        if self == .cancelled { return .rest }
        return wanziExpression.tone
    }

    var fallbackSymbolName: String {
        switch self {
        case .idle: return "circle.dashed"
        case .thinking: return "ellipsis.bubble"
        case .running: return "bolt.circle.fill"
        case .done: return "checkmark.circle.fill"
        case .blocked: return "exclamationmark.triangle.fill"
        case .wait_auth: return "person.badge.key.fill"
        case .sleeping: return "moon.zzz.fill"
        case .cancelled: return "xmark.circle.fill"
        }
    }

    /// Deterministically maps canonical statuses, backend `mimi_orchestration` states,
    /// and Workshop aliases while preserving the fail-closed rule (`UNKNOWN`, `RECONCILING`,
    /// and `TERMINAL` with `quiet == false` never collapse into `idle` or `done`).
    static func from(
        _ raw: String?,
        phase: String? = nil,
        waitingReason: String? = nil,
        repairKind: String? = nil,
        stopRequested: Bool = false,
        admissionHeld: Bool = false,
        quiet: Bool? = nil
    ) -> MultiAgentTaskStatus {
        if stopRequested {
            return .cancelled
        }

        let normWaiting = normalizeToken(waitingReason)
        let normRepair = normalizeToken(repairKind)
        for reason in [normRepair, normWaiting].compactMap({ $0 }) {
            if waitAuthTokens.contains(reason) { return .wait_auth }
            if sleepingTokens.contains(reason) { return .sleeping }
            if blockedTokens.contains(reason) { return .blocked }
        }

        if admissionHeld {
            return .sleeping
        }

        let normPhase = normalizeToken(phase)
        let normRaw = normalizeToken(raw)

        // Fail-closed: AWAITING_QUIET / TERMINAL with quiet == false stays running (never done/idle).
        if normPhase == "terminal" && quiet == false {
            return .running
        }
        if normPhase == "unknown" || normPhase == "reconciling" {
            return .blocked
        }

        if let normRaw {
            if waitAuthTokens.contains(normRaw) { return .wait_auth }
            if cancelledTokens.contains(normRaw) { return .cancelled }
            if blockedTokens.contains(normRaw) { return .blocked }
            if sleepingTokens.contains(normRaw) { return .sleeping }
            if runningTokens.contains(normRaw) { return .running }
            if thinkingTokens.contains(normRaw) { return .thinking }
            if doneTokens.contains(normRaw) {
                return quiet == false ? .running : .done
            }
            if idleTokens.contains(normRaw) {
                if let normPhase {
                    if normPhase == "running" { return .running }
                    if thinkingPhaseTokens.contains(normPhase) { return .thinking }
                    if normPhase == "stopping" { return .cancelled }
                }
                return .idle
            }
            // Unknown non-empty status token fails closed rather than pretending idle/done.
            return .blocked
        }

        if let normPhase {
            if normPhase == "stopping" || normPhase == "cancel_requested" || normPhase == "cancelled" {
                return .cancelled
            }
            if normPhase == "running" { return .running }
            if thinkingPhaseTokens.contains(normPhase) { return .thinking }
            if normPhase == "terminal" {
                if quiet == true { return .done }
                if quiet == false { return .running }
                return .blocked
            }
            return .blocked
        }

        return .idle
    }

    private static func normalizeToken(_ value: String?) -> String? {
        guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return nil
        }
        return trimmed.lowercased().replacingOccurrences(of: "-", with: "_")
    }

    private static let idleTokens: Set<String> = [
        "idle", "planned", "ready", "native_open", "open", "pending",
        "wait_dependency", "wait_resource"
    ]

    private static let thinkingTokens: Set<String> = [
        "thinking", "reserved", "bound", "starting", "queued", "spawning",
        "spawn_requested", "reasoning"
    ]

    private static let thinkingPhaseTokens: Set<String> = [
        "reserved", "bound", "starting"
    ]

    private static let runningTokens: Set<String> = [
        "running", "in_progress", "active", "writing", "searching",
        "native_awaiting_quiet", "awaiting_quiet", "executing", "started"
    ]

    private static let doneTokens: Set<String> = [
        "done", "completed", "complete", "satisfied", "native_satisfied",
        "accepted", "delivered", "success", "succeeded", "exited"
    ]

    private static let blockedTokens: Set<String> = [
        "blocked", "failed", "failed_acceptance", "native_failed",
        "native_unknown", "reconciling", "unknown", "error",
        "wait_capability", "wait_environment", "wait_provider", "wait_input",
        "deadline_exceeded", "result_verification_failed", "acceptance_failed",
        "effect_class_blocks_auto_retry"
    ]

    private static let waitAuthTokens: Set<String> = [
        "wait_auth", "waiting_auth", "auth_required", "routine_auth_required",
        "waiting_user", "wait_user", "waiting_takeover", "wait_takeover",
        "needs_auth", "takeover"
    ]

    private static let sleepingTokens: Set<String> = [
        "sleeping", "wait_hold", "deferred_quiet_hours", "held", "paused", "on_hold"
    ]

    private static let cancelledTokens: Set<String> = [
        "cancelled", "canceled", "cancel_requested", "stopping", "stopped",
        "native_cancelled"
    ]
}

/// Canonical task/worker node inside a multi-agent coordination card.
struct MultiAgentTaskItem: Identifiable, Equatable, Codable, Sendable {
    let task_id: String
    var attempt_id: String?
    var run_id: String
    var parent_task_id: String?
    var agent_id: String?
    var seat_id: String?
    var agent_name: String?
    var model: String?
    var status: MultiAgentTaskStatus
    var summary: String?
    var detail: String?
    var progress: String?
    var updated_at: Double?

    var id: String { task_id }

    var displayTitle: String {
        for candidate in [summary, agent_name, seat_id, agent_id] {
            if let text = candidate?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                return text
            }
        }
        return task_id
    }

    var displayAgentName: String {
        for candidate in [agent_name, seat_id, agent_id] {
            if let text = candidate?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                return text
            }
        }
        return "协作者"
    }

    var displayModel: String {
        if let model = model?.trimmingCharacters(in: .whitespacesAndNewlines), !model.isEmpty {
            return model
        }
        return "模型未知"
    }
}

/// Per-run multi-agent coordination card rendered inline in chat.
struct MultiAgentTurnCard: Identifiable, Equatable, Codable, Sendable {
    static let defaultTitle = "秘秘 · 正在协调任务"

    let run_id: String
    var title: String
    var summary: String?
    var tasks: [MultiAgentTaskItem]
    var completed_count: Int
    var total_count: Int
    var isCompleted: Bool
    var updated_at: Double?

    var id: String { run_id }

    init(
        run_id: String,
        title: String = MultiAgentTurnCard.defaultTitle,
        summary: String? = nil,
        tasks: [MultiAgentTaskItem] = [],
        completed_count: Int = 0,
        total_count: Int = 0,
        isCompleted: Bool = false,
        updated_at: Double? = nil
    ) {
        self.run_id = run_id
        self.title = title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? MultiAgentTurnCard.defaultTitle : title
        self.summary = summary
        self.tasks = tasks
        self.completed_count = completed_count
        self.total_count = total_count
        self.isCompleted = isCompleted
        self.updated_at = updated_at
    }
}

/// Pure-Foundation reducer for live `collab.*` / `subagent.*` SSE frames and persisted `collab_runs`.
enum MultiAgentActivityReducer {
    /// Applies a single SSE event (`collab.*` or `subagent.*`) into `state`.
    /// Enforces monotonic `seq` deduplication per `runID` and terminal status dominance.
    @discardableResult
    static func apply(
        eventName: String,
        payload: [String: Any],
        runID: String,
        seq: Int?,
        state: inout [String: MultiAgentTurnCard],
        sequences: inout [String: Int]
    ) -> Bool {
        let isEnvelope = (payload["contract"] as? String) == "mimi-ui/1"
        let envelope = payload
        let inner = isEnvelope ? (payload["payload"] as? [String: Any] ?? payload) : payload

        let resolvedName: String = {
            if let explicit = nonEmptyString(envelope["type"]) { return explicit }
            if eventName == "message", let innerEvent = nonEmptyString(envelope["event"]) { return innerEvent }
            return eventName
        }()

        // Hidden CoT frames must remain suppressed.
        if resolvedName == "subagent.thinking" {
            return false
        }

        let isCollab = resolvedName.hasPrefix("collab.")
        let isSubagent = resolvedName.hasPrefix("subagent.") || resolvedName == "subagent_progress"
        guard isCollab || isSubagent else {
            return false
        }

        let effectiveRunID = nonEmptyString(runID)
            ?? nonEmptyString(inner["run_id"])
            ?? nonEmptyString(envelope["run_id"])
            ?? ""
        guard !effectiveRunID.isEmpty else {
            return false
        }

        if let effectiveSeq = seq ?? intValue(envelope["seq"]) ?? intValue(inner["seq"]) {
            if let previous = sequences[effectiveRunID], effectiveSeq <= previous {
                return false
            }
            sequences[effectiveRunID] = effectiveSeq
        }

        var card = state[effectiveRunID] ?? MultiAgentTurnCard(run_id: effectiveRunID)
        let eventTimestamp = parseTimestamp(inner, envelope: envelope)

        switch resolvedName {
        case "collab.plan":
            if let title = nonEmptyString(inner["title"]) {
                card.title = title
            }
            if let summary = extractRunSummary(inner) {
                card.summary = summary
            }
            if let rawTasks = inner["tasks"] as? [[String: Any]] {
                let parsedTasks = rawTasks.compactMap { parseTask($0, fallbackRunID: effectiveRunID, envelope: envelope, defaultStatus: .idle) }
                card.tasks = mergeTaskLists(existing: card.tasks, incoming: parsedTasks)
            }
            let explicitTotal = intValue(inner["total_count"])
            card.total_count = max(explicitTotal ?? 0, card.tasks.count, card.total_count)
            let derivedDone = card.tasks.filter { $0.status == .done }.count
            if let explicitCompleted = intValue(inner["completed_count"]), card.tasks.isEmpty || explicitCompleted >= derivedDone {
                card.completed_count = card.total_count > 0 ? min(explicitCompleted, card.total_count) : explicitCompleted
            } else {
                card.completed_count = derivedDone
            }
            card.updated_at = eventTimestamp ?? card.updated_at

        case "collab.task.updated", "collab.worker.status":
            if let title = nonEmptyString(inner["title"]), card.title == MultiAgentTurnCard.defaultTitle {
                card.title = title
            }
            if let item = parseTask(inner, fallbackRunID: effectiveRunID, envelope: envelope, defaultStatus: .running) {
                card.tasks = upsertTask(item, into: card.tasks)
            }
            let explicitTotal = intValue(inner["total_count"])
            card.total_count = max(explicitTotal ?? 0, card.tasks.count, card.total_count)
            let derivedDone = card.tasks.filter { $0.status == .done }.count
            if let explicitCompleted = intValue(inner["completed_count"]), explicitCompleted >= derivedDone {
                card.completed_count = card.total_count > 0 ? min(explicitCompleted, card.total_count) : explicitCompleted
            } else {
                card.completed_count = derivedDone
            }
            card.updated_at = eventTimestamp ?? card.updated_at

        case "collab.completed":
            if let title = nonEmptyString(inner["title"]) {
                card.title = title
            }
            if let summary = extractRunSummary(inner) {
                card.summary = summary
            }
            if let rawTasks = inner["tasks"] as? [[String: Any]] {
                let parsedTasks = rawTasks.compactMap { parseTask($0, fallbackRunID: effectiveRunID, envelope: envelope, defaultStatus: .done) }
                card.tasks = mergeTaskLists(existing: card.tasks, incoming: parsedTasks)
            }
            let finalStatus = parseStatus(inner, fallback: .done)
            let settledStatus: MultiAgentTaskStatus = {
                switch finalStatus {
                case .blocked: return .blocked
                case .cancelled: return .cancelled
                default: return .done
                }
            }()
            card.tasks = card.tasks.map { task in
                guard !task.status.isTerminal else { return task }
                var copy = task
                copy.status = settledStatus
                if copy.updated_at == nil { copy.updated_at = eventTimestamp }
                return copy
            }
            let explicitTotal = intValue(inner["total_count"])
            card.total_count = max(explicitTotal ?? 0, card.tasks.count, card.total_count)
            let derivedDone = card.tasks.filter { $0.status == .done }.count
            if let explicitCompleted = intValue(inner["completed_count"]), card.tasks.isEmpty || explicitCompleted >= derivedDone {
                card.completed_count = card.total_count > 0 ? min(explicitCompleted, card.total_count) : explicitCompleted
            } else {
                card.completed_count = derivedDone
            }
            card.isCompleted = true
            card.updated_at = eventTimestamp ?? card.updated_at

        default:
            // Legacy subagent.* compatibility
            let fallbackStatus = subagentDefaultStatus(eventName: resolvedName)
            if let item = parseSubagentTask(inner, eventName: resolvedName, fallbackRunID: effectiveRunID, envelope: envelope, defaultStatus: fallbackStatus) {
                card.tasks = upsertTask(item, into: card.tasks)
            }
            card.total_count = max(card.total_count, card.tasks.count)
            card.completed_count = card.tasks.filter { $0.status == .done }.count
            card.updated_at = eventTimestamp ?? card.updated_at
        }

        state[effectiveRunID] = card
        return true
    }

    /// Hydrates persisted `collab_runs` snapshots from `GET .../messages`.
    /// Applies fail-closed cold reload rules: `running` or `thinking` without confirmed live
    /// execution / heartbeat settles to `.blocked` rather than fabricating live progress.
    static func hydrateFromHistory(_ rawRuns: [[String: Any]]) -> [String: MultiAgentTurnCard] {
        var result: [String: MultiAgentTurnCard] = [:]
        for rawRun in rawRuns {
            guard let runID = nonEmptyString(rawRun["run_id"]) else { continue }
            let runLiveConfirmed = isLiveConfirmed(rawRun)
            let runStatusRaw = nonEmptyString(rawRun["status"])
            let runStatus = runStatusRaw.map {
                MultiAgentTaskStatus.from(
                    $0,
                    phase: nonEmptyString(rawRun["phase"]),
                    waitingReason: nonEmptyString(rawRun["waiting_reason"]),
                    stopRequested: boolValue(rawRun["stop_requested"]) ?? false,
                    admissionHeld: boolValue(rawRun["admission_held"]) ?? false,
                    quiet: boolValue(rawRun["quiet"])
                )
            }
            let runIsTerminal = runStatus?.isTerminal ?? false

            let rawTasks = rawRun["tasks"] as? [[String: Any]] ?? []
            var tasks: [MultiAgentTaskItem] = []
            var hadUnconfirmedColdTask = false
            for rawTask in rawTasks {
                let defaultTaskStatus: MultiAgentTaskStatus = runIsTerminal ? (runStatus ?? .done) : .idle
                guard var item = parseTask(rawTask, fallbackRunID: runID, envelope: nil, defaultStatus: defaultTaskStatus) else {
                    continue
                }
                let taskLiveConfirmed = runLiveConfirmed || isLiveConfirmed(rawTask)
                if (item.status == .running || item.status == .thinking) && !taskLiveConfirmed {
                    // Fail-closed cold reload: never leave unconfirmed tasks spinning as running/thinking.
                    hadUnconfirmedColdTask = true
                    if let runStatus, runStatus == .cancelled || runStatus == .blocked {
                        item.status = runStatus
                    } else {
                        item.status = .blocked
                    }
                }
                tasks = upsertTask(item, into: tasks)
            }

            let title = nonEmptyString(rawRun["title"]) ?? MultiAgentTurnCard.defaultTitle
            let summary = extractRunSummary(rawRun)
            let totalCount = max(intValue(rawRun["total_count"]) ?? 0, tasks.count)
            let derivedDone = tasks.filter { $0.status == .done }.count
            let completedCount: Int = {
                if let explicit = intValue(rawRun["completed_count"]), tasks.isEmpty || explicit <= totalCount {
                    return max(explicit, derivedDone)
                }
                return derivedDone
            }()
            let isCompleted: Bool = {
                if let explicit = boolValue(rawRun["is_completed"]) ?? boolValue(rawRun["completed"]) {
                    return explicit
                }
                if runIsTerminal { return true }
                if hadUnconfirmedColdTask { return false }
                if let runStatus, !runStatus.isTerminal { return false }
                return !tasks.isEmpty && tasks.count >= totalCount && tasks.allSatisfy { $0.status.isTerminal }
            }()

            let card = MultiAgentTurnCard(
                run_id: runID,
                title: title,
                summary: summary,
                tasks: tasks,
                completed_count: totalCount > 0 ? min(completedCount, totalCount) : completedCount,
                total_count: totalCount,
                isCompleted: isCompleted,
                updated_at: parseTimestamp(rawRun, envelope: nil)
            )
            if let existing = result[runID] {
                var merged = [runID: existing]
                mergeCard(card, into: &merged)
                result = merged
            } else {
                result[runID] = card
            }
        }
        return result
    }

    /// Convenience adapter for top-level `collab_runs` JSON maps keyed by `run_id`.
    static func hydrateFromHistoryMap(_ rawMap: [String: Any]) -> [String: MultiAgentTurnCard] {
        let runs: [[String: Any]] = rawMap.compactMap { key, value in
            guard var dict = value as? [String: Any] else { return nil }
            if nonEmptyString(dict["run_id"]) == nil {
                dict["run_id"] = key
            }
            return dict
        }
        return hydrateFromHistory(runs)
    }

    /// Non-destructively merges hydrated history cards into live/existing state,
    /// preserving terminal status dominance.
    static func mergeHistory(_ hydrated: [String: MultiAgentTurnCard], into state: inout [String: MultiAgentTurnCard]) {
        for (_, incoming) in hydrated {
            mergeCard(incoming, into: &state)
        }
    }

    // MARK: - Private Helpers

    private static func mergeCard(_ incoming: MultiAgentTurnCard, into state: inout [String: MultiAgentTurnCard]) {
        guard var existing = state[incoming.run_id] else {
            state[incoming.run_id] = incoming
            return
        }
        if existing.title == MultiAgentTurnCard.defaultTitle, incoming.title != MultiAgentTurnCard.defaultTitle {
            existing.title = incoming.title
        }
        if let summary = incoming.summary, !summary.isEmpty {
            existing.summary = summary
        }
        existing.tasks = mergeTaskLists(existing: existing.tasks, incoming: incoming.tasks)
        existing.total_count = max(existing.total_count, incoming.total_count, existing.tasks.count)
        let derivedDone = existing.tasks.filter { $0.status == .done }.count
        existing.completed_count = max(derivedDone, existing.isCompleted ? existing.completed_count : incoming.completed_count)
        if existing.total_count > 0 {
            existing.completed_count = min(existing.completed_count, existing.total_count)
        }
        // Terminal state dominance at card level
        existing.isCompleted = existing.isCompleted || incoming.isCompleted
        existing.updated_at = incoming.updated_at ?? existing.updated_at
        state[incoming.run_id] = existing
    }

    private static func isLiveConfirmed(_ raw: [String: Any]) -> Bool {
        if boolValue(raw["live_confirmed"]) == true { return true }
        if boolValue(raw["heartbeat_confirmed"]) == true { return true }
        if boolValue(raw["confirmed"]) == true { return true }
        if raw["heartbeat_at"] != nil || raw["last_heartbeat_at"] != nil { return true }

        let policy = nonEmptyString(raw["disconnect_policy"])?.lowercased()
        let phase = nonEmptyString(raw["attempt_phase"])?.uppercased() ?? nonEmptyString(raw["phase"])?.uppercased()
        let quiet = boolValue(raw["quiet"])

        if policy == "client_disconnect_preserves_workers" && quiet != true {
            return true
        }
        if let phase, ["BOUND", "RUNNING", "STARTING", "STOPPING"].contains(phase), quiet == false {
            return true
        }
        return false
    }

    private static func parseTask(
        _ raw: [String: Any],
        fallbackRunID: String,
        envelope: [String: Any]?,
        defaultStatus: MultiAgentTaskStatus
    ) -> MultiAgentTaskItem? {
        let runID = nonEmptyString(raw["run_id"]) ?? fallbackRunID
        let taskID = resolveCanonicalTaskID(raw, runID: runID)
        guard !taskID.isEmpty else { return nil }

        let attemptID = nonEmptyString(raw["attempt_id"])
        let parentTaskID = nonEmptyString(raw["parent_task_id"])
        let agentID = resolveAgentID(raw)
        let seatID = resolveSeatID(raw, fallbackAgentID: agentID)
        let agentName = resolveAgentName(raw, seatID: seatID, agentID: agentID)
        let model = resolveModel(raw)
        let status = parseStatus(raw, fallback: defaultStatus)
        let summary = resolveSummary(raw)
        let detail = resolveDetail(raw)
        let progress = resolveProgress(raw)
        let updatedAt = parseTimestamp(raw, envelope: envelope)

        return MultiAgentTaskItem(
            task_id: taskID,
            attempt_id: attemptID,
            run_id: runID,
            parent_task_id: parentTaskID,
            agent_id: agentID,
            seat_id: seatID,
            agent_name: agentName,
            model: model,
            status: status,
            summary: summary,
            detail: detail,
            progress: progress,
            updated_at: updatedAt
        )
    }

    private static func parseSubagentTask(
        _ raw: [String: Any],
        eventName: String,
        fallbackRunID: String,
        envelope: [String: Any]?,
        defaultStatus: MultiAgentTaskStatus
    ) -> MultiAgentTaskItem? {
        let runID = nonEmptyString(raw["run_id"]) ?? fallbackRunID
        let agentID = resolveAgentID(raw)
        let taskID = resolveLegacySubagentTaskID(raw, runID: runID, agentID: agentID)
        let attemptID = nonEmptyString(raw["attempt_id"])
        let parentTaskID = nonEmptyString(raw["parent_task_id"])
        let seatID = resolveSeatID(raw, fallbackAgentID: agentID)
        let agentName = resolveAgentName(raw, seatID: seatID, agentID: agentID)
        let model = resolveModel(raw)
        let status: MultiAgentTaskStatus = {
            if nonEmptyString(raw["status"]) != nil {
                return parseStatus(raw, fallback: defaultStatus)
            }
            return defaultStatus
        }()
        let summary = resolveSummary(raw)
        let detail = resolveDetail(raw) ?? (eventName == "subagent.tool" ? nonEmptyString(raw["tool_name"]) : nil)
        let progress = resolveProgress(raw)
        let updatedAt = parseTimestamp(raw, envelope: envelope)

        return MultiAgentTaskItem(
            task_id: taskID,
            attempt_id: attemptID,
            run_id: runID,
            parent_task_id: parentTaskID,
            agent_id: agentID,
            seat_id: seatID,
            agent_name: agentName,
            model: model,
            status: status,
            summary: summary,
            detail: detail,
            progress: progress,
            updated_at: updatedAt
        )
    }

    private static func resolveCanonicalTaskID(_ raw: [String: Any], runID: String) -> String {
        if let taskID = nonEmptyString(raw["task_id"]) { return taskID }
        if let attemptID = nonEmptyString(raw["attempt_id"]) { return attemptID }
        if let activityID = nonEmptyString(raw["activity_id"]) { return activityID }
        if let subagentID = nonEmptyString(raw["subagent_id"]) { return "subagent:\(subagentID)" }
        let agentID = resolveAgentID(raw)
        return resolveLegacySubagentTaskID(raw, runID: runID, agentID: agentID)
    }

    private static func resolveLegacySubagentTaskID(_ raw: [String: Any], runID: String, agentID: String?) -> String {
        if let activityID = nonEmptyString(raw["activity_id"]) { return activityID }
        if let subagentID = nonEmptyString(raw["subagent_id"]) { return "subagent:\(subagentID)" }
        if let attemptID = nonEmptyString(raw["attempt_id"]) { return attemptID }
        if let taskID = nonEmptyString(raw["task_id"]) { return taskID }
        if let nativeRef = raw["native_ref"] as? [String: Any],
           let executionID = nonEmptyString(nativeRef["execution_id"]) {
            return executionID
        }
        if let delegationID = nonEmptyString(raw["delegation_id"]) {
            if let idx = intValue(raw["task_index"]) {
                return "subagent:\(delegationID):\(idx)"
            }
            return "subagent:\(delegationID)"
        }
        if let childSessionID = nonEmptyString(raw["child_session_id"]) {
            return "subagent:\(childSessionID)"
        }
        if let idx = intValue(raw["task_index"]) {
            return "\(runID):subagent:\(idx)"
        }
        return "\(runID):agent:\(agentID ?? "external")"
    }

    private static func resolveAgentID(_ raw: [String: Any]) -> String? {
        let nativeRef = raw["native_ref"] as? [String: Any]
        for candidate in [
            raw["subagent_id"],
            raw["agent_id"],
            raw["runtime"],
            raw["id"],
            nativeRef?["runtime"],
            raw["child_session_id"],
            raw["oar_runtime"],
            raw["model"]
        ] {
            if let s = nonEmptyString(candidate) { return s }
        }
        return nil
    }

    private static func resolveSeatID(_ raw: [String: Any], fallbackAgentID: String?) -> String? {
        for candidate in [
            raw["seat_id"],
            raw["seat"],
            raw["execution_profile_ref"],
            raw["executor"],
            raw["runner_ref"]
        ] {
            if let s = nonEmptyString(candidate) { return s }
        }
        return fallbackAgentID
    }

    private static func resolveAgentName(_ raw: [String: Any], seatID: String?, agentID: String?) -> String? {
        for candidate in [raw["agent_name"], raw["seat_name"], raw["name"]] {
            if let s = nonEmptyString(candidate) { return s }
        }
        return seatID ?? agentID
    }

    private static func resolveModel(_ raw: [String: Any]) -> String? {
        if let binding = raw["execution_binding"] as? [String: Any],
           let model = nonEmptyString(binding["model"]) {
            return model
        }
        if let worker = raw["worker"] as? [String: Any],
           let model = nonEmptyString(worker["model"]) {
            return model
        }
        return nonEmptyString(raw["model"])
    }

    private static func resolveSummary(_ raw: [String: Any]) -> String? {
        let capsule = raw["result_capsule"] as? [String: Any]
        for candidate in [
            capsule?["summary"],
            raw["summary"],
            raw["activity"],
            raw["login_prompt"],
            raw["prompt"],
            raw["preview"],
            raw["goal"]
        ] {
            if let s = nonEmptyString(candidate) { return s }
        }
        return nil
    }

    private static func resolveDetail(_ raw: [String: Any]) -> String? {
        let takeover = raw["takeover"] as? [String: Any]
        let failure = raw["failure"] as? [String: Any]
        let cancellation = raw["cancellation"] as? [String: Any]
        for candidate in [
            raw["detail"],
            takeover?["reason"],
            takeover?["prompt"],
            failure?["error"],
            cancellation?["reason"],
            raw["goal"]
        ] {
            if let s = nonEmptyString(candidate) { return s }
        }
        return nil
    }

    private static func resolveProgress(_ raw: [String: Any]) -> String? {
        if let explicit = nonEmptyString(raw["progress"]) { return explicit }
        var parts: [String] = []
        if let idx = intValue(raw["task_index"]), let count = intValue(raw["task_count"]), count > 1 {
            parts.append("#\(idx + 1)/\(count)")
        }
        if let toolCount = intValue(raw["tool_count"]), toolCount > 0 {
            parts.append("\(toolCount) tools")
        }
        if !parts.isEmpty {
            return parts.joined(separator: " · ")
        }
        if let completed = intValue(raw["completed_count"]),
           let total = intValue(raw["total_count"]),
           total > 0 {
            return "\(completed)/\(total)"
        }
        return nil
    }

    private static func extractRunSummary(_ raw: [String: Any]) -> String? {
        for candidate in [raw["summary"], raw["strategy"], raw["goal"], raw["description"]] {
            if let s = nonEmptyString(candidate) { return s }
        }
        return nil
    }

    private static func parseStatus(_ raw: [String: Any], fallback: MultiAgentTaskStatus) -> MultiAgentTaskStatus {
        let rawStatus = nonEmptyString(raw["status"]) ?? nonEmptyString(raw["state"]) ?? nonEmptyString(raw["disposition"])
        let phase = nonEmptyString(raw["phase"]) ?? nonEmptyString(raw["attempt_phase"]) ?? nonEmptyString(raw["worker_state"])
        let waitingReason = nonEmptyString(raw["waiting_reason"])
        let repairKind = (raw["repair_needed"] as? [String: Any]).flatMap { nonEmptyString($0["kind"]) }
        let stopRequested = boolValue(raw["stop_requested"]) ?? false
        let admissionHeld = boolValue(raw["admission_held"]) ?? false
        let quiet = boolValue(raw["quiet"])

        if rawStatus == nil && phase == nil && waitingReason == nil && repairKind == nil && !stopRequested && !admissionHeld {
            return fallback
        }
        return MultiAgentTaskStatus.from(
            rawStatus,
            phase: phase,
            waitingReason: waitingReason,
            repairKind: repairKind,
            stopRequested: stopRequested,
            admissionHeld: admissionHeld,
            quiet: quiet
        )
    }

    private static func subagentDefaultStatus(eventName: String) -> MultiAgentTaskStatus {
        switch eventName {
        case "subagent.spawn_requested", "subagent.start":
            return .thinking
        case "subagent.started", "subagent.progress", "subagent_progress", "subagent.tool", "subagent.text":
            return .running
        case "subagent.complete", "subagent.completed":
            return .done
        case "subagent.failed":
            return .blocked
        case "subagent.cancelled":
            return .cancelled
        default:
            return .running
        }
    }

    private static func mergeTaskLists(existing: [MultiAgentTaskItem], incoming: [MultiAgentTaskItem]) -> [MultiAgentTaskItem] {
        var merged = existing
        for item in incoming {
            merged = upsertTask(item, into: merged)
        }
        return merged
    }

    private static func upsertTask(_ incoming: MultiAgentTaskItem, into list: [MultiAgentTaskItem]) -> [MultiAgentTaskItem] {
        var result = list
        if let index = result.firstIndex(where: { $0.task_id == incoming.task_id }) {
            let existing = result[index]
            // Terminal status dominance: never regress a terminal task back to non-terminal.
            let nextStatus = (existing.status.isTerminal && !incoming.status.isTerminal) ? existing.status : incoming.status
            result[index] = MultiAgentTaskItem(
                task_id: existing.task_id,
                attempt_id: incoming.attempt_id ?? existing.attempt_id,
                run_id: incoming.run_id.isEmpty ? existing.run_id : incoming.run_id,
                parent_task_id: incoming.parent_task_id ?? existing.parent_task_id,
                agent_id: incoming.agent_id ?? existing.agent_id,
                seat_id: incoming.seat_id ?? existing.seat_id,
                agent_name: incoming.agent_name ?? existing.agent_name,
                model: incoming.model ?? existing.model,
                status: nextStatus,
                summary: incoming.summary ?? existing.summary,
                detail: incoming.detail ?? existing.detail,
                progress: incoming.progress ?? existing.progress,
                updated_at: incoming.updated_at ?? existing.updated_at
            )
        } else {
            result.append(incoming)
        }
        return result
    }

    private static func parseTimestamp(_ raw: [String: Any], envelope: [String: Any]?) -> Double? {
        let candidates: [Any?] = [
            raw["finished_at"],
            raw["observed_at"],
            raw["occurred_at"],
            raw["updated_at"],
            envelope?["timestamp"],
            raw["timestamp"],
            envelope?["ts"],
            raw["ts"]
        ]
        for candidate in candidates {
            if let num = candidate as? Double { return num }
            if let num = candidate as? Int { return Double(num) }
            if let str = candidate as? String {
                let trimmed = str.trimmingCharacters(in: .whitespacesAndNewlines)
                if let asDouble = Double(trimmed) { return asDouble }
                if let date = isoParserFractional.date(from: trimmed) ?? isoParserStandard.date(from: trimmed) {
                    return date.timeIntervalSince1970
                }
            }
        }
        return nil
    }

    private static let isoParserFractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    private static let isoParserStandard: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    private static func nonEmptyString(_ value: Any?) -> String? {
        guard let str = value as? String else { return nil }
        let trimmed = str.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    private static func intValue(_ value: Any?) -> Int? {
        if let int = value as? Int { return int }
        if let double = value as? Double { return Int(double) }
        if let str = value as? String { return Int(str.trimmingCharacters(in: .whitespacesAndNewlines)) }
        return nil
    }

    private static func boolValue(_ value: Any?) -> Bool? {
        if let bool = value as? Bool { return bool }
        if let int = value as? Int { return int != 0 }
        if let str = value as? String {
            switch str.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
            case "true", "1", "yes": return true
            case "false", "0", "no": return false
            default: return nil
            }
        }
        return nil
    }
}

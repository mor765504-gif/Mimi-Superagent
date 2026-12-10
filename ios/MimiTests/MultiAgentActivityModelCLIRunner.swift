#if LOCAL_CLI_TEST
import Foundation

private struct TestFailure: Error, CustomStringConvertible {
    let description: String
}

private var passedCount = 0

private func check(_ condition: @autoclosure () -> Bool, _ message: String, file: String = #file, line: Int = #line) throws {
    if !condition() {
        throw TestFailure(description: "FAIL [\(URL(fileURLWithPath: file).lastPathComponent):\(line)]: \(message)")
    }
}

private func checkEqual<T: Equatable>(_ actual: T, _ expected: T, _ message: String = "", file: String = #file, line: Int = #line) throws {
    if actual != expected {
        let prefix = message.isEmpty ? "" : "\(message) — "
        throw TestFailure(description: "FAIL [\(URL(fileURLWithPath: file).lastPathComponent):\(line)]: \(prefix)expected \(expected), got \(actual)")
    }
}

private func runTest(_ name: String, _ block: () throws -> Void) throws {
    try block()
    passedCount += 1
    print("PASS: \(name)")
}

@main
struct MultiAgentActivityModelCLIRunner {
    static func main() {
        do {
            try runTest("statusMappingAndFailClosedRules") {
                try checkEqual(MultiAgentTaskStatus.from("idle"), .idle)
                try checkEqual(MultiAgentTaskStatus.from("PLANNED"), .idle)
                try checkEqual(MultiAgentTaskStatus.from("NATIVE_OPEN"), .idle)
                try checkEqual(MultiAgentTaskStatus.from("RESERVED"), .thinking)
                try checkEqual(MultiAgentTaskStatus.from("BOUND"), .thinking)
                try checkEqual(MultiAgentTaskStatus.from("STARTING"), .thinking)
                try checkEqual(MultiAgentTaskStatus.from("RUNNING"), .running)
                try checkEqual(MultiAgentTaskStatus.from("NATIVE_AWAITING_QUIET"), .running)
                try checkEqual(MultiAgentTaskStatus.from("SATISFIED"), .done)
                try checkEqual(MultiAgentTaskStatus.from("NATIVE_SATISFIED"), .done)
                try checkEqual(MultiAgentTaskStatus.from("ACCEPTED"), .done)
                try checkEqual(MultiAgentTaskStatus.from("FAILED_ACCEPTANCE"), .blocked)
                try checkEqual(MultiAgentTaskStatus.from("UNKNOWN"), .blocked)
                try checkEqual(MultiAgentTaskStatus.from("RECONCILING"), .blocked)
                try checkEqual(MultiAgentTaskStatus.from("WAIT_AUTH"), .wait_auth)
                try checkEqual(MultiAgentTaskStatus.from(nil, waitingReason: "waiting_takeover"), .wait_auth)
                try checkEqual(MultiAgentTaskStatus.from(nil, waitingReason: "WAIT_HOLD"), .sleeping)
                try checkEqual(MultiAgentTaskStatus.from("DEFERRED_QUIET_HOURS"), .sleeping)
                try checkEqual(MultiAgentTaskStatus.from("CANCEL_REQUESTED"), .cancelled)
                try checkEqual(MultiAgentTaskStatus.from("STOPPING"), .cancelled)
                try checkEqual(MultiAgentTaskStatus.from("running", stopRequested: true), .cancelled)
                try checkEqual(MultiAgentTaskStatus.from("idle", admissionHeld: true), .sleeping)

                // Fail-closed: TERMINAL with quiet == false must never be done or idle.
                try checkEqual(MultiAgentTaskStatus.from("EXITED", phase: "TERMINAL", quiet: false), .running)
                try checkEqual(MultiAgentTaskStatus.from(nil, phase: "TERMINAL", quiet: false), .running)
                try checkEqual(MultiAgentTaskStatus.from(nil, phase: "TERMINAL", quiet: true), .done)
                try checkEqual(MultiAgentTaskStatus.from("totally_unknown_token"), .blocked)
            }

            try runTest("wanziExpressionMapping") {
                try checkEqual(WanziExpressionState.allCases.count, 7)
                for expr in WanziExpressionState.allCases {
                    try checkEqual(expr.assetName, "Mimi-wanzi-\(expr.rawValue)")
                    try check(!expr.chineseLabel.isEmpty, "Chinese label must not be empty for \(expr)")
                }
                try checkEqual(MultiAgentTaskStatus.cancelled.wanziExpression, .sleeping)
                try checkEqual(MultiAgentTaskStatus.cancelled.chineseLabel, "已取消")
                try checkEqual(MultiAgentTaskStatus.blocked.tone, .bad)
                try checkEqual(MultiAgentTaskStatus.wait_auth.tone, .warning)
                try checkEqual(MultiAgentTaskStatus.done.tone, .ok)
            }

            try runTest("taskItemCodableAndNullModelHandling") {
                let item = MultiAgentTaskItem(
                    task_id: "task-1",
                    attempt_id: "att-1",
                    run_id: "run-1",
                    parent_task_id: nil,
                    agent_id: "research",
                    seat_id: "research",
                    agent_name: "调研员",
                    model: nil,
                    status: .running,
                    summary: "检索论文",
                    detail: "正在检索 ArXiv",
                    progress: "#1/2",
                    updated_at: 1764592100.5
                )
                try checkEqual(item.id, "task-1")
                try checkEqual(item.displayModel, "模型未知")

                let data = try JSONEncoder().encode(item)
                let decoded = try JSONDecoder().decode(MultiAgentTaskItem.self, from: data)
                try checkEqual(decoded, item)
            }

            try runTest("reducerPlanUpdatesSeqDedupeAndTerminalDominance") {
                var state: [String: MultiAgentTurnCard] = [:]
                var seqs: [String: Int] = [:]

                let planEnvelope: [String: Any] = [
                    "contract": "mimi-ui/1",
                    "type": "collab.plan",
                    "run_id": "run-42",
                    "seq": 1,
                    "payload": [
                        "run_id": "run-42",
                        "summary": "并行调研并撰写总结",
                        "total_count": 2,
                        "completed_count": 0,
                        "tasks": [
                            ["task_id": "t1", "run_id": "run-42", "agent_name": "检索席", "status": "idle", "summary": "检索资料"],
                            ["task_id": "t2", "run_id": "run-42", "agent_name": "分析席", "status": "thinking", "summary": "分析数据", "model": "gpt-5"]
                        ]
                    ]
                ]
                try check(MultiAgentActivityReducer.apply(eventName: "message", payload: planEnvelope, runID: "run-42", seq: 1, state: &state, sequences: &seqs), "collab.plan should apply")
                let card1 = state["run-42"]!
                try checkEqual(card1.title, MultiAgentTurnCard.defaultTitle)
                try checkEqual(card1.summary, "并行调研并撰写总结")
                try checkEqual(card1.tasks.count, 2)
                try checkEqual(card1.tasks[0].model, nil)
                try checkEqual(card1.tasks[0].displayModel, "模型未知")
                try checkEqual(card1.tasks[1].model, "gpt-5")
                try checkEqual(card1.total_count, 2)
                try checkEqual(card1.completed_count, 0)

                // Worker status update (seq 2)
                let workerUpdate: [String: Any] = [
                    "contract": "mimi-ui/1",
                    "type": "collab.worker.status",
                    "run_id": "run-42",
                    "seq": 2,
                    "payload": [
                        "task_id": "t1",
                        "attempt_id": "att-1",
                        "run_id": "run-42",
                        "status": "done",
                        "progress": "1/1",
                        "detail": "检索完成"
                    ]
                ]
                try check(MultiAgentActivityReducer.apply(eventName: "collab.worker.status", payload: workerUpdate, runID: "run-42", seq: 2, state: &state, sequences: &seqs), "worker update should apply")
                try checkEqual(state["run-42"]?.tasks.count, 2)
                try checkEqual(state["run-42"]?.tasks[0].status, .done)
                try checkEqual(state["run-42"]?.tasks[0].attempt_id, "att-1")
                try checkEqual(state["run-42"]?.completed_count, 1)

                // Duplicate seq 2 must be ignored
                let dupUpdate: [String: Any] = [
                    "task_id": "t1",
                    "run_id": "run-42",
                    "status": "blocked"
                ]
                try check(!MultiAgentActivityReducer.apply(eventName: "collab.worker.status", payload: dupUpdate, runID: "run-42", seq: 2, state: &state, sequences: &seqs), "duplicate seq must be rejected")
                try checkEqual(state["run-42"]?.tasks[0].status, .done)

                // Higher seq 3 trying to regress terminal t1 back to running must NOT regress!
                let regressUpdate: [String: Any] = [
                    "task_id": "t1",
                    "run_id": "run-42",
                    "status": "running",
                    "detail": "late delta"
                ]
                try check(MultiAgentActivityReducer.apply(eventName: "collab.worker.status", payload: regressUpdate, runID: "run-42", seq: 3, state: &state, sequences: &seqs), "seq 3 applies")
                try checkEqual(state["run-42"]?.tasks[0].status, .done, "terminal status must dominate")

                // collab.completed settles remaining t2
                let completedEvent: [String: Any] = [
                    "run_id": "run-42",
                    "status": "done",
                    "total_count": 2,
                    "completed_count": 2
                ]
                try check(MultiAgentActivityReducer.apply(eventName: "collab.completed", payload: completedEvent, runID: "run-42", seq: 4, state: &state, sequences: &seqs), "collab.completed applies")
                try checkEqual(state["run-42"]?.isCompleted, true)
                try checkEqual(state["run-42"]?.tasks[1].status, .done)
                try checkEqual(state["run-42"]?.completed_count, 2)
            }

            try runTest("subagentCompatibilityAndThinkingSuppression") {
                var state: [String: MultiAgentTurnCard] = [:]
                var seqs: [String: Int] = [:]

                try check(!MultiAgentActivityReducer.apply(
                    eventName: "subagent.thinking",
                    payload: ["subagent_id": "s1", "text": "hidden cot"],
                    runID: "run-sub",
                    seq: 1,
                    state: &state,
                    sequences: &seqs
                ), "subagent.thinking must be suppressed")
                try check(state.isEmpty, "suppressed CoT must not mutate state")

                try check(MultiAgentActivityReducer.apply(
                    eventName: "subagent.started",
                    payload: ["subagent_id": "s1", "agent_name": "代码助手", "goal": "检查单测"],
                    runID: "run-sub",
                    seq: 2,
                    state: &state,
                    sequences: &seqs
                ), "subagent.started should apply")
                try checkEqual(state["run-sub"]?.tasks.first?.id, "subagent:s1")
                try checkEqual(state["run-sub"]?.tasks.first?.status, .running)

                try check(MultiAgentActivityReducer.apply(
                    eventName: "subagent.complete",
                    payload: ["subagent_id": "s1", "summary": "全部通过"],
                    runID: "run-sub",
                    seq: 3,
                    state: &state,
                    sequences: &seqs
                ), "subagent.complete should apply")
                try checkEqual(state["run-sub"]?.tasks.first?.status, .done)
                try checkEqual(state["run-sub"]?.completed_count, 1)
            }

            try runTest("historyHydrationFailClosedVsLiveConfirmed") {
                let rawRuns: [[String: Any]] = [
                    // Unconfirmed running task on cold reload -> must fail closed to .blocked
                    [
                        "run_id": "run-cold",
                        "status": "running",
                        "total_count": 2,
                        "tasks": [
                            ["task_id": "t-done", "run_id": "run-cold", "status": "done"],
                            ["task_id": "t-stale", "run_id": "run-cold", "status": "running", "agent_name": "旧任务"]
                        ]
                    ],
                    // Confirmed live background worker -> preserves .running truthfully
                    [
                        "run_id": "run-live",
                        "status": "running",
                        "disconnect_policy": "client_disconnect_preserves_workers",
                        "quiet": false,
                        "total_count": 1,
                        "tasks": [
                            ["task_id": "t-active", "attempt_id": "att-live", "run_id": "run-live", "phase": "RUNNING", "quiet": false, "status": "running"]
                        ]
                    ],
                    // Completed run -> restores cleanly
                    [
                        "run_id": "run-done",
                        "status": "done",
                        "completed_count": 1,
                        "total_count": 1,
                        "tasks": [
                            ["task_id": "t-fin", "run_id": "run-done", "status": "done", "model": "claude-sonnet"]
                        ]
                    ]
                ]

                let hydrated = MultiAgentActivityReducer.hydrateFromHistory(rawRuns)
                try checkEqual(hydrated["run-cold"]?.tasks[0].status, .done)
                try checkEqual(hydrated["run-cold"]?.tasks[1].status, .blocked, "unconfirmed cold running must fail closed")
                try checkEqual(hydrated["run-cold"]?.isCompleted, false)

                try checkEqual(hydrated["run-live"]?.tasks[0].status, .running, "confirmed live worker keeps running")
                try checkEqual(hydrated["run-live"]?.isCompleted, false)

                try checkEqual(hydrated["run-done"]?.tasks[0].status, .done)
                try checkEqual(hydrated["run-done"]?.isCompleted, true)
                try checkEqual(hydrated["run-done"]?.completed_count, 1)
            }

            print("ALL \(passedCount) MULTI-AGENT CLI TESTS PASSED")
        } catch {
            fputs("\(error)\n", stderr)
            exit(1)
        }
    }
}
#endif

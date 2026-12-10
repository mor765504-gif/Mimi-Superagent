#if LOCAL_CLI_TEST
import Foundation

private struct BridgeTestFailure: Error, CustomStringConvertible {
    let description: String
}

private func assertEqual<T: Equatable>(_ actual: T, _ expected: T, _ label: String) throws {
    if actual != expected {
        throw BridgeTestFailure(description: "FAIL [\(label)]: expected \(expected), got \(actual)")
    }
}

private func assertTrue(_ cond: Bool, _ label: String) throws {
    if !cond {
        throw BridgeTestFailure(description: "FAIL [\(label)]: expected true")
    }
}

@main
struct GenUICoreBridgeCLIRunner {
    static func main() {
        do {
            let bridge = try GenUICoreBridge()

            // 1. JSContext guEval v2 matches Web renderer.js on aggregations & helpers
            let state = #"{"costs":[120,340,215,85],"items":[{"name":"Alpha","v":10},{"name":"Beta","v":-2},{"name":"Gamma","v":5}],"passed":47,"total":50}"#
            try assertEqual(try bridge.evaluateExpression("sum(costs)", stateJSON: state), "760", "sum")
            try assertEqual(try bridge.evaluateExpression("avg(costs)", stateJSON: state), "190", "avg")
            try assertEqual(try bridge.evaluateExpression("count(items, 'v > 0')", stateJSON: state), "2", "count")
            try assertEqual(try bridge.evaluateExpression("join(pluck(filter(items, 'v > 0'), 'name'), ', ')", stateJSON: state), "Alpha, Gamma", "pluck_join")
            try assertEqual(try bridge.evaluateExpression("pct(passed, total)", stateJSON: state), "94%", "pct")
            try assertEqual(try bridge.evaluateExpression("clamp(142, 0, 100)", stateJSON: state), "100", "clamp")

            // 2. Prototype pollution blocked in JSContext sandbox
            var blockedProto = false
            do {
                _ = try bridge.evaluateExpression("__proto__.polluted", stateJSON: state)
            } catch {
                blockedProto = true
            }
            try assertTrue(blockedProto, "prototype_pollution_blocked")

            // 3. D3 niceLinearScale in JSContext matches Web scale math
            let scale = try bridge.computeNiceScale(min: 0, max: 73, tickCount: 5)
            try assertEqual(scale.domainMin, 0.0, "scale_min")
            try assertTrue(scale.domainMax >= 73.0 && scale.domainMax.truncatingRemainder(dividingBy: 10.0) == 0.0, "scale_nice_max")
            try assertTrue(scale.ticks.count >= 4, "scale_ticks")

            // 4. Verified native identity gate for sendPrompt
            var blockedPending = false
            do {
                try GenUICoreBridge.dispatchVerifiedSendPrompt(prompt: "confirm", nativeIdentity: .pending, messageId: "42") { _ in }
            } catch {
                blockedPending = true
            }
            try assertTrue(blockedPending, "pending_identity_blocks_sendPrompt")

            var sentPrompt = ""
            try GenUICoreBridge.dispatchVerifiedSendPrompt(prompt: "确认预订", nativeIdentity: .verified, messageId: "42") { p in
                sentPrompt = p
            }
            try assertEqual(sentPrompt, "确认预订", "verified_identity_allows_sendPrompt")

            // 5. Minimalist mobile shell caps tabs at 3, pinned shortcuts at 3, and hides bottom bar inside .chat
            try assertEqual(MimiMobileTabV2.allCases.count, 3, "minimal_3_tabs")
            try assertTrue(!MimiMinimalShellState.showsBottomBar(for: .chat), "chat_hides_bottom_bar")
            try assertTrue(MimiMinimalShellState.showsBottomBar(for: .workshop), "workshop_shows_bottom_bar")
            try assertTrue(MimiMinimalShellState.showsBottomBar(for: .library), "library_shows_bottom_bar")
            var shell = MimiMinimalShellState()
            try assertTrue(shell.pin(MimiPinnedShortcut(id: "map", title: "行程", sfSymbol: "map", promptPrefix: "")), "pin_3rd")
            try assertTrue(!shell.pin(MimiPinnedShortcut(id: "extra", title: "冗余", sfSymbol: "star", promptPrefix: "")), "cap_at_3_pinned")
            try assertEqual(shell.pinnedShortcuts.count, 3, "pinned_count")

            print("PASS: iOS GenUICoreBridge (JSContext) & MimiMobileShellV2 CLI suite (all 5 checks passed)")
        } catch {
            fputs("ERROR: \(error)\n", stderr)
            exit(1)
        }
    }
}
#endif

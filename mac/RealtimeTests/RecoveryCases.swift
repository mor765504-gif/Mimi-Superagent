import Foundation
import QuartzCore

@available(macOS 14, *)
final class RecoveryFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var value: Bool
    init(_ initial: Bool = false) { value = initial }
    func set(_ next: Bool) { lock.withLock { value = next } }
    func get() -> Bool { lock.withLock { value } }
}

@available(macOS 14, *)
extension RuntimeTests {
    static func recoveryRule(_ area: [Double], range: [Double] = [0.4, 1.0]) throws -> RTVisualRule {
        try RTVisualRule.parse(["metric":"chroma","range":range,"area":area,
                                "region":[0,0,0.9,0.9],"trigger":"once","missing":"review"])
    }

    static func recoveryRegion(_ region: [Double], range: [Double] = [0.4, 1.0]) throws -> RTVisualRule {
        try RTVisualRule.parse(["metric":"chroma","range":range,"area":[0.0,0.2],
                                "region":region,"trigger":"once","missing":"review"])
    }

    static func recoveryNode(_ text: String, rule: RTVisualRule? = nil, box: [Int]? = nil,
                             after: [Int] = [], missing: String = "review") -> RTCommand {
        var c = RTCommand(op:"target_plan", text:text, callID:"review", dispatch:"click")
        c.targetDescription = text
        c.after = after
        c.rule = rule
        c.box = box
        return c
    }

    static func templateAndAXReviewRecovery() async throws {
        let s = RTSurface(), m = RTModel()
        m.high = true
        var events = [[String:Any]]()
        let area = CGRect(x:0,y:0,width:90,height:90)
        let r = RTRuntime(surface:s, model:m, goal:"template review", bindVisual:{ _, _ in
            RTVisualAdapter(id:"tpl", description:"tpl", window:nil, search:area) { frame in
                if frame.scene == 1 {
                    return .ambiguous(RTMatchSummary(count:2, lowerBound:false, signature:Data([1])))
                }
                return .found(RTVisualTarget(id:"tpl", bounds:CGRect(x:10,y:10,width:8,height:8),
                    signature:Data([1]), actionKey:Data([1]),
                    evidence:.templateCenter(search:area), detectedSeq:frame.seq))
            }
        }, emit:{ events.append($0) }, confirm:{ _,_ in true })
        try await r.start()
        s.frame(RTFrame(seq:1, scene:1))
        await until { m.calls == [1] }
        let node = recoveryNode("tpl", box:[10,10,17,17])
        m.emit([node], request:1)
        m.finish(request:1)
        await until { m.calls.count == 2 }
        var revised = node
        revised.box = [12,12,19,19]
        m.emit([revised], request:2)
        m.finish(request:2)
        await until { events.contains { $0["kind"] as? String == "review_applied" } }
        precondition(r.context.plan?.steps[0].box == [12,12,19,19])
        s.frame(RTFrame(seq:2, scene:2))
        await until { s.boundDowns.count == 1 }
        precondition(s.boundDowns.count == 1 && s.posts == [2])
        r.stop("manual")
        print("Template review rebuilds the revised box PASS")
    }

    static func unavailableBindingReviewRecovery() async throws {
        let s = RTSurface(), m = RTModel()
        m.high = true
        var events = [[String:Any]]()
        let allow = RecoveryFlag()
        let area = CGRect(x:0,y:0,width:90,height:90)
        let r = RTRuntime(surface:s, model:m, goal:"unavailable binding", bindRule:{ _, _, _ in
            guard allow.get() else { return nil }
            return RTVisualAdapter(id:"x", description:"x", window:nil, search:area) { frame in
                let rect = CGRect(x:10,y:10,width:8,height:8)
                return .found(RTVisualTarget(id:"x", bounds:rect, signature:Data([1]),
                    actionKey:Data([1]), evidence:.templateCenter(search:area), detectedSeq:frame.seq))
            }
        }, emit:{ events.append($0) }, confirm:{ _,_ in true })
        try await r.start()
        s.frame(RTFrame(seq:1, scene:1))
        await until { m.calls == [1] }
        let node = recoveryNode("x", rule: try recoveryRule([0.5,1.0]))
        m.emit([node], request:1)
        m.finish(request:1)
        await until { m.calls.count == 2 }
        allow.set(true)
        var revised = node
        revised.rule = try recoveryRule([0.0,1.0])
        m.emit([revised], request:2)
        m.finish(request:2)
        await until { events.contains { $0["kind"] as? String == "review_applied" } }
        precondition(r.context.plan?.nodes[0].phase == .target && r.context.candidates[0] != nil)
        s.frame(RTFrame(seq:2, scene:2))
        await until { s.boundDowns.count == 1 }
        precondition(s.posts == [2])
        r.stop("manual")
        print("Unavailable binding review rebuilds a candidate PASS")
    }

    static func multiBlockedReviewRecovery() async throws {
        let s = RTSurface(), m = RTModel()
        m.high = true
        s.desktop = true
        var events = [[String:Any]]()
        let area = CGRect(x:0,y:0,width:90,height:90)
        let r = RTRuntime(surface:s, model:m, goal:"two roots", bindRule:{ rule, _, _ in
            let key = rule.region[0] < 0.2 ? "A" : "B"
            let window: UInt32 = key == "A" ? 11 : 12
            return RTVisualAdapter(id:key, description:key, window:window, search:area) { frame in
                if frame.scene == 1 {
                    return .ambiguous(RTMatchSummary(count:2, lowerBound:false, signature:Data([1])))
                }
                return .found(RTVisualTarget(id:key, bounds:CGRect(x:10,y:10,width:8,height:8),
                    signature:Data([1]), actionKey:Data([1]),
                    evidence:.templateCenter(search:area), detectedSeq:frame.seq))
            }
        }, emit:{ events.append($0) }, confirm:{ _,_ in true })
        try await r.start()
        s.frame(RTFrame(seq:1, scene:1))
        await until { m.calls == [1] }
        var a = recoveryNode("A", rule: try recoveryRegion([0.0,0.0,0.4,0.9], range:[0.4,1.0]), after:[])
        var b = recoveryNode("B", rule: try recoveryRegion([0.5,0.0,0.9,0.9], range:[0.4,1.0]), after:[])
        m.emit([a,b], request:1)
        m.finish(request:1)
        await until { m.calls.count == 2 }
        a.rule = try recoveryRegion([0.0,0.0,0.4,0.9], range:[0.3,1.0])
        m.emit([a], request:2)
        m.finish(request:2)
        await until { m.calls.count == 3 }
        b.rule = try recoveryRegion([0.5,0.0,0.9,0.9], range:[0.3,1.0])
        m.emit([b], request:3)
        m.finish(request:3)
        await until { events.filter { $0["kind"] as? String == "review_applied" }.count == 2 }
        let blocked = r.context.plan?.nodes.filter { $0.phase == .blocked }.count ?? -1
        precondition(blocked == 0)
        r.stop("manual")
        print("Two blocked roots each apply a scoped revision PASS")
    }

    static func terminalOnceOwnerReview() async throws {
        let s = RTSurface(), m = RTModel()
        m.high = true
        var events = [[String:Any]]()
        let area = CGRect(x:0,y:0,width:90,height:90)
        let r = RTRuntime(surface:s, model:m, goal:"once terminal", bindRule:{ _, _, _ in
            RTVisualAdapter(id:"swatch", description:"swatch", window:nil, search:area) { frame in
                let rect = CGRect(x:10,y:10,width:8,height:8)
                let mask = RTSpatialSolver.Mask(width:8,height:8,origin:rect.origin,scale:1,
                                                pixels:Data(repeating:1,count:64))
                return .found(RTVisualTarget(id:"swatch", bounds:rect, signature:Data([1,1]),
                    actionKey:Data([1]), evidence:.segmented(mask,nil,search:area), detectedSeq:frame.seq))
            }
        }, emit:{ events.append($0) }, confirm:{ _,_ in true })
        try await r.start()
        s.frame(RTFrame(seq:1, scene:1))
        await until { m.calls == [1] }
        let node = recoveryNode("swatch", rule: try recoveryRule([0.0,0.2]), missing:"wait")
        m.emit([node], request:1)
        m.finish(request:1)
        await until { s.posts == [1] }
        let down = CACurrentMediaTime()
        await until { CACurrentMediaTime() > down }
        s.callbacks[0](true, down)
        await until { r.context.actions.outstanding.isEmpty }
        s.frame(RTFrame(seq:2, scene:1))
        await until { m.calls.count == 2 }
        precondition(events.contains {
            $0["kind"] as? String == "request_started" && $0["role"] as? String == "owner" &&
            $0["cause"] as? String == "plan_review"
        })
        m.emit([RTCommand(op:"done")], request:2)
        m.finish(request:2)
        await until { r.context.completed }
        precondition(s.posts == [1])
        r.stop("manual")
        print("Terminal once delivered action goes to owner review and completes PASS")
    }

    static func reviewWhileIndependentBranchActs() async throws {
        let s = RTSurface(), m = RTModel()
        m.high = true
        s.desktop = true
        s.holdDown = true
        var events = [[String:Any]]()
        let area = CGRect(x:0,y:0,width:90,height:90)
        let r = RTRuntime(surface:s, model:m, goal:"review parallel", bindRule:{ rule, _, _ in
            let key = rule.region[0] < 0.2 ? "A" : "B"
            let window: UInt32 = key == "A" ? 11 : 12
            return RTVisualAdapter(id:key, description:key, window:window, search:area) { frame in
                let rect = CGRect(x:10,y:10,width:8,height:8)
                if key == "A" && frame.scene == 1 {
                    return .ambiguous(RTMatchSummary(count:2, lowerBound:false, signature:Data([1])))
                }
                let mask = RTSpatialSolver.Mask(width:8,height:8,origin:rect.origin,scale:1,
                                                pixels:Data(repeating:1,count:64))
                return .found(RTVisualTarget(id:key, bounds:rect, signature:Data([1,1]),
                    actionKey:Data([1]), evidence:.segmented(mask,nil,search:area), detectedSeq:frame.seq))
            }
        }, emit:{ events.append($0) }, confirm:{ _,_ in true })
        try await r.start()
        s.frame(RTFrame(seq:1, scene:1))
        await until { m.calls == [1] }
        var a = recoveryNode("A", rule: try recoveryRegion([0.0,0.0,0.4,0.9]), after:[])
        var b = recoveryNode("B", rule: try recoveryRegion([0.5,0.0,0.9,0.9]), after:[])
        a.releaseOnDelivery = true
        b.releaseOnDelivery = true
        m.emit([a,b], request:1)
        m.finish(request:1)
        await until { m.calls.count == 2 && r.context.actions.owner == nil }
        await until { s.pendingDown != nil || !s.posts.isEmpty }
        if let pending = s.pendingDown { pending() }
        await until { !s.posts.isEmpty }
        a.rule = try recoveryRegion([0.0,0.0,0.4,0.9], range:[0.3,1.0])
        m.emit([a], request:2)
        m.finish(request:2)
        await until { events.contains { $0["kind"] as? String == "review_applied" } }
        precondition(r.context.plan?.nodes[0].blockedNeed == nil)
        r.stop("manual")
        print("Review revision applies while an independent branch posts PASS")
    }

    static func recoveryCases() async throws {
        try await templateAndAXReviewRecovery()
        try await unavailableBindingReviewRecovery()
        try await multiBlockedReviewRecovery()
        try await terminalOnceOwnerReview()
        try await reviewWhileIndependentBranchActs()
    }
}

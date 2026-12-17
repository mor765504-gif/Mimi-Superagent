import Foundation
import QuartzCore

@available(macOS 14.0, *)
extension RuntimeTests {
    static func concurrencyCases() async throws {
        try await independentReview()
        try await terminalAccounting()
        let first = RTCommand(op: "click", x: 15, y: 20, callID: "first")
        let second = RTCommand(op: "click", x: 80, y: 75, callID: "second")
        let move = RTCommand(op: "move", x: 65, y: 50, callID: "move")

        // Changed pixels permit one successor while both predecessor gates are held.
        for lateItem in [false, true] {
            let s = RTSurface()
            let m = RTModel()
            m.high = true
            var ready = [Int]()
            let r = RTRuntime(
                surface: s, model: m, goal: "select target",
                emit: { e in
                    if e["kind"] as? String == "item_ready", let id = e["request_id"] as? Int {
                        ready.append(id)
                    }
                }, confirm: { _, _ in true })
            try await r.start()
            s.frame(RTFrame(seq: 1, scene: 1))
            await until { m.calls == [1] }
            m.emit([first], request: 1)
            await until { s.callbacks.count == 1 }
            let down = CACurrentMediaTime()
            // The post-input frame must be provably newer even on clocks
            // which return identical ticks on consecutive reads.
            await until { CACurrentMediaTime() > down }
            s.frame(RTFrame(seq: 2, scene: 2))
            await until { m.calls.count >= 2 }
            precondition(m.calls == [1, 2] && m.receipts.isEmpty && m.prefixes.isEmpty)
            m.emit([second], request: 2)
            await until { ready.contains(2) }
            m.finish(request: 2)
            precondition(s.posts == [1] && m.calls.count == 2)
            if lateItem {
                let before = ready.filter { $0 == 1 }.count
                m.emit([move], request: 1)
                await until { ready.filter { $0 == 1 }.count > before }
                precondition(s.posts == [1])
            }
            s.callbacks[0](true, down)
            await until { m.receipts.contains(1) }
            precondition(s.native.filter { $0 == "click" }.count == 1)
            precondition(m.prefixes.isEmpty)
            m.finish(request: 1)
            await until { !m.prefixes.isEmpty || s.posts.count > 1 || m.calls.count > 2 }
            if lateItem {
                precondition(s.native.filter { $0 == "click" }.count == 1)
                if s.callbacks.count == 2 {
                    precondition(s.native == ["click", "move"])
                    s.callbacks[1](true, CACurrentMediaTime())
                }
                await until { !m.prefixes.isEmpty || m.calls.count > 2 }
                precondition(s.native.filter { $0 == "click" }.count == 1)
            } else {
                await until { s.callbacks.count == 2 }
                precondition(s.posts == [1, 2] && m.calls == [1, 2])
                s.callbacks[1](true, CACurrentMediaTime())
                await until { m.receipts.count == 2 }
            }
            precondition(!s.cancelled)
            r.stop("manual")
        }

        // A revised goal can infer immediately, but cannot overtake an unknown effect.
        for cancel in [false, true] {
            let s = RTSurface()
            let m = RTModel()
            m.high = true
            var enqueued = 0
            let r = RTRuntime(
                surface: s, model: m, goal: "click original",
                emit: { e in
                    if e["kind"] as? String == "enqueued" { enqueued += 1 }
                }, confirm: { _, _ in true })
            try await r.start()
            s.frame(RTFrame(seq: 1, scene: 1))
            await until { m.calls == [1] }
            m.emit([first], request: 1)
            await until { s.callbacks.count == 1 && enqueued == 1 }
            let down = CACurrentMediaTime()
            r.updateIntent("move to another target", final: true)
            await until { m.calls.count == 2 }
            m.emit([move], request: 2)
            await until { enqueued >= 2 }
            precondition(s.posts == [1] && m.receipts.isEmpty)
            if cancel {
                r.stop("manual")
                s.callbacks[0](true, down)
                s.frame(RTFrame(seq: 2, scene: 2))
                await until { s.cancelled }
                precondition(s.posts == [1] && m.prefixes.isEmpty)
            } else {
                s.callbacks[0](true, down)
                await until { m.receipts.contains(1) && s.callbacks.count == 2 }
                precondition(s.native == ["click", "move"] && m.prefixes.isEmpty)
                s.callbacks[1](true, CACurrentMediaTime())
                m.finish(request: 2)
                await until { m.prefixes == [1] }
                precondition(m.receipts.count == 2 && !s.cancelled)
                r.stop("manual")
            }
        }

        // Separate stream items must enter the queue behind both kinds of held gate.
        do {
            let s = RTSurface()
            let m = RTModel()
            m.high = true
            var enqueued = 0
            let r = RTRuntime(
                surface: s, model: m, goal: "",
                emit: { e in
                    if e["kind"] as? String == "enqueued" { enqueued += 1 }
                }, confirm: { _, _ in true })
            try await r.start()
            s.frame(RTFrame(seq: 1, scene: 1))
            r.updateIntent("点击目标", final: false)
            await until { m.calls == [1] }
            m.emit([first], request: 1)
            await until { enqueued == 1 }
            m.emit([RTCommand(op: "typeText", text: "x", callID: "input")], request: 1)
            await until { enqueued == 2 }
            precondition(s.posts.isEmpty)
            r.updateIntent("点击目标", final: true)
            await until { s.callbacks.count == 1 }
            m.emit([move], request: 1)
            await until { enqueued == 3 }
            precondition(s.posts == [1] && m.prefixes.isEmpty)
            for i in 0..<3 {
                await until { s.callbacks.count == i + 1 }
                s.callbacks[i](true, CACurrentMediaTime())
            }
            m.finish(request: 1)
            await until { m.prefixes == [3] }
            precondition(s.native == ["click", "typeText", "move"])
            r.stop("manual")
        }

        // Distinct window clicks pipeline. Duplicate L1 cannot fill the missing prefix.
        do {
            let s = RTSurface()
            let m = RTModel()
            m.high = true
            s.canPipelineClicks = true
            var posted = [Int]()
            var received = [Int]()
            let r = RTRuntime(
                surface: s, model: m, goal: "select both",
                emit: { e in
                    guard let id = e["action_id"] as? Int else { return }
                    if e["kind"] as? String == "post" { posted.append(id) }
                    if e["kind"] as? String == "receipt" { received.append(id) }
                }, confirm: { _, _ in true })
            try await r.start()
            s.frame(RTFrame(seq: 1, scene: 1))
            await until { m.calls == [1] }
            m.emit([first, second], request: 1)
            await until { s.callbacks.count == 2 && posted.count == 2 }
            precondition(posted[0] != posted[1] && s.posts == [1, 1])
            m.finish(request: 1)
            let down = CACurrentMediaTime()
            s.callbacks[1](true, down)
            await until { m.receipts == [posted[1]] }
            s.callbacks[1](true, down)
            precondition(m.prefixes.isEmpty)
            s.callbacks[0](true, down)
            await until { m.prefixes == [2] && received.count >= 2 }
            precondition(m.receipts == [posted[1], posted[0]] && received == m.receipts)
            precondition(s.posts.count == 2 && !s.cancelled)
            // F12. A duplicate after reconciliation must not resurrect a settled prefix.
            s.callbacks[0](true,down)
            s.frame(RTFrame(seq:2,scene:1))
            await until { m.offered.last == 2 }
            precondition(m.prefixes == [2] && received == [posted[1],posted[0]] && received == m.receipts)
            r.stop("manual")
        }
    }
}

@available(macOS 14, *)
extension RuntimeTests {
    // F11. Independent workspace roots A and B, with C requiring both deliveries.
    static func independentReview() async throws {
        let s = RTSurface(), m = RTModel()
        m.high = true
        s.desktop = true
        s.holdDown = true
        var rows = [[String:Any]]()
        func events(_ kind:String) -> [[String:Any]] { rows.filter { $0["kind"] as? String == kind } }
        func verified(_ step:Int) -> Bool { events("step_verified").contains { $0["step"] as? Int == step } }
        let r = RTRuntime(surface:s,model:m,goal:"apply both",bindVisual:{ _,box in
            let x = box[0], key = String(x)
            let area = CGRect(x:x,y:10,width:20,height:20)
            return RTVisualAdapter(id:key,description:key,window:UInt32(x),search:area) { frame in
                if x == 10 && frame.scene == 1 {
                    return .ambiguous(RTMatchSummary(count:2,lowerBound:false,signature:Data([1,2])))
                }
                return .found(RTVisualTarget(id:key,bounds:area,signature:Data([UInt8(x)]),
                    actionKey:Data([UInt8(x)]),evidence:.templateCenter(search:area),detectedSeq:frame.seq))
            }
        },emit:{ rows.append($0) },confirm:{ _,_ in true })
        try await r.start()
        s.frame(RTFrame(seq:1,scene:1))
        await until { m.calls == [1] }
        let plan = [10,40,70].map { x -> RTCommand in
            var node = RTCommand(op:"target_plan",text:"window",callID:"join",dispatch:"click")
            node.box = [x,10,x+20,30]
            node.after = x == 70 ? [0,1] : []
            node.releaseOnDelivery = true
            return node
        }
        m.emit(plan,request:1)
        m.finish(request:1)
        await until { m.calls.count == 2 && s.pendingDown != nil }
        let ids = events("step_registered").compactMap { $0["intent_id"] as? Int }
        precondition(ids.count == 3 && Set(ids).count == 3)
        let review = events("request_started").first { $0["role"] as? String == "review" }!
        let request = review["request_id"] as! Int
        s.holdDown = false
        s.pendingDown!()
        precondition(s.postedWindows == [40] && s.boundDowns.count == 1)
        func deliver(_ index:Int, seq:Int, scene:Int) async {
            let down = CACurrentMediaTime()
            s.callbacks[index](true,down)
            await until { CACurrentMediaTime() > down && events("receipt").count == index + 1 }
            s.frame(RTFrame(seq:seq,scene:scene,outside:seq))
        }
        await deliver(0,seq:2,scene:1)
        await until { verified(1) }
        precondition(!verified(0) && !verified(2) && s.posts.count == 1)
        m.emit([RTCommand(op:"done")],request:request)
        m.finish(request:request)
        await until { events("decision").contains { $0["request_id"] as? Int == request } }
        precondition(events("task_completed").isEmpty && s.posts.count == 1)
        s.frame(RTFrame(seq:3,scene:2))
        await until { s.callbacks.count == 2 }
        precondition(s.postedWindows == [40,10] && !verified(2))
        await deliver(1,seq:4,scene:2)
        await until { s.callbacks.count == 3 }
        precondition(verified(0) && verified(1) && s.postedWindows == [40,10,70])
        await deliver(2,seq:5,scene:2)
        await until { verified(2) }
        precondition(events("receipt").count == 3 && s.boundDowns.count == 3)
        if let path = ProcessInfo.processInfo.environment["MIMI_AUDIT_FIXTURE"] {
            let audit = RTSessionAudit()
            rows.forEach { audit.record($0) }
            try audit.data().write(to:URL(fileURLWithPath:path+".review"),options:.withoutOverwriting)
        }
        r.stop("manual")
    }

    // F14. The fake stream controls delivery and EOF independently of usage reporting.
    static func terminalAccounting() async throws {
        for mode in ["stop","empty","done","missingReport","missingTail","partial"] {
            let s = RTSurface(), m = RTModel()
            m.high = true
            var rows = [[String:Any]]()
            func event(_ kind:String) -> [String:Any]? { rows.first { $0["kind"] as? String == kind } }
            let r = RTRuntime(surface:s,model:m,goal:"finish",emit:{ rows.append($0) },confirm:{ _,_ in true })
            try await r.start()
            s.frame(RTFrame(seq:1,scene:1))
            await until { m.calls == [1] }
            let input = mode == "missingTail" || mode == "partial"
            if input {
                m.emit([RTCommand(op:"click",x:10,y:10)],request:1)
                await until { s.callbacks.count == 1 }
                s.callbacks[0](mode != "partial",CACurrentMediaTime())
                await until { event("receipt") != nil }
                if mode == "missingTail" { m.reject(request:1) }
                else { m.finish(request:1) }
            } else {
                if mode != "empty" {
                    m.emit([RTCommand(op:mode == "stop" ? "stop" : "done")],request:1)
                }
                m.finish(request:1)
            }
            if mode == "stop" || mode == "empty" {
                await until { event("waiting_for_frame") != nil }
                s.frame(RTFrame(seq:2,scene:1))
                await until { m.offered.last == 2 }
                precondition(!s.cancelled && m.calls == [1])
                r.stop("manual")
            }
            await until { event("stopped") != nil }
            if mode == "done" || mode == "missingReport" {
                precondition(event("task_completed")?["source"] as? String == "model")
            } else { precondition(event("task_completed") == nil) }
            if input {
                let expected = mode == "partial" ? "partial_input" : "model_failed"
                precondition(event("stopped")?["reason"] as? String == expected)
            }
            s.frame(RTFrame(seq:3,scene:3))
            if mode != "missingReport" {
                m.network?(1,["request_id":1,"total_tokens":7])
                await until { event("network") != nil }
                precondition(event("network")?["total_tokens"] as? Double == 7)
            }
            await until { event("drain_finished") != nil }
            precondition(event("drain_finished")?["missing_reports"] as? Int == (mode == "missingReport" ? 1 : 0))
            if mode == "missingReport" { precondition(event("network") == nil) }
            precondition(m.calls == [1] && s.posts.count == (input ? 1 : 0))
        }
    }
}

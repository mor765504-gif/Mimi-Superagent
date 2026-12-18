import Foundation
import QuartzCore

@available(macOS 14, *)
extension RuntimeTests {
    static func persistentCases() async throws {
        try await triggerAndGapCases()
        try await boundAndReviewCases()
        do {
            let surface = RTSurface()
            surface.desktop = true
            let model = RTModel()
            model.high = true
            var events = [[String:Any]]()
            let runtime = RTRuntime(surface:surface,model:model,goal:"parallel controls",bindVisual:{ _,box in
                let key = String(box[0])
                let area = CGRect(x:box[0],y:1,width:5,height:6)
                return RTVisualAdapter(id:key,description:key,window:UInt32(box[0]),search:area) { f in
                    .found(RTVisualTarget(id:key,bounds:area,signature:Data([1]),actionKey:Data([1]),
                                          evidence:.templateCenter(search:area),detectedSeq:f.seq))
                }
            },emit:{ events.append($0) },confirm:{ _,_ in true })
            try await runtime.start()
            surface.frame(RTFrame(seq:1,scene:1))
            await until { model.calls == [1] }
            let nodes = [[1,2],[],[]].enumerated().map { i,parents -> RTCommand in
                var c = RTCommand(op:"target_plan",text:"control",callID:"g",dispatch:"click")
                c.after = parents
                c.releaseOnDelivery = i != 0
                c.box = [10+i,1,15+i,7]
                return c
            }
            model.emit(nodes,request:1)
            await until { surface.posts.count == 1 }
            surface.callbacks[0](true,CACurrentMediaTime())
            await until { surface.posts.count == 2 }
            precondition(Set(surface.postedWindows.compactMap { $0 }) == [11,12])
            let down = CACurrentMediaTime()
            await until { CACurrentMediaTime() > down }
            surface.frame(RTFrame(seq:2,scene:2))
            await until { runtime.context.vision.current?.seq == 2 }
            precondition(surface.posts.count == 2)
            surface.callbacks[1](true,down)
            await until { surface.posts.count == 3 }
            precondition(surface.postedWindows[2] == 10 && model.calls == [1])
            precondition(Set(runtime.context.history[3]!.prerequisites) == [1,2])
            precondition(events.filter { $0["kind"] as? String == "post" }.count == 3)
            surface.callbacks[2](true,CACurrentMediaTime())
            model.finish(request:1)
            await until { runtime.context.actions.outstanding.isEmpty }
            runtime.stop("manual")
            print("Independent roots, cross-window routing and two-parent join PASS")
        }
        do {
            let surface = RTSurface()
            let model = RTModel()
            model.high = true
            var labels = [String]()
            let runtime = RTRuntime(surface:surface, model:model, goal:"Open and apply", bind:{ title in
                labels.append(title)
                return RTVisualAdapter(id:title,description:title) { sample in
                    let x = sample.scene
                    return .found(RTVisualTarget(id:title,bounds:CGRect(x:x,y:0,width:5,height:5),
                        signature:Data([UInt8(x)]),actionKey:Data(title.utf8),
                        evidence:.axBounds,detectedSeq:sample.seq))
                }
            },emit:{ _ in },confirm:{ _,_ in true })
            try await runtime.start()
            surface.frame(RTFrame(seq:1,scene:1))
            await until { model.calls == [1] }
            model.emit([RTCommand(op:"target_plan",text:"Open",callID:"p",dispatch:"doubleClick",releaseOnDelivery:true),
                        RTCommand(op:"target_plan",text:"Apply",callID:"p",dispatch:"click",releaseOnDelivery:true),
                        RTCommand(op:"target_plan",text:"Close",callID:"p",dispatch:"verify")],request:1)
            await until { surface.posts == [1] }
            let down = CACurrentMediaTime()
            await until { CACurrentMediaTime() > down }
            surface.frame(RTFrame(seq:2,scene:2))
            await until { runtime.context.vision.current?.seq == 2 }
            surface.callbacks[0](true,down)
            await until { surface.posts == [1,2] }
            precondition(model.calls == [1] && surface.native == ["doubleClick","click"])
            model.finish(request:1)
            surface.callbacks[1](true,CACurrentMediaTime())
            await until { runtime.context.actions.outstanding.isEmpty }
            surface.frame(RTFrame(seq:3,scene:3))
            await until { model.calls == [1,3] }
            precondition(labels == ["Open","Apply","Close"] && surface.posts.count == 2)
            precondition(model.observations[2]?.contains("delivery=delivered") == true)
            precondition(runtime.context.history[2]?.dependency == 1 && !runtime.context.completed)
            model.emit([RTCommand(op:"done")],request:2)
            model.finish(request:2)
            await until { runtime.context.completed }
            print("Dynamic plan, both feedback orders, no-click verification and completion PASS")
        }
        do {
            let surface = RTSurface()
            let model = RTModel()
            model.high = true
            var missingQueued = false
            let runtime = RTRuntime(surface:surface, model:model, goal:"Find a control", bind:{ title in
                RTVisualAdapter(id:title,description:title) { _ in .absent }
            },emit:{ if $0["kind"] as? String == "review_queued" { missingQueued = true } },confirm:{ _,_ in true })
            try await runtime.start()
            surface.frame(RTFrame(seq:1,scene:1))
            await until { model.calls == [1] }
            model.emit([RTCommand(op:"target_plan",text:"Absent",callID:"p",dispatch:"click")],request:1)
            await until { missingQueued }
            model.finish(request:1)
            await until { model.calls == [1,1] }
            precondition(surface.posts.isEmpty && missingQueued)
            runtime.stop("manual")
            precondition(!runtime.context.completed)
        }
        let adapter = RTVisualAdapter(id: "fixture", description: "recurring visual target") {
            sample in
            precondition(!Thread.isMainThread)
            guard sample.scene > 0 else { return .absent }
            let x = sample.scene % 80 + 1
            return .found(RTVisualTarget(
                id:"fixture", bounds:CGRect(x:x,y:6,width:1,height:1),
                signature:Data([UInt8(x)]), actionKey:Data([UInt8(sample.scene % 200)]),
                evidence:.axBounds, detectedSeq:sample.seq))
        }
        let follow = RTCommand(
            op: "follow_target", text: "fixture", callID: "intent", dispatch: "replacement")
        let s = RTSurface()
        let m = RTModel()
        m.high = true
        var events = [[String: Any]]()
        let r = RTRuntime(
            surface: s, model: m, goal: "continuous", adapter: adapter,
            emit: { events.append($0) }, confirm: { _, _ in true })
        try await r.start()
        let task = r.context
        s.frame(RTFrame(seq: 1, scene: 1))
        await until { m.calls == [1] && task.vision.registry.solution != nil }
        precondition(s.posts.isEmpty)
        // Recompute the real warmed job through the production work executor.
        let warmed = task.vision.registry.solution!.job
        let probe = RTLatestWork<RTSpatialJob, RTPointResult?>()
        var computed = false
        probe.offer(warmed, compute:{ job in
            precondition(!Thread.isMainThread)
            return job.compute()
        }, consume:{ _, point in
            precondition(point?.x == 2 && point?.y == 6)
            computed = true
        })
        await until { computed }
        probe.close()
        s.frame(RTFrame(seq: 2, scene: 2))
        await until { task.vision.registry.solution?.job.sample.seq == 2 }
        m.emit([follow], request: 1)
        await until { s.posts == [2] }
        let down = CACurrentMediaTime()
        await until { CACurrentMediaTime() > down }
        s.frame(RTFrame(seq: 3, scene: 3))
        await until { task.vision.registry.analyzed?.seq == 3 }
        precondition(s.posts == [2] && m.calls == [1] && m.prefixes.isEmpty)
        s.callbacks[0](true, down)
        s.callbacks[0](true, down)
        await until { s.posts == [2, 3] }
        precondition(task.history[1]?.changedAt == 3 && task.history[2]?.dependency == 1)
        // The model stream is still held after two actual posts.
        precondition(m.prefixes.isEmpty)
        m.finish(request: 1)
        s.callbacks[1](true, CACurrentMediaTime())
        await until { m.prefixes == [0] && task.actions.outstanding.isEmpty }
        let epoch = task.vision.registry.epoch
        for seq in 4...7 {
            s.frame(RTFrame(seq: seq, scene: 3, outside: seq))
            await until { task.vision.registry.analyzed?.seq == seq }
        }
        precondition(s.posts == [2, 3] && task.vision.registry.epoch == epoch && task.semantic != nil)
        for seq in 8...48 {
            s.frame(RTFrame(seq: seq, scene: seq))
            await until { s.posts.last == seq }
            s.callbacks.last!(true, CACurrentMediaTime())
            await until { task.actions.outstanding.isEmpty }
        }
        precondition(s.posts.count == 43 && m.calls == [1] && task.history.count == 43)
        precondition(task.vision.previous?.seq == 47 && task.vision.current?.seq == 48)
        precondition(events.filter { $0["kind"] as? String == "semantic_registered" }.count == 1)
        precondition(
            events.filter { $0["kind"] as? String == "post" && $0["local"] as? Bool == true }.count == 43)
        s.frame(RTFrame(seq: 49, scene: 49, space: 1))
        await until { m.calls.count == 2 }
        precondition(task.semantic == nil && task.vision.geometryEpoch == 2 && s.posts.count == 43)
        m.emit([follow], request: 2)
        await until { s.posts.last == 49 }
        r.updateIntent("another", final: true)
        await until { m.calls.count == 3 }
        s.callbacks.last!(true, CACurrentMediaTime())
        await until { task.actions.outstanding.isEmpty }
        precondition(task.history[44]?.delivery == .delivered && task.semantic == nil)
        r.stop("manual")
        precondition(task.cancelled && task.vision.current == nil && task.history.count == 44)
        print(
            "Persistent tasks PASS: 43 local posts / 1 semantic request, held trailer, feedback first, revision, geometry"
        )

        // A position update changes the geometry of an instance but does not
        // create a new occurrence. Disappearance rearms appearance policies.
        for trigger in ["appearance", "replacement"] {
            let u = RTSurface()
            let v = RTModel()
            v.high = true
            let moving = RTVisualAdapter(id: "moving", description: "named object") { f in
                guard f.scene > 0 else { return .absent }
                return .found(RTVisualTarget(
                    id:"moving", bounds:CGRect(x:f.scene,y:1,width:1,height:1),
                    signature:Data([UInt8(f.scene)]), actionKey:Data([1]),
                    evidence:.axBounds, detectedSeq:f.seq))
            }
            let run = RTRuntime(
                surface: u, model: v, goal: "repeat", adapter: moving, emit: { _ in },
                confirm: { _, _ in true })
            try await run.start()
            u.frame(RTFrame(seq: 1, scene: 10))
            await until { v.calls.count == 1 }
            let install = RTCommand(
                op: "follow_target", text: "moving", callID: "watch", dispatch: trigger)
            v.emit([install], request: 1)
            v.finish(request: 1)
            await until { u.posts == [1] }
            u.callbacks[0](true, CACurrentMediaTime())
            await until { run.context.actions.outstanding.isEmpty }
            u.frame(RTFrame(seq: 2, scene: 40))
            await until { run.context.vision.registry.analyzed?.seq == 2 }
            precondition(u.posts == [1] && run.context.history[1]?.effect == .changed)
            run.confirmEffect(actionID: 1, success: true)
            precondition(run.context.history[1]?.effect == .confirmed)
            u.frame(RTFrame(seq: 3, scene: 0))
            await until { run.context.vision.registry.analyzed?.seq == 3 }
            if trigger == "replacement" {
                await until { v.calls.count == 2 }
                v.emit([install], request: 2)
                v.finish(request: 2)
            }
            u.frame(RTFrame(seq: 4, scene: 40))
            await until { u.posts == [1, 4] }
            precondition(v.calls.count == (trigger == "appearance" ? 1 : 2))
            run.stop("manual")
            u.callbacks[1](true, CACurrentMediaTime())
            await until { run.context.history[2]?.delivery == .delivered }
            precondition(run.context.cancelled && u.posts == [1, 4])
        }
        print("Movement, disappearance, scoped redecision, explicit outcome and late L1 PASS")

        for mode in ["correction", "takeover", "deadline", "conflict", "deny", "lateDeny"] {
            let u = RTSurface()
            let v = RTModel()
            v.high = true
            var approval: CheckedContinuation<Bool, Never>?
            var cutoff: Double?
            var stopped: String?
            let run = RTRuntime(
                surface: u, model: v, goal: "test", adapter: adapter, deadline: { cutoff },
                emit: { row in if row["kind"] as? String == "stopped" { stopped = row["reason"] as? String }
                },
                confirm: { _, _ in await withCheckedContinuation { approval = $0 } })
            try await run.start()
            u.frame(RTFrame(seq: 1, scene: 12))
            await until { v.calls == [1] }
            v.emit([follow], request: 1)
            await until { approval != nil }
            let old = approval!
            approval = nil
            switch mode {
            case "lateDeny":
                u.frame(RTFrame(seq:2,scene:20,space:1))
                await until { v.calls.count == 2 }
            case "correction": run.updateIntent("different", final: true)
            case "takeover":
                u.takeover("takeover")
                await until { u.cancelled }
            case "deadline": cutoff = CACurrentMediaTime() - 1
            default: u.frame(RTFrame(seq: 2, scene: 16))
            }
            if mode == "deny" {
                await until { run.context.vision.registry.analyzed?.seq == 2 }
                precondition(approval == nil)
            }
            old.resume(returning: mode != "deny" && mode != "lateDeny")
            if mode == "lateDeny" {
                v.emit([follow],request:2)
                await until { approval != nil }
                precondition(stopped == nil && u.posts.isEmpty)
                approval?.resume(returning:false)
                await until { stopped == "declined" }
            }
            if mode == "deny" {
                await until { stopped == "declined" }
                precondition(u.posts.isEmpty && approval == nil)
            } else if mode == "conflict" {
                await until { approval != nil }
                approval?.resume(returning: true)
                await until { u.posts == [2] }
                u.callbacks.last!(true, CACurrentMediaTime())
            } else {
                if mode == "deadline" { await until { stopped == "deadline" } }
                if mode == "correction" { await until { v.calls.count == 2 } }
                precondition(u.posts.isEmpty)
            }
            run.stop("manual")
        }
    }
}

@available(macOS 14, *)
@MainActor private final class RuleRun {
    let surface = RTSurface()
    let model = RTModel()
    var rows = [[String:Any]]()
    var runtime: RTRuntime!
    var command: RTCommand
    var cutoff: Double?

    init(_ trigger: String, missing: String = "wait") throws {
        command = RTCommand(op:"target_plan",text:"swatch",callID:"original",dispatch:"click")
        command.rule = try RTVisualRule.parse([
            "metric":"chroma","range":[0.4,1.0],"area":[0.001,0.2],"region":[0,0,0.9,0.9],
            "trigger":trigger,"missing":missing
        ] as [String:Any])
        command.finishOnCondition = missing == "advance"
        model.high = true
        let roi = CGRect(x:0,y:0,width:90,height:90)
        runtime = RTRuntime(surface:surface,model:model,goal:"follow swatch",bindRule:{ _,_,_ in
            RTVisualAdapter(id:"swatch",description:"swatch",search:roi) { frame in
                precondition(!Thread.isMainThread)
                if frame.scene == 0 { return .absent }
                if frame.scene < 0 { return .unobservable }
                if frame.secondObject {
                    return .ambiguous(RTMatchSummary(count:2,lowerBound:false,signature:Data([UInt8(frame.scene)])))
                }
                let x = frame.scene == 1 ? 10 : 40
                let color: UInt8 = frame.scene < 3 ? 1 : 2
                let rect = CGRect(x:x,y:10,width:8,height:8)
                let mask = RTSpatialSolver.Mask(width:8,height:8,origin:rect.origin,scale:1,
                                                pixels:Data(repeating:1,count:64))
                return .found(RTVisualTarget(id:"swatch",bounds:rect,signature:Data([UInt8(x),color]),
                    actionKey:Data([color]),evidence:.segmented(mask,nil,search:roi),detectedSeq:frame.seq))
            }
        },deadline:{ [weak self] in self?.cutoff },emit:{ [weak self] in self?.rows.append($0) },
        confirm:{ _,_ in true })
    }

    func events(_ kind: String) -> [[String:Any]] { rows.filter { $0["kind"] as? String == kind } }
    func observed(_ seq: Int) -> Bool {
        rows.contains { $0["seq"] as? Int == seq &&
            ["tracking_ready","detection_changed","target_unavailable"].contains($0["kind"] as? String ?? "") }
    }
    func start(scene: Int = 1, ambiguous: Bool = false) async throws {
        try await runtime.start()
        surface.frame(RTFrame(seq:1,scene:scene,secondObject:ambiguous))
        await RuntimeTests.until { self.model.calls == [1] }
        model.emit([command],request:1)
        model.finish(request:1)
    }
    func receipt(_ index: Int, down: Double = CACurrentMediaTime()) async {
        surface.callbacks[index](true,down)
        await RuntimeTests.until { self.events("receipt").count == index + 1 && CACurrentMediaTime() > down }
    }
}

@available(macOS 14, *)
extension RuntimeTests {
    static func triggerAndGapCases() async throws {
        // F07. Full detection order, including a translation with unchanged action key.
        for (trigger, expected) in [("once",[1]),("appearance",[1,5]),
                                    ("replacement",[1,3,5]),("relocation",[1,2,3,5])] {
            let t = try RuleRun(trigger)
            try await t.start()
            let s = t.surface
            await until { s.callbacks.count == 1 }
            await t.receipt(0)
            for (i,scene) in [2,3,0,3].enumerated() {
                let seq = i + 2
                s.frame(RTFrame(seq:seq,scene:scene))
                if expected.contains(seq) {
                    let index = expected.firstIndex(of:seq)!
                    await until { s.callbacks.count == index + 1 }
                    await t.receipt(index)
                } else {
                    await until { trigger == "once" ? t.model.offered.last == seq : t.observed(seq) }
                }
                if trigger == "once" && seq == 2 {
                    // A new post-down frame permits effect review. Leave the response open.
                    await until { t.model.calls.count == 2 }
                }
                precondition(s.posts == expected.filter { $0 <= seq })
            }
            if trigger == "once" {
                t.model.emit([RTCommand(op:"stop")],request:2)
                t.model.finish(request:2)
                await until { t.events("decision").contains { $0["request_id"] as? Int == 2 } }
            }
            precondition(s.boundDowns.count == expected.count)
            t.runtime.stop("manual")
        }

        // F08. Only a consumed gap strictly after down can rearm appearance.
        for mode in ["gapFirst","receiptFirst","early","coalesced","occluded","recovered","advance"] {
            let advance = mode == "recovered" || mode == "advance"
            let t = try RuleRun("appearance",missing:advance ? "advance" : "wait")
            try await t.start(scene:advance ? 0 : 1)
            let s = t.surface
            if advance {
                await until { t.observed(1) }
                precondition(s.posts.isEmpty && t.events("task_completed").isEmpty)
                s.frame(RTFrame(seq:2,scene:1))
            }
            await until { s.callbacks.count == 1 }
            let down = CACurrentMediaTime()
            await until { CACurrentMediaTime() > down }
            if mode == "receiptFirst" { await t.receipt(0,down:down) }
            s.frame(RTFrame(seq:3,scene:mode == "occluded" ? -1 : 0))
            if mode != "coalesced" { await until { t.observed(3) } }
            if mode == "recovered" || mode == "coalesced" {
                s.frame(RTFrame(seq:4,scene:1))
                await until { t.observed(4) }
            }
            if mode != "receiptFirst" { await t.receipt(0,down:mode == "early" ? CACurrentMediaTime() : down) }
            if mode == "advance" {
                await until { !t.events("task_completed").isEmpty }
                precondition((t.events("task_completed")[0]["source"] as? String)?.hasPrefix("observed_") == true)
                precondition(s.boundDowns.count == 1)
                continue
            }
            if mode != "recovered" && mode != "coalesced" {
                s.frame(RTFrame(seq:4,scene:1))
                await until { t.observed(4) }
            }
            if ["early","coalesced","occluded"].contains(mode) {
                // A later proven gap is a positive barrier for the negative assertion.
                s.frame(RTFrame(seq:5,scene:0))
                await until { t.observed(5) }
                precondition(s.boundDowns.count == 1)
                s.frame(RTFrame(seq:6,scene:1))
            }
            await until { s.callbacks.count == 2 }
            precondition(s.posts.last == (["early","coalesced","occluded"].contains(mode) ? 6 : 4))
            precondition(t.events("task_completed").isEmpty)
            await t.receipt(1)
            t.runtime.stop("manual")
        }
    }

    static func boundAndReviewCases() async throws {
        // F09. Hold the boundary after submit, independently of the scheduler's frame slot.
        for mode in ["roi","geometry","intent","deadline","stable","partial"] {
            let t = try RuleRun(mode == "stable" ? "replacement" : "once")
            if mode != "stable" { t.command.dispatch = "rightClick" }
            let s = t.surface
            s.holdDown = true
            try await t.start()
            await until { s.pendingDown != nil }
            let release = s.pendingDown!
            switch mode {
            case "roi":
                let a = RTFrame(seq:1,scene:1), b = RTFrame(seq:2,scene:1,secondObject:true)
                precondition(a.agrees(with:b,x:13,y:13) && !a.exactlyMatches(b,in:CGRect(x:0,y:0,width:90,height:90)))
                s.frame(b)
            case "geometry": s.frame(RTFrame(seq:2,scene:1,space:1))
            case "intent": t.runtime.updateIntent("another goal",final:true)
            case "deadline": t.cutoff = CACurrentMediaTime() - 1
            case "stable":
                for seq in 2...101 { s.frame(RTFrame(seq:seq,scene:1,outside:seq)) }
            default: break
            }
            release()
            if mode == "stable" || mode == "partial" {
                precondition(s.boundDowns.count == 1 && s.staleCount == 0)
                s.callbacks[0](mode == "stable",CACurrentMediaTime())
                await until { t.events("receipt").count == 1 }
                if mode == "stable" {
                    var last = CACurrentMediaTime(), longest = 0.0
                    for (index,scene) in [3,1,3].enumerated() {
                        let start = 102 + index * 101
                        s.frame(RTFrame(seq:start,scene:scene))
                        await until { s.pendingDown != nil }
                        for seq in (start+1)...(start+100) {
                            s.frame(RTFrame(seq:seq,scene:scene,outside:seq))
                        }
                        s.pendingDown!()
                        precondition(s.boundDowns.count == index + 2)
                        await t.receipt(index+1)
                        let now = CACurrentMediaTime()
                        longest = max(longest,now-last)
                        last = now
                    }
                    precondition(s.staleCount == 0)
                    print("F09 simulated downs",s.boundDowns.count,"stale",s.staleCount,"max receipt interval",longest)
                }
                if mode == "partial" {
                    precondition(s.native == ["rightClick"])
                    await until { t.events("stopped").first?["reason"] as? String == "partial_input" }
                }
            } else {
                await until { t.events("receipt").count == 1 }
                precondition(s.staleCount == 1 && s.boundDowns.isEmpty)
                let post = t.events("post").first?["action_id"] as? Int
                let receipt = t.events("receipt")[0]
                precondition(post != nil && post == receipt["action_id"] as? Int)
                precondition(receipt["ok"] as? Bool == false && receipt["delivery"] as? String == "not_sent")
            }
            t.runtime.stop("manual")
        }

        // F10. Vary transport identity and unrelated pixels, then the actual match summary.
        let t = try RuleRun("appearance",missing:"review")
        try await t.start(ambiguous:true)
        await until { t.model.calls.count == 2 }
        var equivalent = t.command
        equivalent.callID = "different"
        equivalent.targetDescription = "same swatch"
        t.model.emit([equivalent],request:2)
        t.model.finish(request:2)
        await until { t.events("decision").contains { $0["request_id"] as? Int == 2 } }
        for seq in 2...101 {
            t.surface.frame(RTFrame(seq:seq,scene:1,outside:seq,secondObject:true))
            await until { t.model.offered.last == seq }
        }
        precondition(t.events("request_started").count == 2 && t.surface.posts.isEmpty)
        t.surface.frame(RTFrame(seq:102,scene:2,secondObject:true))
        await until { t.model.calls.count >= 3 }
        precondition(t.model.calls == [1,1,102] && t.surface.boundDowns.isEmpty)
        t.runtime.stop("manual")
        t.model.finish(request:3)
    }

    static func initialBindingRecovery() async throws {
        let oldDelay = RTHighLoop.initialBindingReviewDelay
        let oldFrames = RTHighLoop.initialBindingReviewFrames
        RTHighLoop.initialBindingReviewDelay = 0
        RTHighLoop.initialBindingReviewFrames = 4
        defer {
            RTHighLoop.initialBindingReviewDelay = oldDelay
            RTHighLoop.initialBindingReviewFrames = oldFrames
        }
        func rule(_ area: [Double]) throws -> RTVisualRule {
            try RTVisualRule.parse(["metric":"chroma","range":[0.35,1],"area":area,
                                    "region":[0,0,1,1],"trigger":"appearance","missing":"wait"])
        }
        func plan(_ rule: RTVisualRule) -> RTCommand {
            var c = RTCommand(op:"target_plan", text:"swatch", callID:"orig", dispatch:"click")
            c.rule = rule
            c.after = []
            return c
        }
        do {
            let surface = RTSurface(), model = RTModel()
            model.high = true
            var events = [[String:Any]]()
            let trace = RTBindingTrace(reason:"no_pixels", pixels:0, components:0,
                areaRejected:0, fillRejected:0, aspectRejected:0, accepted:0)
            let runtime = RTRuntime(surface:surface, model:model, goal:"find swatch", bindRule:{ _,_,_ in
                RTVisualAdapter(id:"swatch", description:"swatch", trace:{ trace }) { _ in .absent }
            }, emit:{ events.append($0) }, confirm:{ _,_ in true })
            try await runtime.start()
            surface.frame(RTFrame(seq:1, scene:1))
            await until { model.calls == [1] }
            let original = try rule([0.5, 1.0])
            model.emit([plan(original)], request:1)
            model.finish(request:1)
            for seq in 2...8 {
                surface.frame(RTFrame(seq:seq, scene:1))
                await until { runtime.context.candidates[0]?.result?.0.seq == seq || model.calls.count >= 2 }
                if model.calls.count >= 2 { break }
            }
            await until { model.calls.count == 2 }
            precondition(model.calls.count == 2 && model.observations[2] != nil)
            precondition(model.observations[2]?.contains("Runtime diagnostics:") == true)
            precondition(model.observations[2]?.contains("reason=no_pixels") == true)
            // An unchanged review returns to wait and does not loop.
            model.emit([RTCommand(op:"stop")], request:2)
            model.finish(request:2)
            await until { events.contains { $0["kind"] as? String == "initial_review_waiting" } }
            for seq in 9...14 {
                surface.frame(RTFrame(seq:seq, scene:1))
                await until { runtime.context.candidates[0]?.result?.0.seq == seq }
            }
            try await Task.sleep(for: .milliseconds(80))
            precondition(model.calls.count == 2)
            runtime.stop("manual")
        }
        do {
            final class Flag: @unchecked Sendable {
                private let lock = NSLock()
                private var value = false
                func set(_ next: Bool) { lock.withLock { value = next } }
                func get() -> Bool { lock.withLock { value } }
            }
            let surface = RTSurface(), model = RTModel()
            model.high = true
            var events = [[String:Any]]()
            let matches = Flag()
            let trace = RTBindingTrace(reason:"filtered_area", pixels:64, components:1,
                areaRejected:1, fillRejected:0, aspectRejected:0, accepted:0)
            let runtime = RTRuntime(surface:surface, model:model, goal:"find swatch", bindRule:{ _,_,_ in
                RTVisualAdapter(id:"swatch", description:"swatch", trace:{ trace }) { frame in
                    guard matches.get() else { return .absent }
                    let rect = CGRect(x:10,y:10,width:8,height:8)
                    let mask = RTSpatialSolver.Mask(width:8,height:8,origin:rect.origin,scale:1,
                                                    pixels:Data(repeating:1,count:64))
                    return .found(RTVisualTarget(id:"swatch", bounds:rect, signature:Data([1]),
                        actionKey:Data([1]), evidence:.segmented(mask,nil,search:rect),
                        detectedSeq:frame.seq))
                }
            }, emit:{ events.append($0) }, confirm:{ _,_ in true })
            try await runtime.start()
            surface.frame(RTFrame(seq:1, scene:1))
            await until { model.calls == [1] }
            let original = try rule([0.5, 1.0])
            model.emit([plan(original)], request:1)
            model.finish(request:1)
            for seq in 2...8 {
                surface.frame(RTFrame(seq:seq, scene:1))
                await until { runtime.context.candidates[0]?.result?.0.seq == seq || model.calls.count >= 2 }
                if model.calls.count >= 2 { break }
            }
            await until { model.calls.count == 2 }
            let revised = try rule([0.0, 1.0])
            model.emit([plan(revised)], request:2)
            model.finish(request:2)
            await until { events.contains { $0["kind"] as? String == "review_applied" } }
            precondition(runtime.context.plan?.steps[0].rule?.area == [0.0,1.0])
            matches.set(true)
            surface.frame(RTFrame(seq:9, scene:2))
            await until { events.contains { $0["kind"] as? String == "step_bound" } }
            await until { surface.boundDowns.count == 1 || surface.posts.count == 1 }
            precondition(surface.boundDowns.count == 1 || surface.posts.count == 1)
            runtime.stop("manual")
        }
        print("Initial binding review, diagnostics, unchanged wait and revised-rule recovery PASS")
    }
}

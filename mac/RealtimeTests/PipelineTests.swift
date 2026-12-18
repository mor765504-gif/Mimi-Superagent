// Production Runtime -> HighLoop -> Model -> Ingress + URLSession. Only the
// provider and physical surface are replaced. No real API key or GUI. Optional loopback-only transport.
import Foundation
import QuartzCore

@available(macOS 14, *)
private final class HeldResponse: URLProtocol {
    static let requests = AsyncStream<HeldResponse>.makeStream()

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        precondition(request.url?.path == "/responses")
        let response = HTTPURLResponse(
            url: request.url!, statusCode: 200, httpVersion: nil,
            headerFields: ["Content-Type": "text/event-stream"])!
        client!.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        Self.requests.continuation.yield(self)
    }

    private var items = [[String: Any]]()
    private func send(_ event: [String: Any]) {
        let data = try! JSONSerialization.data(withJSONObject: event)
        client!.urlProtocol(self, didLoad: Data("data: ".utf8) + data + Data("\n\n".utf8))
    }
    func click(_ x: Int, basis: String? = nil) {
        let tag = basis.map { #","basis":"\#($0)""# } ?? ""
        let item: [String: Any] = [
            "type": "function_call", "name": "click",
            "call_id": "id_\(x)", "arguments": "{\"x\":\(x),\"y\":16\(tag)}",
        ]
        send(["type": "response.output_item.done", "output_index": items.count, "item": item])
        items.append(item)
    }
    func sendPlan(_ json:String) {
        let item: [String:Any] = ["type":"function_call","name":"target_plan","call_id":"rule","arguments":json]
        send(["type":"response.output_item.done","output_index":0,"item":item])
        items.append(item)
    }
    func visualPlan() {
        let item: [String:Any] = ["type":"function_call","name":"target_plan","call_id":"visual",
            "arguments":#"{"steps":[{"title":"icon","operation":"click","box":[1,1,3,3],"after":[]}]}"#]
        send(["type":"response.output_item.done","output_index":0,"item":item])
        items.append(item)
    }
    func interrupt(_ mode:String) {
        switch mode {
        case "item_rejected": sendPlan("{}")
        case "stream_missing_completion": send(["type":"response.output_text.delta","delta":"pending"])
        case "output_mismatch":
            send(["type":"response.completed","response":["status":"completed","output":[["type":"function_call"]]] as [String:Any]])
        case "stream_trailer_failure":
            client!.urlProtocol(self,didLoad:Data("data: {".utf8))
        default: preconditionFailure()
        }
        client!.urlProtocolDidFinishLoading(self)
    }
    func done() {
        let item: [String:Any] = ["type":"function_call","name":"done","call_id":"check","arguments":"{}"]
        send(["type":"response.output_item.done","output_index":0,"item":item])
        items.append(item)
        complete()
    }
    func complete() {
        send([
            "type": "response.completed", "response": ["output": items, "status": "completed"] as [String: Any],
        ])
        client!.urlProtocolDidFinishLoading(self)
    }
}

@available(macOS 14, *)
@MainActor private final class RecordedSurface: RTInputSurface {
    let canPipelineClicks = true
    let desktop = true
    func clickScope(_ command: RTCommand, source: RTFrame) -> UInt32? { 42 }
    private let binding = UUID()
    private var onFrame: ((RTFrame) -> Void)?
    var posts = [Int]()
    var ys = [Int]()
    var downTimes = [Double]()
    var callbacks = [(Bool, Double) -> Void]()
    func invalidatePending() {}
    func keyboardGuard() -> @MainActor () -> Bool { { true } }
    func start(onFrame: @escaping (RTFrame) -> Void, onStop: @escaping (String) -> Void) async throws {
        self.onFrame = onFrame
    }
    private var latest: RTFrame?
    func showFrame(_ frame: RTFrame) {
        latest = frame
        onFrame?(frame)
    }
    var holdBound = false
    var pendingDown: (() -> Void)?
    var stale = 0
    func postBound(command: RTCommand, source: RTFrame, clickWindow: UInt32?,
                   search: CGRect, validate: @escaping @MainActor (RTFrame) -> Bool,
                   completion: @escaping (RTBoundResult) -> Void) throws {
        let deliver = { [self] in
            guard let latest, source.exactlyMatches(latest, in: search), validate(latest) else {
                stale += 1
                completion(.staleBeforeDown)
                return
            }
            record(command) { completion(.finished(ok: $0, down: $1)) }
        }
        if holdBound {
            precondition(pendingDown == nil)
            pendingDown = deliver
        } else { deliver() }
    }
    func show(_ seq: Int) {
        let now = CACurrentMediaTime()
        onFrame?(
            .fixture(
                seq: seq, shown: now, width: 128, height: 64, binding: binding, stride: 512,
                pixels: Data(repeating: UInt8(seq * 40), count: 512 * 64)))
    }
    func post(
        command: RTCommand, source: RTFrame, clickWindow: UInt32?, focusGuard: (@MainActor () -> Bool)?,
        motion: @escaping @MainActor (Double, Double, String, Double) -> Void,
        completion: @escaping (Bool, Double) -> Void
    ) throws {
        record(command, completion: completion)
    }
    private func record(_ command: RTCommand, completion: @escaping (Bool, Double) -> Void) {
        downTimes.append(CACurrentMediaTime())
        posts.append(command.x)
        ys.append(command.y)
        callbacks.append(completion)
    }
    func post(x: Int, y: Int, source: RTFrame, completion: @escaping (Bool, Double) -> Void) throws {
        fatalError("High fell through to legacy")
    }
    func cancel() {}
    func stop() { onFrame = nil }
}

@available(macOS 14, *)
@main @MainActor struct PipelineTests {
    static func until(_ satisfied: () -> Bool, line: UInt = #line) async {
        let limit = CACurrentMediaTime() + 4
        while !satisfied() {
            precondition(CACurrentMediaTime() < limit, "held-event deadlock", line: line)
            await Task.yield()
        }
    }

    static func checkTracking(_ adapter: RTVisualAdapter, frames: [RTFrame]) {
        let stamp = RTTaskStamp(id: UUID(), revision: 1, geometry: 1)
        for frame in frames {
            let candidate = RTTrackingJob(stamp: stamp, sample: frame, adapter: adapter, step: 0, phaseVersion: 0)
            let active = RTTrackingJob(stamp: stamp, sample: frame, adapter: adapter, step: nil, phaseVersion: 0)
            precondition(candidate.compute().same(as: active.compute()))
        }
    }

    static func solve(_ target: RTVisualTarget, on frame: RTFrame,
                      previous: RTCommand? = nil) -> RTPointResult? {
        RTSpatialJob(stamp: .init(id: UUID(), revision: 1, geometry: 1),
                     sample: frame, target: target, epoch: 1, dependency: nil,
                     previous: previous, adapterToken: UUID(), instanceID: 1,
                     solveID: 1, solveSeq: frame.seq).compute()
    }

    static func checkAudit(_ audit: RTSessionAudit) throws {
        let data = try audit.data()
        let repeatData = try audit.data()
        precondition(data == repeatData && audit.starts == 1)
        let root = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        precondition(root["version"] as? Int == 2 && root["starts"] as? Int == 1)
        let rows = root["events"] as! [[String: Any]]
        func events(_ kind: String) -> [[String: Any]] { rows.filter { $0["kind"] as? String == kind } }
        func number(_ row: [String: Any], _ key: String) -> Int {
            guard let n = row[key] as? Int, n >= 0 else { fatalError("missing \(key) in \(row)") }
            return n
        }
        let start = events("request_started").first!
        let task = start["task_id"] as! String
        precondition(UUID(uuidString: task) != nil)
        _ = number(start, "demand_id")
        let request = number(start, "request_id")
        precondition(events("network").contains { $0["request_id"] as? Int == request })
        let network = events("network").first!
        let encoded = events("vision_ready").first { $0["seq"] as? Int == 2 }!
        precondition(encoded["request_id"] == nil && encoded["unchanged_reuse"] as? Bool == false)
        precondition((network["request"] as! Double) < (encoded["received"] as! Double))
        precondition((encoded["received"] as! Double) <= (encoded["encode_start"] as! Double))
        precondition((encoded["base64_end"] as! Double) < (network["completed_at"] as! Double))
        precondition(events("vision_ready").contains {
            $0["seq"] as? Int == 3 && $0["unchanged_reuse"] as? Bool == false
        })
        let step = events("step_registered").first!
        precondition(step["trigger"] as? String == "replacement")
        let posts = events("post"), receipts = events("receipt")
        precondition(posts.count == 3 && receipts.count == 3)
        precondition(Set(posts.map { number($0, "instance_id") }).count == 1)
        for key in ["action_id", "solve_id"] {
            precondition(Set(posts.map { number($0, key) }).count == 3)
        }
        for post in posts {
            let id = number(post, "action_id")
            let receipt = receipts.first { $0["action_id"] as? Int == id }!
            let ready = events("spatial_ready").first { $0["solve_id"] as? Int == number(post, "solve_id") }!
            for row in [post, receipt, ready] {
                precondition(row["task_id"] as? String == task)
                precondition(number(row, "intent_id") == number(step, "intent_id"))
                precondition(number(row, "instance_id") == number(post, "instance_id"))
                precondition(number(row, "solve_id") == number(post, "solve_id"))
            }
            for row in [post, receipt] {
                precondition(row["method"] as? String == "slq")
                precondition(number(row, "validated_seq") >= number(row, "solve_seq"))
            }
        }
        let privateKeys = Set(["target_id","title","call_id","arguments","x","y","pixels","mask","key","description"])
        precondition(rows.allSatisfy { privateKeys.isDisjoint(with: $0.keys) })
        precondition(!String(decoding: data, as: UTF8.self).contains("current object"))
        if let path = ProcessInfo.processInfo.environment["MIMI_AUDIT_FIXTURE"], !path.isEmpty {
            try data.write(to: URL(fileURLWithPath: path), options: .withoutOverwriting)
        }
    }

    static func coalescing() {
        let binding = UUID()
        func frame(_ seq: Int, _ rgb: UInt8) -> RTFrame {
            .fixture(
                seq: seq, shown: Double(seq), width: 1, height: 1,
                binding: binding, stride: 4, pixels: Data([rgb, rgb, rgb, 255]))
        }
        let slot = RTFrameSlot()
        slot.watch(frame(1, 100))
        precondition(slot.offer(frame(2, 104)))
        precondition(!slot.offer(frame(3, 102)))
        precondition(!slot.offer(frame(4, 100)))
        precondition(!slot.claim(frame(1, 100)))
        let result = slot.takeBurst()
        precondition(result?.frame.seq == 4 && result?.conflict == true)
        precondition(slot.offer(frame(5, 102)))
        precondition(!slot.offer(frame(6, 100)))
        precondition(slot.takeBurst()?.conflict == false)
        precondition(slot.claim(frame(1, 100)))
        precondition(!slot.claim(frame(1, 100)))
    }

    // The transport response is deliberately supplied by a fixture. This checks
    // interpretation and execution, never model selection or real mouse delivery.
    static func ruleFlow() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [HeldResponse.self]
        let binding = UUID()
        let width = 128, height = 96
        func image(_ seq:Int,_ offset:Int, _ color:[UInt8], duplicate:Bool = false, ring:Bool = false) -> RTFrame {
            var data = Data(repeating:0,count:width*height*4)
            for j in 0..<(height*width) { data[4*j+3] = 255 }
            if offset >= 0 {
                for start in (duplicate ? [offset,96] : [offset]) {
                    for y in 20..<44 {
                        for x in 0..<24 {
                            if ring && (6..<18).contains(x) && (26..<38).contains(y) { continue }
                            let i = (y*width+start+x)*4
                            for c in 0..<3 { data[i+c] = color[c] }
                        }
                    }
                }
            }
            return RTFrame.fixture(seq:seq,shown:CACurrentMediaTime(),width:width,height:height,
                binding:binding,stride:width*4,pixels:data)
        }
        let rgb:[UInt8] = [44,175,230]
        let other:[UInt8] = [241,75,37]
        let rule = #"{"metric":"chroma","range":[0.35,1],"area":[0.005,0.4],"region":[0,0,1,1],"trigger":"replacement","missing":"advance"}"#
        let legacyArgs = #"{"steps":[{"title":"current object","operation":"click","rule":\#(rule),"finishOnCondition":true}]}"#
        let args = #"{"steps":[{"target":{"description":"current object","binding":"visual_rule","predicate":{"metric":"chroma","range":[0.35,1],"area":[0.005,0.4],"region":[0,0,1,1]}},"operation":"click","trigger":"replacement","on_missing":"advance","on_ambiguous":"review","finishOnCondition":true}]}"#
        let port = RecordedSurface()
        let model = RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,desktop:false,effort:.none)
        var events = [[String:Any]]()
        let audit = RTSessionAudit()
        let runner = RTRuntime(surface:port,model:model,goal:"Keep clicking new matching items until none remain",bindRule:{ predicate,source,box in
            RTRegionBinding(rule:predicate,source:source,anchor:box,workspace:false)?.adapter(port)
        },emit:{events.append($0); audit.record($0)},confirm:{_,_ in true})
        var requests = HeldResponse.requests.stream.makeAsyncIterator()
        try await runner.start()
        port.showFrame(image(1,8,rgb))
        let response = await requests.next()!
        response.sendPlan(args)
        await until { port.posts.count == 1 }
        precondition(port.posts == [19] && port.ys == [31])
        // New shape and color arrive while the prior receipt and SSE tail are held.
        port.showFrame(image(2,55,other,ring:true))
        await until { runner.context.vision.current?.seq == 2 }
        precondition(port.posts.count == 1)
        port.callbacks[0](true,port.downTimes[0])
        await until { port.posts.count == 2 && events.contains {
            $0["kind"] as? String == "vision_ready" && $0["seq"] as? Int == 2
        } }
        precondition((55..<79).contains(port.posts[1]) && (20..<44).contains(port.ys[1]))
        precondition(!(61..<73).contains(port.posts[1]) || !(26..<38).contains(port.ys[1]))
        precondition(events.allSatisfy { $0["kind"] as? String != "reconciled" })
        response.complete()
        port.callbacks[1](true,port.downTimes[1])
        await until { runner.context.actions.outstanding.isEmpty && runner.context.actions.owner == nil }
        // A translation alone must not rearm a replacement policy.
        port.showFrame(image(3,26,other,ring:true))
        await until { runner.context.candidates[0]?.result?.0.seq == 3 && events.contains {
            $0["kind"] as? String == "vision_ready" && $0["seq"] as? Int == 3
        } }
        precondition(port.posts.count == 2)
        port.showFrame(image(4,26,rgb))
        await until { port.posts.count == 3 }
        port.callbacks[2](true,port.downTimes[2])
        port.showFrame(image(5,-1,rgb))
        await until { runner.context.completed }
        precondition(events.filter { $0["kind"] as? String == "request_started" }.count == 1)
        precondition(runner.context.history.count == 3 && runner.context.completionSource == "observed_absent")
        precondition(events.filter { $0["kind"] as? String == "receipt" }.count == 3)
        await until { events.contains { $0["kind"] as? String == "network" } }
        try checkAudit(audit)
        // One intent, a real gap in the synthetic frames and two distinct
        // instances. Merely moving the first one must not rearm appearance.
        do {
            let io = RecordedSurface(), evidence = RTSessionAudit()
            let transport = RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none)
            let run = RTRuntime(surface:io,model:transport,goal:"Act once per appearance",
                bindRule:{ predicate,source,box in
                    RTRegionBinding(rule:predicate,source:source,anchor:box,workspace:false)?.adapter(io)
                },emit:{ evidence.record($0) },confirm:{ _,_ in true })
            try await run.start()
            io.showFrame(image(1,8,rgb))
            let reply = await requests.next()!
            reply.sendPlan(args.replacingOccurrences(of:"replacement",with:"appearance")
                .replacingOccurrences(of:"advance",with:"wait")
                .replacingOccurrences(of:"true",with:"false"))
            reply.complete()
            await until { io.posts.count == 1 }
            io.callbacks[0](true,io.downTimes[0])
            await until { run.context.actions.outstanding.isEmpty }
            io.showFrame(image(2,56,rgb))
            await until { run.context.plan?.nodes[0].observed?.seq == 2 }
            precondition(io.posts.count == 1)
            io.showFrame(image(3,-1,rgb))
            await until { run.context.plan?.nodes[0].gapAccepted == true }
            io.showFrame(image(4,56,rgb))
            await until { io.posts.count == 2 }
            io.callbacks[1](true,io.downTimes[1])
            await until { run.context.actions.outstanding.isEmpty && run.context.actions.owner == nil }
            precondition(run.context.requestID == 1 && !run.context.completed)
            let history = Array(run.context.history.values)
            precondition(history.count == 2 && history.allSatisfy { $0.delivery == .delivered && $0.method == .slq })
            precondition(Set(history.compactMap(\.intentID)).count == 1 && Set(history.compactMap(\.instanceID)).count == 2)
            precondition(Set(history.compactMap(\.solveID)).count == 2 && io.posts == [19,67])
            run.stop("manual")
            if let path = ProcessInfo.processInfo.environment["MIMI_AUDIT_FIXTURE"] {
                try evidence.data().write(to:URL(fileURLWithPath:path+".instances"), options:.withoutOverwriting)
            }
            print("Synthetic gap, one plan, two distinct instances with L1 and no motion replay PASS")
        }
        // Absence alone cannot satisfy a semantic end condition.
        for mode in ["done","stale_owner","binding_done","reappeared","input"] {
            let io = RecordedSurface()
            let transport = RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none)
            var rows = [[String:Any]]()
            let test = RTRuntime(surface:io,model:transport,goal:"Repeated action until an explicit end signal",
                bindRule:{ rule,source,box in
                    RTRegionBinding(rule:rule,source:source,anchor:box,workspace:false)?.adapter(io)
                },emit:{rows.append($0)},confirm:{_,_ in true})
            try await test.start()
            io.showFrame(image(1,8,rgb))
            let first = await requests.next()!
            let check = args.replacingOccurrences(of:"advance",with:"check_goal")
            precondition((try? RTToolStream.plan(id:"bad",arguments:check)) == nil)
            precondition((try? RTToolStream.plan(id:"bad",arguments:check.replacingOccurrences(of:"true",with:"false"))) == nil)
            let whole = mode == "done" || mode == "stale_owner"
            let plan = args.replacingOccurrences(of:"true",with:"false")
            first.sendPlan(whole ? plan : plan.replacingOccurrences(of:"advance",with:"review"))
            first.complete()
            await until { io.posts.count == 1 }
            io.callbacks[0](true,io.downTimes[0])
            io.showFrame(image(2,-1,rgb))
            let review = await requests.next()!
            precondition(!test.context.completed && rows.contains {
                $0["kind"] as? String == "request_started" && $0["request_id"] as? Int == 2 &&
                $0["role"] as? String == (whole ? "owner" : "review") &&
                $0["cause"] as? String == (whole ? "plan_review" : "missing")
            })
            if mode == "stale_owner" {
                io.showFrame(image(3,56,other))
                await until { test.context.vision.current?.seq == 3 }
            }
            if mode == "reappeared" {
                io.showFrame(image(3,56,other))
                await until { io.posts.count == 2 }
            }
            if mode == "input" { review.click(40); review.complete() } else { review.done() }
            await until { rows.contains { $0["kind"] as? String == "decision" && $0["request_id"] as? Int == 2 } }
            if mode == "done" { await until { test.context.completed } }
            if mode == "stale_owner" {
                await until { rows.contains { $0["kind"] as? String == "stale" && $0["request_id"] as? Int == 2 } }
                let fresh = await requests.next()!
                fresh.complete()
                await until { rows.contains { $0["kind"] as? String == "decision" && $0["request_id"] as? Int == 3 } }
            }
            precondition(test.context.completed == (mode == "done"))
            precondition(io.posts.count == (mode == "reappeared" ? 2 : 1))
            if mode == "reappeared" { io.callbacks[1](true,io.downTimes[1]) }
            test.stop("manual")
        }
        print("Plan release, fresh owner completion, stale done and read-only review rejection PASS")
        // A coordinate decision does not authorize repetition. When the
        // provider later supplies a rule, further matches stay local.
        do {
            let io = RecordedSurface()
            let transport = RTModel(key:"fixture",environment:[:],configuration:config,
                                    toolsEnabled:true,desktop:false,effort:.none)
            var trace = [[String:Any]]()
            let run = RTRuntime(surface:io,model:transport,goal:"Process matching items until none remain",
                bindRule:{ predicate,source,box in
                    RTRegionBinding(rule:predicate,source:source,anchor:box,workspace:false)?.adapter(io)
                },emit:{trace.append($0)},confirm:{_,_ in true})
            try await run.start()
            io.showFrame(image(1,8,rgb))
            let single = await requests.next()!
            single.click(19,basis:"no_safe_binding")
            single.complete()
            await until { io.posts.count == 1 }
            io.callbacks[0](true,io.downTimes[0])
            await until { trace.contains { $0["kind"] as? String == "reconciled" } }
            io.showFrame(image(2,8,rgb))
            await until { run.context.vision.current?.seq == 2 }
            precondition(run.context.requestID == 1 && run.context.plan == nil)
            io.showFrame(image(3,55,other))
            let second = await requests.next()!
            second.sendPlan(args)
            second.complete()
            await until { io.posts.count == 2 }
            io.callbacks[1](true,io.downTimes[1])
            io.showFrame(image(4,22,rgb,ring:true))
            await until { io.posts.count == 3 }
            io.callbacks[2](true,io.downTimes[2])
            io.showFrame(image(5,-1,rgb))
            await until { run.context.completed }
            precondition(run.context.requestID == 2)
            let methods = trace.filter { $0["kind"] as? String == "post" }.compactMap { $0["method"] as? String }
            precondition(methods == ["explicit","slq","slq"])
            let posts = trace.filter { $0["kind"] as? String == "post" }
            precondition(posts[0]["click_basis"] as? String == "no_safe_binding")
            precondition(posts[0]["intent_id"] == nil && posts[0]["solve_id"] == nil)
            precondition(posts.dropFirst().allSatisfy { $0["click_basis"] == nil && $0["solve_id"] != nil })
            print("Fixture click to persistent rule: 3 recorded inputs / 2 requests PASS")
        }
        // Distinguish wire failures using the URLSession delegate and the exported event.
        for mode in ["item_rejected","stream_missing_completion","output_mismatch","stream_trailer_failure"] {
            let stub = RecordedSurface(), log = RTSessionAudit()
            var errorRows = [[String:Any]]()
            let run = RTRuntime(surface:stub,
                model:RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none),
                goal:"record",emit:{ errorRows.append($0); log.record($0) },confirm:{ _,_ in true })
            try await run.start()
            stub.showFrame(image(1,10,rgb))
            let pending = await requests.next()!
            pending.interrupt(mode)
            await until { errorRows.contains { $0["kind"] as? String == "drain_finished" } }
            let export = try JSONSerialization.jsonObject(with:log.data()) as! [String:Any]
            let diagnostics = export["events"] as! [[String:Any]]
            precondition(stub.downTimes.isEmpty && diagnostics.contains { $0["kind"] as? String == "network" && $0[mode] as? Int == 1 })
            precondition(!run.context.completed)
        }
        print("F14 URLSession rejection, missing completion, conflicting output and malformed trailer PASS")
        // A second session, multiple eligible components -> no guessing.
        let port2 = RecordedSurface()
        let model2 = RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none)
        let retry = RTRuntime(surface:port2,model:model2,goal:"Process items",bindRule:{ predicate,source,box in
            RTRegionBinding(rule:predicate,source:source,anchor:box,workspace:false)?.adapter(port2)
        },emit:{ _ in },confirm:{_,_ in true})
        try await retry.start()
        port2.showFrame(image(6,10,rgb,duplicate:true))
        let first = await requests.next()!
        first.sendPlan(legacyArgs)
        first.complete()
        let review = await requests.next()!
        precondition(port2.posts.isEmpty && retry.context.requestID == 2)
        review.complete()
        retry.stop("manual")
        precondition(!retry.context.completed)
        // No accidental dependency release on unrelated UI movement.
        let one = rule.replacingOccurrences(of:"replacement",with:"once").replacingOccurrences(of:"advance",with:"wait")
        let expected = #"{"metric":"rgbDistance","reference":[0.145,0.294,0.945],"range":[0,0.01],"area":[0.005,0.4],"region":[0,0,1,1],"trigger":"once","missing":"wait"}"#
        let condition = #"{"steps":[{"title":"object","operation":"rightClick","rule":\#(one),"expected":\#(expected),"finishOnCondition":true}]}"#
        let port3 = RecordedSurface()
        let model3 = RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none)
        let guarded = RTRuntime(surface:port3,model:model3,goal:"Review",bindRule:{ predicate,source,box in
            RTRegionBinding(rule:predicate,source:source,anchor:box,workspace:false)?.adapter(port3)
        },emit:{ _ in },confirm:{_,_ in true})
        try await guarded.start()
        port3.showFrame(image(10,12,rgb))
        let incoming = await requests.next()!
        incoming.sendPlan(condition)
        incoming.complete()
        await until { port3.posts.count == 1 }
        port3.callbacks[0](true,port3.downTimes[0])
        port3.showFrame(image(11,12,rgb,duplicate:true))
        await until { guarded.context.candidates[0]?.result?.0.seq == 11 }
        precondition(!guarded.context.completed && guarded.context.history[1]?.effect == .changed)
        port3.showFrame(image(12,34,other))
        await until { guarded.context.completed }
        precondition(port3.posts.count == 1 && guarded.context.completionSource == "observed_present")
        let invalidGraph = #"{"steps":[{"title":"stream","operation":"click","rule":\#(rule)},{"title":"next","operation":"click"}]}"#
        precondition((try? RTToolStream.plan(id:"x",arguments:invalidGraph.replacingOccurrences(of:"advance",with:"wait"))) == nil)
        precondition((try? RTToolStream.plan(id:"x",arguments:invalidGraph.replacingOccurrences(of:rule,with:one))) == nil)
        let parsed = try RTVisualRule.parse(JSONSerialization.jsonObject(with:Data(rule.utf8)))
        let firstFrame = image(20,8,rgb)
        let duplicate = image(21,8,rgb,duplicate:true)
        let adapter = RTRegionBinding(rule:parsed,source:firstFrame,anchor:nil,workspace:false)!.adapter(port)
        guard case .found(let original) = adapter.detect(firstFrame),
              case .segmented(let foreground, let regions, let search) = original.evidence,
              case .absent = adapter.detect(image(22,-1,rgb)),
              case .ambiguous(let multiple) = adapter.detect(duplicate) else { fatalError("rule states") }
        precondition(adapter.trace()?.reason == "multiple" && adapter.trace()?.accepted == 2)
        _ = adapter.detect(image(22,-1,rgb))
        precondition(adapter.trace()?.reason == "no_pixels" && adapter.trace()?.pixels == 0)
        _ = adapter.detect(firstFrame)
        precondition(adapter.trace()?.reason == "ok" && adapter.trace()?.accepted == 1)
        precondition(multiple.count == 2 && adapter.search == search && original.detectedSeq == firstFrame.seq)
        let grid128 = RTSpatialSolver.Grid(screenWidth:128,windowOrigin:CGPoint(x:-0.5,y:-0.5),columns:128)!
        let choice = RTSpatialSolver.solve(foreground,regions:regions,previous:nil,grid:grid128)!.choices[0]
        let sample = solve(original,on:firstFrame)!
        precondition(sample.method == .slq && sample.x == 19 && sample.y == 31)
        precondition(choice.area == 576 && choice.area / Double(width*height) == 0.046875)
        precondition(choice.chessboardDepth == 12 && choice.point == CGPoint(x:19.5,y:31.5))
        precondition(Int(choice.point.x-original.bounds.minX) == 11 && Int(choice.point.y-original.bounds.minY) == 11)
        precondition(CGPoint(x:choice.point.x*64/CGFloat(width),y:choice.point.y*48/CGFloat(height)) == CGPoint(x:9.75,y:15.75))
        firstFrame.withBGRA { pixels, stride in
            let i = sample.y*stride + sample.x*4
            let channels = [pixels[i],pixels[i+1],pixels[i+2]]
            precondition(channels == rgb && Double(channels.max()! - channels.min()!)/255 == 186.0/255)
        }
        let edge = try RTVisualRule.parse(JSONSerialization.jsonObject(with:Data(
            rule.replacingOccurrences(of:"0.35",with:"0.728").utf8)))
        let boundary = RTRegionBinding(rule:edge,source:firstFrame,anchor:nil,workspace:false)!
        guard case .found = boundary.detect(firstFrame),
              case .absent = boundary.detect(image(23,8,[44,175,229])) else { fatalError("one channel threshold") }
        let strict = try RTVisualRule.parse(["metric":"chroma","range":[0.35,1],"area":[0.5,1.0],
                                             "region":[0,0,1,1],"trigger":"once","missing":"review"])
        let strictAdapter = RTRegionBinding(rule:strict,source:firstFrame,anchor:nil,workspace:false)!.adapter(port)
        guard case .absent = strictAdapter.detect(firstFrame) else { fatalError("area filter") }
        precondition(strictAdapter.trace()?.reason == "filtered_area" && strictAdapter.trace()?.areaRejected == 1)
        let empty = RTSpatialSolver.Mask(width:1,height:1,origin:.zero,scale:1,pixels:Data([0]))
        func synthetic(_ evidence: RTSpatialEvidence) -> RTVisualTarget {
            RTVisualTarget(id:original.id,bounds:original.bounds,signature:original.signature,
                           actionKey:original.actionKey,evidence:evidence,detectedSeq:firstFrame.seq)
        }
        let unsafe = synthetic(.segmented(empty,nil,search:search))
        precondition(solve(unsafe,on:firstFrame) == nil)
        let ax = synthetic(.axBounds)
        let axPoint = solve(ax,on:firstFrame)!
        precondition(axPoint.method == .axCenter && axPoint.x == 20 && axPoint.y == 32)
        // No AX calls. Exercise the adapter contract with synthetic enumeration outcomes.
        let axFixture = RTVisualAdapter(id:"fixture",description:"button") { frame in
            switch frame.seq {
            case 20: return .found(ax)
            case 21: return .ambiguous(.init(count:2,lowerBound:false,signature:Data([2])))
            case 22: return .absent
            default: return .unobservable
            }
        }
        guard case .found = axFixture.detect(firstFrame), case .ambiguous = axFixture.detect(duplicate),
              case .absent = axFixture.detect(image(22,-1,rgb)),
              case .unobservable = axFixture.detect(image(23,-1,rgb)) else { fatalError("AX fixture states") }

        // The second component is outside the ordinary click guard, inside the proof ROI.
        precondition(firstFrame.agrees(with:duplicate,x:sample.x,y:sample.y))
        precondition(!firstFrame.exactlyMatches(duplicate,in:search))
        let slot = RTFrameSlot()
        _ = slot.offer(firstFrame)
        _ = slot.takeBurst()
        precondition(slot.currentEvidence(firstFrame,in:search))
        _ = slot.offer(duplicate)
        precondition(!slot.currentEvidence(firstFrame,in:search))
        let stable = RTFrameSlot()
        _ = stable.offer(firstFrame)
        _ = stable.takeBurst()
        for seq in 21...52 {
            _ = stable.offer(image(seq,8,rgb))
            precondition(stable.currentEvidence(firstFrame,in:search))
            _ = stable.takeBurst()
        }
        let delayed = RecordedSurface()
        delayed.holdBound = true
        var delayedEvents = [[String:Any]]()
        let pending = RTRuntime(surface:delayed,
            model:RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none),
            goal:"Review",bindRule:{ predicate,source,box in
                RTRegionBinding(rule:predicate,source:source,anchor:box,workspace:false)?.adapter(delayed)
            },emit:{ delayedEvents.append($0) },confirm:{_,_ in true})
        try await pending.start()
        delayed.showFrame(firstFrame)
        let held = await requests.next()!
        held.sendPlan(condition)
        await until { delayed.pendingDown != nil }
        delayed.showFrame(duplicate)
        delayed.pendingDown!()
        delayed.pendingDown = nil
        await until { pending.context.actions.outstanding.isEmpty }
        precondition(delayed.stale == 1 && delayed.downTimes.isEmpty)
        let attempt = delayedEvents.first { $0["kind"] as? String == "post" }!["action_id"] as! Int
        precondition(delayedEvents.contains {
            $0["kind"] as? String == "receipt" && $0["action_id"] as? Int == attempt &&
                $0["delivery"] as? String == "not_sent"
        })
        if let path = ProcessInfo.processInfo.environment["MIMI_AUDIT_FIXTURE"] {
            let audit = RTSessionAudit()
            delayedEvents.forEach { audit.record($0) }
            try audit.data().write(to:URL(fileURLWithPath:path+".stale"),options:.withoutOverwriting)
        }
        held.complete()
        pending.stop("manual")
        // Occupy the spatial slot, then invalidate the queued proof before it can run.
        let delayedSolve = RecordedSurface()
        var solveEvents = [[String:Any]]()
        let gate = DispatchSemaphore(value:0)
        var released = false
        let solveRun = RTRuntime(surface:delayedSolve,
            model:RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none),
            goal:"verify",bindRule:{ rule,source,anchor in
                RTRegionBinding(rule:rule,source:source,anchor:anchor,workspace:false)?.adapter(delayedSolve)
            },emit:{ solveEvents.append($0) },confirm:{_,_ in true})
        try await solveRun.start()
        delayedSolve.showFrame(firstFrame)
        let solveRequest = await requests.next()!
        let parkedJob = RTSpatialJob(stamp:solveRun.context.stamp,sample:firstFrame,target:original,
            epoch:0,dependency:nil,previous:nil,adapterToken:adapter.token,instanceID:1,solveID:0,solveSeq:firstFrame.seq)
        solveRun.context.vision.spatial.offer(parkedJob,compute:{ job in
            gate.wait()
            return job.compute()
        },consume:{ _,_ in released = true })
        solveRequest.sendPlan(args)
        await until { solveRun.context.vision.registry.solving != nil }
        delayedSolve.showFrame(duplicate)
        await until { solveEvents.contains { $0["kind"] as? String == "review_queued" } }
        gate.signal()
        await until { released }
        solveRequest.complete()
        let solveReview = await requests.next()!
        precondition(delayedSolve.downTimes.isEmpty && !solveEvents.contains { $0["kind"] as? String == "post" })
        solveReview.complete()
        solveRun.stop("manual")
        print("F09 invalidated pending solver without input PASS")

        // F09: hold confirmation across a second instance outside the click neighbourhood.
        let gated = RecordedSurface()
        var permission: CheckedContinuation<Bool,Never>?
        var gateLog = [[String:Any]]()
        let session = RTRuntime(surface:gated,
            model:RTModel(key:"fixture",environment:[:],configuration:config,toolsEnabled:true,effort:.none),
            goal:"verify",bindRule:{ rule,source,anchor in
                RTRegionBinding(rule:rule,source:source,anchor:anchor,workspace:false)?.adapter(gated)
            },emit:{ gateLog.append($0) },confirm:{ _,_ in await withCheckedContinuation { permission = $0 } })
        try await session.start()
        gated.showFrame(firstFrame)
        let initial = await requests.next()!
        initial.sendPlan(args)
        await until { permission != nil }
        gated.showFrame(duplicate)
        await until { gateLog.contains { $0["kind"] as? String == "review_queued" } }
        permission?.resume(returning:true)
        initial.complete()
        let reviewRequest = await requests.next()!
        precondition(gated.downTimes.isEmpty && gateLog.allSatisfy { $0["kind"] as? String != "post" })
        reviewRequest.complete()
        session.stop("manual")
        print("F09 approval invalidation outside pointer neighbourhood PASS")
        var covered = image(13,-1,rgb)
        covered.captureBounds = CGRect(x:0,y:0,width:width,height:height)
        covered.windowLayers = [(9,CGRect(x:75,y:0,width:40,height:height)),(42,covered.captureBounds)]
        let hidden = RTRegionBinding(rule:parsed,source:covered,anchor:[1,1,4,4],workspace:true)!
        guard case .unobservable = hidden.detect(covered) else { fatalError("occlusion read as absence") }
        guard case .unobservable = adapter.detect(covered) else { fatalError("rule geometry") }
        let states = [firstFrame,image(22,-1,rgb),duplicate,covered]
        checkTracking(adapter,frames:states)
        checkTracking(axFixture,frames:states)
        // Swap two halves of a patch, preserving area, contour and RGB means.
        func halves(_ flip:Bool) -> RTFrame {
            var data = Data(repeating:0,count:width*height*4)
            for y in 20..<44 { for x in 10..<34 {
                let p = (y*width+x)*4
                data[p + ((x < 22) == flip ? 2 : 0)] = 255
                data[p+3] = 255
            }}
            return RTFrame.fixture(seq:flip ? 16:15,shown:CACurrentMediaTime(),width:width,height:height,
                                   binding:binding,stride:width*4,pixels:data)
        }
        let detector = RTRegionBinding(rule:parsed,source:halves(false),anchor:nil,workspace:false)!
        let a = detector.detect(halves(false)).target!
        let b = detector.detect(halves(true)).target!
        precondition(a.actionKey != b.actionKey)
        let pair = try RTVisualRule.parse(JSONSerialization.jsonObject(with:Data(
            rule.replacingOccurrences(of:"{",with:"{\"equivalentPair\":true,").utf8)))
        let dual = image(7,10,rgb,duplicate:true)
        let result = RTRegionBinding(rule:pair,source:dual,anchor:nil,workspace:false)!.detect(dual)
        let point = solve(result.target!, on: dual, previous: RTCommand(op:"click",x:12,y:29))!
        precondition((10..<34).contains(point.x) && (20..<44).contains(point.y))
        // A concentric hole and island cannot be separated by a bisector.
        var pixels = Data(repeating:0,count:11*11), labels = pixels
        for y in 0...10 { for x in 0...10 where min(x,y,10-x,10-y) < 2 { pixels[y*11+x] = 1 } }
        pixels[60] = 1
        labels[60] = 1
        let mask = RTSpatialSolver.Mask(width:11,height:11,origin:.zero,scale:1,pixels:pixels,labels:labels)
        let center = CGPoint(x:5.5,y:5.5)
        let partition = RTSpatialSolver.Pair(a:.init(center:center,hasHole:true),b:.init(center:center,hasHole:false))
        let grid = RTSpatialSolver.Grid(screenWidth:11,windowOrigin:CGPoint(x:-0.5,y:-0.5),columns:11)!
        let solution = RTSpatialSolver.solve(mask,regions:partition,previous:nil,grid:grid)!
        precondition(solution.choices.map(\.area) == [72,1] && solution.choices[1].point == center)
        print("Unrelated change, explicit condition, occlusion, unreachable edges, texture and nested regions PASS")
        print("Fixture SSE -> predicates -> actual pixels -> S/L/Q -> recorded input: 3 posts, 1 request; ambiguity, movement, completion and equivalent-pair selection PASS")
    }

    static func main() async throws {
        coalescing()
        let binding = UUID()
        func scene(_ positions: [Int]) -> RTFrame {
            var data = Data(repeating:0,count:64*12)
            for x in positions {
                for y in 1...3 { data[64*y+4*x] = UInt8(y*40) }
            }
            var f = RTFrame.fixture(seq:1,shown:1,width:16,height:12,binding:binding,stride:64,pixels:data)
            f.captureBounds = CGRect(x:-80,y:0,width:8,height:6)
            f.windowLayers = [(42,CGRect(x:-80,y:0,width:5,height:6)),(43,CGRect(x:-75,y:0,width:3,height:6))]
            return f
        }
        let port = RecordedSurface()
        let visual = RTVisualBinding.make(source:scene([2]),box:[1,1,3,3],surface:port,window:42)!
        let moved = scene([7])
        guard case .found(let target) = visual.detect(moved),
              case .ambiguous(let matches) = visual.detect(scene([4,7])),
              case .absent = visual.detect(scene([])) else { fatalError("template states") }
        var obscured = moved
        obscured.windowLayers = []
        guard case .unobservable = visual.detect(obscured) else { fatalError("template geometry") }
        checkTracking(visual,frames:[moved,scene([]),scene([4,7]),obscured])
        let point = solve(target, on: moved)!
        precondition(matches.count == 2 && point.method == .templateCenter)
        precondition(point.x == 7 && point.y == 2 && visual.validate(moved, RTCommand(op:"click",x:point.x,y:point.y)))
        precondition(!visual.validate(scene([12]),RTCommand(op:"click",x:12,y:2)))
        fputs("Translated visual binding, duplicates, disappearance and window fence PASS\n",stderr)
        let watchdog = Task.detached {
            try await Task.sleep(for: .seconds(10))
            fatalError("transport did not dispatch while predecessor held")
        }
        defer { watchdog.cancel() }
        #if !MIMI_PIPELINE_LOOPBACK
        try await ruleFlow()
        #endif
        let marked = ProcessInfo.processInfo.environment["MIMI_TEST_MARKED"] == "1"
        let natural = ProcessInfo.processInfo.environment["MIMI_TEST_NATURAL"] == "1"
        let config = URLSessionConfiguration.ephemeral
        #if MIMI_PIPELINE_LOOPBACK
            config.connectionProxyDictionary = [:]
        #else
            config.protocolClasses = [HeldResponse.self]
        #endif
        let surface = RecordedSurface()
        let model = RTModel(
            key: "fixture", environment: [:], configuration: config, toolsEnabled: true, desktop: true)
        var rows = [[String: Any]]()
        #if !MIMI_PIPELINE_LOOPBACK
            var requests = HeldResponse.requests.stream.makeAsyncIterator()
            let visualModel = RTModel(key:"fixture",environment:[:],configuration:config,
                                      toolsEnabled:true,desktop:true,workspace:true)
            let live = RTRuntime(surface:port, model:visualModel,goal:"select icon",bindVisual:{ source, box in
                RTVisualBinding.make(source:source,box:box,surface:port,window:42)
            },emit:{ _ in },confirm:{ _,_ in true })
            try await live.start()
            port.showFrame(scene([2]))
            let response = await requests.next()!
            response.visualPlan()
            await until { port.posts == [2] }
            response.complete()
            port.callbacks[0](true,port.downTimes[0])
            await until { live.context.actions.outstanding.isEmpty }
            live.stop("manual")
            print("Workspace SSE to visual plan to recorded input PASS")
        #endif
        let session = RTRuntime(
            surface: surface, model: model, goal: "test", emit: { rows.append($0) },
            confirm: { _, _ in true })
        try await session.start()
        surface.show(1)
        #if !MIMI_PIPELINE_LOOPBACK
            let parent = await requests.next()!
            parent.click(20)
        #endif
        await until { surface.posts == [20] }
        let down = CACurrentMediaTime()
        await until { CACurrentMediaTime() > down }
        surface.show(2)
        // The only way to open either gate is to reach the second HTTP handler.
        #if !MIMI_PIPELINE_LOOPBACK
            let child = await requests.next()!
            child.click(80)
            child.complete()
        #endif
        func has(_ kind: String, _ id: Int) -> Bool {
            rows.contains { $0["kind"] as? String == kind && $0["request_id"] as? Int == id }
        }
        if !natural {
            await until { has("decision", 2) && has("network", 2) }
            precondition(has("enqueued", 2) && surface.posts == [20] && !has("decision", 1))
        }
        surface.callbacks[0](true, down)
        await until { has("receipt", 1) }
        if !natural && !marked { precondition(surface.posts == [20] && !has("promoted", 2)) }
        #if MIMI_PIPELINE_LOOPBACK
            if !natural {
                print("release-parent")
                fflush(stdout)
            }
        #else
            parent.complete()
        #endif
        await until { surface.posts == [20, 80] }
        if !natural && marked {
            precondition(has("early_grant", 2) && !has("decision", 1) && !has("reconciled", 1))
        } else if !marked {
            precondition(has("reconciled", 1))
        }
        surface.callbacks[1](true, surface.downTimes[1])
        await until { has("network", 1) && has("network", 2) && has("reconciled", 1) }
        if !natural { precondition(has("promoted", 2)) }
        await until { has("reconciled", 2) }
        session.stop("manual")
        let explicit = rows.filter { $0["kind"] as? String == "post" }
        precondition(explicit.count == 2 && explicit.allSatisfy { $0["method"] as? String == "explicit" })
        precondition(!has("turn_failed", 1) && !has("turn_failed", 2))
        if let path = ProcessInfo.processInfo.environment["MIMI_OFFLINE_TRACE"] {
            let trace = try JSONSerialization.data(withJSONObject: rows, options: .sortedKeys)
            try trace.write(to: URL(fileURLWithPath: path), options: .withoutOverwriting)
        }
        print(
            "Pipeline PASS: recorded input and transport gates verified"
        )
    }
}

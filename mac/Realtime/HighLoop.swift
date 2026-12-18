import Foundation
import QuartzCore

@available(macOS 14, *)
@MainActor final class RTActionQueue {
    var review:RTHighLoop.Batch?
    var owner, successor: RTHighLoop.Batch?
    // A sealed turn may finish its network tail after transferring the sole
    // input authority. It has no permission to emit any further commands.
    var closing: RTHighLoop.Batch?
    // Only one certified child can have effects while a sealed parent closes.
    // A correction revokes its authority, but it still owes ordered history.
    var historyOnly: RTHighLoop.Batch?
    var outstanding = [Int: RTHighLoop.Input]()
    var feedback = [Int: RTHighLoop.Input]()
    // A goal change revokes authority but does not undo physical effects.
    var unverifiedClicks = [RTHighLoop.Pixel: Double]()
    var reservation:RTHighLoop.Input?
    var local: RTPlannedAction?
    var approval: Task<Void, Never>?
    var approvalID = 0
    var confirming: RTTaskStamp?
    func revokeLocal() {
        approvalID += 1
        approval?.cancel()
        approval = nil
        local = nil
    }
}

// MainActor owns transitions, not network I/O. A turn may read ahead but only
// the current owner may post input. Physical order and receipt order differ.
@available(macOS 14, *)
@MainActor final class RTHighLoop {
    // One read-only review for a rule that has never matched. Tests drive this
    // by lowering the delay; production requires both sustained observation
    // and a minimum number of valid frames so a single slow frame cannot ask.
    static var initialBindingReviewDelay: Double = 2.0
    static var initialBindingReviewFrames = 12

    final class Turn {
        var producer: Task<RTDecision, Error>?
        var consumer: Task<Void, Never>?
        var result: RTDecision?
        func cancel() {
            consumer?.cancel()
            producer?.cancel()
        }
    }

    final class Batch {
        let request = Turn()
        var need:RTNeedKey?
        var role:RequestRole = .owner
        var actionSnapshot = 0
        let id: Int
        var revision: Int
        var earlyFrom: Int?
        var committedIntent: String?
        let source: RTFrame
        let goal: String
        let focus: @MainActor () -> Bool
        var approval: Task<Void, Never>?
        var queue = [RTCommand]()
        var cursor = 0
        // One entry for each submitted command, even when the scope is unknown.
        var windows = [UInt32?]()
        var stale = false
        var reconciled = false
        var last: Input?
        var terminal: String?
        var childAttempted = false
        var promoted = false

        init(
            _ id: Int, _ revision: Int, _ source: RTFrame, _ goal: String,
            focus: @escaping @MainActor () -> Bool
        ) {
            self.id = id
            self.revision = revision
            self.source = source
            self.goal = goal
            self.focus = focus
        }

        func cancel() {
            request.cancel()
            approval?.cancel()
        }
    }

    struct Pixel: Hashable { let x, y: Int }
    final class Input {
        var proof: RTPlannedAction?
        var policy: SemanticIntent?
        var activation: RTTriggerToken?
        var previousSubmission:Int?
        var local = false
        var targetID: String?
        var targetEpoch: Int?
        let id, request, revision: Int
        let command: RTCommand
        let source: RTFrame
        var posted: Double = 0
        var down: Double?
        var change: (Int, Double)?
        var point: Pixel { Pixel(x: command.x, y: command.y) }
        init(_ id: Int, _ request: Int, _ revision: Int, _ command: RTCommand, _ source: RTFrame) {
            self.id = id
            self.request = request
            self.revision = revision
            self.command = command
            self.source = source
        }

        func feedbackChanged(_ frame:RTFrame) -> Bool {
            if local && ["rightClick","doubleClick"].contains(command.op) {
                return frame.shown > (down ?? posted) && frame.seq > source.seq &&
                    frame.sameGeometry(as:source) && frame.changed(from:source)
            }
            return changed(frame)
        }

        func changed(_ frame: RTFrame) -> Bool {
            guard frame.shown > (down ?? posted), frame.seq > source.seq,
                frame.sameGeometry(as: source)
            else { return false }
            if ["click","rightClick","doubleClick"].contains(command.op) {
                return !source.agrees(with: frame, x: command.x, y: command.y)
            }
            return frame.changed(from: source)
        }
    }

    private let model: RTModel
    private var surface: any RTInputSurface { task.surface }
    private var confirm: (Int, Int) async -> Bool { task.authorize }
    private let emit: ([String: Any]) -> Void
    private let drain: () -> Void
    private let watch: (RTFrame?) -> Void
    private var decisionNote: String?
    private var decisionReason:Cause? = .initial
    private let current: (RTFrame) -> Bool
    private var expired: Bool { task.deadline().map { CACurrentMediaTime() >= $0 } ?? false }
    private let currentEvidence: (RTFrame, CGRect) -> Bool
    private let claim: (RTFrame) -> Bool
    private let register: (Int, Int, Int) -> Void
    private let end: (String) -> Void
    private let settled: () -> Void
    var hasPendingInput: Bool { !queue.outstanding.isEmpty }
    private let task: PersistentTaskContext
    private var queue: RTActionQueue { task.actions }
    private var stopped: Bool { task.cancelled }
    private var scheduled = false
    private var goal: String { task.goal }
    private var final: Bool { task.final }
    private var ready: Bool {
        get { task.ready }
        set { task.ready = newValue }
    }
    private var revision: Int { task.revision }
    private var frame: RTFrame? { task.vision.current }
    private var parked: RTFrame?
    private(set) var observed = 0
    private(set) var unknown = 0

    init(
        model: RTModel, task: PersistentTaskContext,
        emit: @escaping ([String: Any]) -> Void, current: @escaping (RTFrame) -> Bool,
        currentEvidence: @escaping (RTFrame, CGRect) -> Bool,
        drain: @escaping () -> Void, watch: @escaping (RTFrame?) -> Void,
        claim: @escaping (RTFrame) -> Bool,
        register: @escaping (Int, Int, Int) -> Void, settled: @escaping () -> Void,
        end: @escaping (String) -> Void
    ) {
        self.model = model
        self.task = task
        self.emit = emit
        self.drain = drain
        self.watch = watch
        self.current = current
        self.currentEvidence = currentEvidence
        self.claim = claim
        self.register = register
        self.end = end
        self.settled = settled
    }

    // Synchronous routing on the state owner. Producers keep their own
    // executor and buffering policy. A reentrant event cannot bypass the
    // revision/owner checks at admission and at the physical boundary.
    enum Event {
        case revised(compatible: Bool, ready: Bool)
        case frame(RTFrame, geometryChanged: Bool)
        case conflict(RTFrame?)
        case commands(Batch, [RTCommand])
        case response(Batch, RTDecision)
        case failure(Batch, String)
        case tracked(RTTrackingJob, RTDetection)
        case staleBeforeDown(Input)
        case solved(RTSpatialJob, RTPointResult?)
        case receipt(Input, Bool, Double, Double, String?, [String:String])
        case effect(Int)
        case cancel
    }

    func dispatch(_ input: Event) {
        switch input {
        case .receipt(let action, let ok, let down, let time, let failure, let occlusion):
            // Receipts must settle even after revocation.
            receipt(action, ok: ok, down: down, at: time, failure: failure, occlusion: occlusion)
        case .staleBeforeDown(let action): settleStale(action)
        case .cancel: stop()
        default:
            guard !stopped else { return }
            switch input {
            case .revised(let compatible, let ready):
                intent(compatible: compatible, ready: ready)
            case .frame(let sample, let changed):
                if changed { geometryChanged() }
                observe(sample)
            case .conflict(let evidence):
                if let evidence { observeFeedback(evidence) }
                invalidatePrediction()
            case .commands(let batch, let commands):
                if queue.review === batch { batch.queue += commands }
                else if owns(batch) { admit(commands, to: batch) }
            case .response(let batch, let result):
                guard owns(batch) else { return }
                guard batch.queue == result.commands else {
                    fail(batch, "invalid_stream")
                    return
                }
                batch.request.result = result
                if result.commands.first?.op != "follow_target" {
                    task.decisions.append((batch.id, batch.revision, result.commands.first?.op ?? "wait"))
                }
                var stats: [String: Any] = result.timings.filter { $0.value.isFinite }
                stats["op"] = "tools"
                log("decision", batch, stats)
                if queue.review === batch, let frame { applyReview(batch,on:frame); return }
                kick()
            case .effect(let id):
                if queue.owner?.last?.id == id { kick() }
            case .failure(let batch, let reason):
                if owns(batch) { fail(batch, reason) }
            case .tracked(let job,let result):
                tracked(job,result)
            case .solved(let job, let command):
                solved(job, command)
            case .receipt, .cancel, .staleBeforeDown: break
            }
        }
    }

    private func event(
        _ kind: String, _ request: Int, _ version: Int, _ seq: Int,
        _ fields: [String: Any] = [:]
    ) {
        var row = fields
        row["kind"] = kind
        row["task_id"] = task.id.uuidString
        if row["geometry_epoch"] == nil { row["geometry_epoch"] = task.vision.geometryEpoch }
        row["seq"] = seq
        row["intent_version"] = version
        if request > 0 { row["request_id"] = request }
        if row["demand_id"] == nil { row["demand_id"] = task.requestDemands[request] }
        if row["at"] == nil { row["at"] = CACurrentMediaTime() }
        emit(row)
    }

    private func log(_ kind: String, _ turn: Batch, _ fields: [String: Any] = [:]) {
        event(kind, turn.id, turn.revision, turn.source.seq, fields)
    }

    private func report(_ kind: String, _ input: Input, _ fields: [String: Any] = [:]) {
        var row = fields
        row["action_id"] = input.id
        row["click_basis"] = input.command.clickBasis
        row["intent_id"] = input.policy?.intentID
        row["step"] = input.policy?.step
        row["instance_id"] = input.proof?.job.instanceID
        row["solve_id"] = input.proof?.job.solveID
        row["solve_seq"] = input.proof?.job.solveSeq
        row["validated_seq"] = input.proof?.validatedSeq
        row["method"] = input.proof?.method.rawValue ?? "explicit"
        if let record = task.history[input.id] {
            row["delivery"] = record.delivery.rawValue
            row["dependency"] = record.dependency
        }
        if let record = task.history[input.id] { row["geometry_epoch"] = record.geometry }
        if input.local {
            row["local"] = true
            row["target_id"] = input.targetID
            row["target_epoch"] = input.targetEpoch
        }
        event(kind, input.request, input.revision, input.source.seq, row)
    }

    private func owns(_ turn: Batch) -> Bool {
        !stopped && (queue.owner === turn || queue.successor === turn || queue.closing === turn || queue.review === turn)
    }

    private func discardSuccessor() {
        if let child = queue.successor {
            if let need = child.need { task.pendingNeeds[need] = .parked }
            queue.successor = nil
            watch(nil)
            child.cancel()
            log("cancellation", child)
        }
    }

    func invalidatePrediction() {
        if queue.successor != nil || queue.owner?.promoted == true { task.observationVersion += 1 }
        discardSuccessor()
        if let turn = queue.owner, turn.promoted && turn.cursor == 0 {
            watch(nil)
            turn.cancel()
            log("cancellation", turn)
            queue.owner = queue.closing
            queue.closing = nil
            parked = nil
            kick()
        }
    }

    private func invalidate(keepTail: Bool = false) {
        if let review = queue.review {
            review.cancel()
            queue.review = nil
            log("cancellation",review)
        }
        task.pendingReviews.removeAll()
        for (key,state) in task.pendingNeeds {
            switch state {
            case .queued,.inFlight: task.pendingNeeds[key] = .parked
            default: break
            }
        }
        if !keepTail { queue.historyOnly = nil }
        if !keepTail, let parent = queue.closing {
            queue.closing = nil
            parent.cancel()
            log("cancellation", parent)
        }
        watch(nil)
        discardSuccessor()
        if let old = queue.owner {
            if keepTail && old.cursor > 0 && !old.reconciled && old.request.result != nil {
                queue.historyOnly = old
            }
            queue.owner = nil
            old.cancel()
            log("cancellation", old)
        }
    }

    private func intent(compatible: Bool, ready: Bool) {
        guard !stopped else { return }
        self.ready = ready
        decisionReason = .intent
        queue.revokeLocal()
        task.clearPlan()
        task.vision.registry.solution = nil
        task.vision.registry.solving = nil
        task.vision.registry.unavailable = nil
        task.vision.spatial.discardPending()
        if let frame { track(frame) }
        if compatible {
            // ASR partial -> equivalent final keeps the authority generation.
            for turn in [queue.owner,queue.successor].compactMap({$0}) {
                turn.revision = revision
                if let old = turn.need {
                    let migrated = RTNeedKey(taskID:old.taskID,revision:revision,geometry:old.geometry,
                        cause:old.cause,intentID:old.intentID,step:old.step,predecessorAction:old.predecessorAction,
                        observationVersion:old.observationVersion,evidenceVersion:old.evidenceVersion)
                    task.demandIDs[migrated] = task.demandIDs.removeValue(forKey:old)
                    task.pendingNeeds[migrated] = task.pendingNeeds.removeValue(forKey:old)
                    task.requestsByNeed[migrated] = task.requestsByNeed.removeValue(forKey:old)
                    turn.need = migrated
                }
            }
            if queue.owner?.earlyFrom == queue.closing?.id { queue.closing?.revision = revision }
        } else {
            surface.invalidatePending()
            decisionNote = nil
            invalidate(keepTail: true)
            // The session owns history. A correction revokes execution
            // authority without erasing completed turns or unresolved L1s.
            parked = nil
            retireFeedback()
        }
        kick()
    }

    private func observe(_ sample: RTFrame) {
        guard !stopped else { return }
        if task.baseline.map({ sample.changed(from:$0) }) ?? true {
            task.observationVersion += 1
            task.baseline = sample
        }
        let initial = task.vision.previous == nil
        let changed = task.vision.previous.map { sample.changed(from: $0) } ?? true
        // A transient conflict invalidates the prediction permanently, even
        // if a subsequent frame restores exactly the old pixels.
        if let child = queue.successor, sample.changed(from: child.source) { discardSuccessor() }
        if let turn = queue.owner,
            turn.promoted && turn.cursor == 0 && sample.changed(from: turn.source)
        {
            invalidatePrediction()
        }
        if changed, let prior = task.vision.previous {
            for (point, at) in Array(queue.unverifiedClicks)
            where sample.shown > at && !prior.agrees(with: sample, x: point.x, y: point.y) {
                queue.unverifiedClicks.removeValue(forKey: point)
            }
        }
        track(sample)
        let relevant = queue.owner?.last.map { $0.changed(sample) } ?? changed
        emit([
            "kind": "frame", "task_id": task.id.uuidString, "geometry_epoch": task.vision.geometryEpoch,
            "seq": sample.seq, "intent_version": revision, "shown": sample.shown,
            "received": sample.received, "width": sample.width, "height": sample.height,
            "visual_state": initial
                ? "initial" : !changed ? "unchanged" : relevant ? "changed" : "outside_target",
            "relevant": relevant, "at": CACurrentMediaTime(),
        ])
        observeFeedback(sample)
        kick()
    }

    func observeFeedback(_ sample: RTFrame) {
        for item in Array(queue.feedback.values)
        where task.history[item.id]?.geometry == task.vision.geometryEpoch && item.feedbackChanged(sample) {
            item.change = (sample.seq, sample.shown)
            resolveFeedback(item)
        }
    }

    func stop() {
        invalidate()
        queue.revokeLocal()
        task.clearPlan()
        task.baseline = nil
        parked = nil
        retireFeedback(all: true)
        for item in queue.outstanding.values {
            task.history[item.id]?.delivery = .unknown
            report("receipt_unknown", item)
        }
    }

    private func resolveFeedback(_ input: Input) {
        guard let down = input.down, let (seq, shown) = input.change, shown > down,
            queue.feedback.removeValue(forKey: input.id) != nil
        else { return }
        task.history[input.id]?.changedAt = seq
        if task.history[input.id]?.effect == .unknown { task.history[input.id]?.effect = .changed }
        observed += 1
        report(
            "feedback", input,
            [
                "level": "L3", "frame_seq": seq, "shown": shown,
                "target_changed": true, "visual_feedback_observed": true,
            ])
    }

    private func retireFeedback(all: Bool = false) {
        for input in Array(queue.feedback.values) where all || input.down != nil {
            queue.feedback.removeValue(forKey: input.id)
            unknown += 1
            report("visual_feedback_unknown", input, ["level": "L3"])
        }
    }

    // Admission never waits for final speech, physical input or another turn's
    // trailer. A cancellation fences both tasks even if a delegate replies late.
    @discardableResult private func launch(_ sample:RTFrame,need key:RTNeedKey,role:RequestRole,
                                           after parent:Batch? = nil,note:String? = nil) -> Bool {
        guard !stopped,!expired,ready,key.taskID == task.id,key.revision == revision,
              key.geometry == task.vision.geometryEpoch,current(sample),
              let demand = task.demandIDs[key] else { return false }
        guard case .queued = task.pendingNeeds[key] else {
            if task.suppressed.insert(key).inserted {
                event("request_suppressed",task.requestsByNeed[key] ?? 0,revision,sample.seq,["demand_id":demand])
            }
            return false
        }
        // Frame delivery and encoding never grant a network request. While
        // a policy owns execution, only its queued, scoped review may ask.
        if task.plan != nil || task.semantic != nil {
            guard role == .review, let node = task.node(key.step),
                  node.blockedNeed == key, node.phase == .blocked else { return false }
        }
        switch role {
        case .review: guard queue.review == nil && queue.owner == nil else { return false }
        case .successor: guard queue.successor == nil, let parent,queue.owner === parent else { return false }
        case .owner: guard queue.owner == nil || queue.owner?.reconciled == true else { return false }
        }
        task.requestID += 1
        let id = task.requestID
        let turn = Batch(id, revision, sample, goal, focus:surface.keyboardGuard())
        turn.need = key
        turn.actionSnapshot = task.actionID
        turn.role = role
        task.requestDemands[id] = demand
        task.requestsByNeed[key] = id
        task.pendingNeeds[key] = .inFlight(id)
        switch role {
        case .review: queue.review = turn
        case .successor:
            watch(sample)
            parent?.childAttempted = true
            queue.successor = turn
        case .owner:
            watch(nil)
            parked = nil
            queue.owner?.cancel()
            queue.owner = turn
            decisionReason = nil
            decisionNote = nil
        }
        register(id,sample.seq,revision)
        var fields:[String:Any] = ["demand_id":demand,"role":role.rawValue,"requested_effort":model.requestedEffort,
            "provisional":!final,"lookahead":parent != nil,"cause":role == .successor ? "lookahead" : key.cause.rawValue,
            "observation_version":key.observationVersion,"evidence_version":key.evidenceVersion]
        fields["predecessor"] = parent?.id
        fields["intent_id"] = key.intentID
        fields["step"] = key.step
        log("request_started",turn,fields)
        guard owns(turn) else { return false }
        let (stream, sink) = AsyncThrowingStream<[RTCommand], Error>.makeStream()
        let prompt = goal
        let predecessor = key.predecessorAction.flatMap { task.history[$0] }
        let lifetime = predecessor?.method == .explicit && predecessor?.operation == "click"
            ? "The preceding click was one-shot. No ongoing rule is active. Evaluate the remaining goal, including whether future instances share a reliable predicate."
            : nil
        let context = [note, lifetime, task.ledger].compactMap { $0 }.joined(separator:" ")
        let producer = Task { [model] in
            try await model.flow(
                goal: prompt, frame: sample, requestID: id, observation: context.isEmpty ? nil : context, sink: sink)
        }
        turn.request.producer = producer
        turn.request.consumer = Task { [weak self, weak turn] in
            do {
                for try await batch in stream {
                    guard let self, let turn, self.owns(turn), !Task.isCancelled else { return }
                    self.dispatch(.commands(turn, batch))
                }
                try Task.checkCancellation()
                let result = try await producer.value
                guard let self, let turn, self.owns(turn), !Task.isCancelled else { return }
                self.dispatch(.response(turn, result))
            } catch {
                guard let self, let turn, self.owns(turn), !Task.isCancelled else { return }
                if self.queue.review === turn { self.fail(turn,self.model.stopReason(error));return }
                if error is CancellationError {
                    if self.queue.closing === turn || turn.cursor > 0
                        || self.task.semantic?.request == turn.id
                    {
                        self.end("invalid_stream")
                    } else if self.queue.owner === turn && turn.earlyFrom != nil && self.queue.closing != nil
                    {
                        self.invalidatePrediction()
                    } else if self.queue.successor === turn {
                        self.discardSuccessor()
                    } else {
                        self.invalidate(keepTail: true)
                        self.parked = nil
                    }
                    self.kick()
                } else {
                    self.dispatch(.failure(turn, self.model.stopReason(error)))
                }
            }
        }
        return true
    }

    private func fail(_ turn: Batch, _ why: String) {
        log("turn_failed", turn, ["reason":why])
        if let key = turn.need { task.pendingNeeds[key] = .parked }
        if queue.review === turn {
            queue.review = nil
            if let key = turn.need, let node = task.node(key.step), node.initialReviewRequested {
                node.initialReviewRequested = false
                node.initialReviewDone = true
                node.phase = node.expects ? .expected : .target
                node.blockedNeed = nil
                log("initial_review_waiting", turn, ["intent_id":node.intentID,"step":key.step ?? -1])
            }
            turn.cancel()
            kick()
            return
        }
        if queue.closing === turn {
            end(why)
        } else if queue.successor === turn {
            discardSuccessor()
            kick()
        } else if !final {
            invalidate(keepTail: true)
            ready = false
        } else {
            end(why)
        }
    }

    private func admit(_ commands: [RTCommand], to turn: Batch) {
        guard !commands.isEmpty else { return }
        guard queue.closing !== turn, turn.queue.last?.dispatch != "independent_last" else {
            fail(turn, "invalid_stream")
            return
        }
        if (commands.contains { $0.op == "target_plan" } || turn.queue.first?.op == "target_plan") &&
            (!turn.queue.isEmpty || !commands.allSatisfy { $0.op == "target_plan" }) {
            fail(turn, "invalid_stream")
            return
        }
        if turn === queue.owner { discardSuccessor() }
        log("item_ready", turn, ["count": commands.count])
        for command in commands {
            turn.queue.append(command)
            var fields:[String:Any] = ["ordinal":turn.queue.count - 1,"op":command.op]
            fields["click_basis"] = command.clickBasis
            log("enqueued", turn, fields)
        }
        kick()
    }

    // Active and candidate workers deliver identical immutable evidence.
    private func track(_ sample:RTFrame) {
        guard let adapter = task.vision.adapter, !stopped else { return }
        let step = task.semantic?.step
        guard let node = task.node(step) else { return }
        let job = RTTrackingJob(stamp:task.stamp,sample:sample,adapter:adapter,step:step,phaseVersion:node.phaseVersion)
        task.vision.tracking.offer(job,compute:{ $0.compute() }) { [weak self] job,result in
            self?.dispatch(.tracked(job,result))
        }
    }

    private func tracked(_ work:RTTrackingJob,_ detection:RTDetection) {
        guard !stopped, work.stamp == task.stamp, let latest = frame,
              latest.sameGeometry(as:work.sample), work.adapter.token == task.vision.adapter?.token,
              work.step == task.semantic?.step, task.node(work.step)?.phaseVersion == work.phaseVersion else { return }
        consumeDetection(detection,for:work.step,on:work.sample)
        kick()
    }

    private func coverage(_ adapter:RTVisualAdapter,_ sample:RTFrame) -> CGRect {
        adapter.search ?? CGRect(x:0,y:0,width:sample.width,height:sample.height)
    }

    private func acceptOccurrence(_ node:RTNode, target:RTVisualTarget) {
        node.firstMissingAt = nil
        node.firstMissingSeq = nil
        node.initialReviewRequested = false
        node.initialReviewDone = true
        if node.instanceID == nil || node.gapAccepted {
            task.nextInstance += 1
            node.instanceID = task.nextInstance
            node.gapAccepted = false
            node.appearanceVersion = 0
            node.positionVersion = 0
        } else if let previous = node.lastTarget {
            if previous.actionKey != target.actionKey { node.appearanceVersion += 1 }
            if previous.bounds.origin != target.bounds.origin { node.positionVersion += 1 }
        }
        node.lastTarget = target
    }

    private func consumeDetection(_ result:RTDetection,for step:Int?,on sample:RTFrame) {
        guard let node = task.node(step), let latest = frame, sample.sameGeometry(as:latest),
              sample.seq >= (node.observed?.seq ?? 0), node.phase != .complete else { return }
        let active = step == nil || task.semantic?.step == step
        guard let adapter = active ? task.vision.adapter : step.flatMap({ task.candidates[$0]?.adapter }) else { return }
        let valid = adapter.observable(sample) && (result.target.map { $0.id == adapter.id && $0.detectedSeq == sample.seq } ?? true)
        let detection:RTDetection = valid ? result : .unobservable
        let changed = !detection.same(as:node.detection)
        if changed {
            node.observationVersion += 1
            node.staleFrame = nil
            node.rejectedRules.removeAll()
            if node.phase == .blocked {
                if node.initialReviewRequested, queue.review?.need != node.blockedNeed {
                    node.initialReviewRequested = false
                    node.firstMissingAt = nil
                    node.firstMissingSeq = nil
                }
                node.blockedNeed = nil
                node.phase = node.expects ? .expected : .target
            }
        }
        node.detection = detection
        node.observed = sample
        let id = node.previousAction
        if case .absent = detection, id == nil, node.lastTarget != nil {
            node.gapAccepted = true
        }
        if case .absent = detection, let id {
            node.latestGap = RTGap(seq:sample.seq,shown:sample.shown,phaseVersion:node.phaseVersion,actionID:id)
            node.acceptGap(task.history[id])
        }
        if let target = detection.target { acceptOccurrence(node,target:target) }
        if active {
            let registry = task.vision.registry
            let old = registry.epoch
            registry.update(detection,on:sample,instanceID:node.instanceID,adapterToken:adapter.token)
            if old != registry.epoch {
                queue.revokeLocal()
                task.vision.spatial.discardPending()
            }
        }
        var fields:[String:Any] = ["observation_version":node.observationVersion,"state":detection.state]
        fields["step"] = step
        fields["intent_id"] = node.intentID > 0 ? node.intentID : nil
        fields["instance_id"] = node.instanceID
        fields["phase_version"] = node.phaseVersion
        if changed, let trace = adapter.trace() {
            fields["binding_reason"] = trace.reason
            fields["binding_pixels"] = trace.pixels
            fields["binding_components"] = trace.components
            fields["binding_area_rejected"] = trace.areaRejected
            fields["binding_fill_rejected"] = trace.fillRejected
            fields["binding_aspect_rejected"] = trace.aspectRejected
            fields["binding_accepted"] = trace.accepted
        }
        let request = task.plan?.request ?? task.semantic?.request ?? task.requestID
        if changed { event("detection_changed",request,revision,sample.seq,fields) }
        event(detection.target != nil ? "tracking_ready":"target_unavailable",request,revision,sample.seq,fields)
        if let step {
            trackInitialBinding(node, step: step, detection, on: sample)
            reviewDeclaredMissing(node, step: step, detection, on: sample)
        }
        guard active, !stopped, node === task.node(step) else { return }
        if detection.target != nil { prepareSpatial() }
        else if step == nil, task.semantic != nil, sample.seq == latest.seq {
            switch detection {
            case .absent: targetLost(sample,reason:.absent,step:nil)
            case .ambiguous: targetLost(sample,reason:.ambiguous,step:nil)
            default: break
            }
        }
    }

    // A recurring or waiting node whose target has never matched is the one
    // case wait/review/advance cannot recover: the model may simply have
    // guessed a predicate that never matches. Ask one read-only review with
    // categorical diagnostics. It cannot post input, and an unchanged or
    // invalid answer returns the node to its declared wait state.
    private func trackInitialBinding(_ node:RTNode, step:Int, _ detection:RTDetection, on sample:RTFrame) {
        guard !stopped, let graph = task.plan, graph.stamp == task.stamp,
              graph.nodes.indices.contains(step), graph.nodes[step] === node,
              node.phase == .target, node.previousAction == nil, node.instanceID == nil,
              !node.initialReviewDone, !node.initialReviewRequested else { return }
        if node.staleFrame != nil { return }
        switch detection {
        case .absent, .ambiguous:
            if node.firstMissingAt == nil {
                node.firstMissingAt = sample.received
                node.firstMissingSeq = sample.seq
            }
            guard let start = node.firstMissingAt, let startSeq = node.firstMissingSeq,
                  sample.received - start >= Self.initialBindingReviewDelay,
                  sample.seq - startSeq >= Self.initialBindingReviewFrames else { return }
            let rule = node.expects ? graph.steps[step].expected : graph.steps[step].rule
            // ``review`` already queues an immediate review on the first
            // miss. ``wait``/``advance`` would otherwise wait forever.
            guard let rule, rule.missing != .review else { return }
            let cause: Cause
            if case .ambiguous = detection { cause = .ambiguous } else { cause = .missing }
            requestInitialBindingReview(node, step: step, cause: cause, on: sample)
        case .unobservable, .found:
            break
        }
    }

    private func requestInitialBindingReview(_ node:RTNode, step:Int, cause:Cause, on sample:RTFrame) {
        guard node.phase == .target, node.blockedNeed == nil, !node.initialReviewRequested else { return }
        let key = need(cause, step: step, predecessor: node.previousAction, node: node)
        node.initialReviewRequested = true
        node.phase = .blocked
        node.blockedNeed = key
        if case .queued = task.pendingNeeds[key] {
            task.pendingReviews.append(key)
            var fields:[String:Any] = ["intent_id":node.intentID,"cause":cause.rawValue,
                "role":"review","step":step,"demand_id":task.demandIDs[key] ?? 0,
                "initial_binding":true]
            fields["binding_reason"] = (task.candidates[step]?.adapter ?? task.vision.adapter)?.trace()?.reason
            event("review_queued", task.plan?.request ?? task.semantic?.request ?? task.requestID,
                  revision, sample.seq, fields)
        }
        kick()
    }

    // ``missing=review`` asks for a binding review on the first absent or
    // ambiguous observation. Trigger it from the accepted detection directly
    // so a changing title bar or unrelated ROI animation cannot indefinitely
    // suppress the review through the exact-ROI progress gate. The review is
    // read-only; no action or completion is authorized by this path.
    private func reviewDeclaredMissing(_ node:RTNode, step:Int, _ detection:RTDetection, on sample:RTFrame) {
        guard !stopped, node.phase == .target, node.blockedNeed == nil,
              let graph = task.plan, graph.stamp == task.stamp,
              graph.nodes.indices.contains(step), graph.nodes[step] === node else { return }
        if node.staleFrame != nil { return }
        let rule = node.expects ? graph.steps[step].expected : graph.steps[step].rule
        guard let rule, rule.missing == .review else { return }
        switch detection {
        case .ambiguous: reassess("Ambiguous target.", cause: .ambiguous, step: step, on: sample)
        case .absent: reassess("Missing target.", cause: .missing, step: step, on: sample)
        default: break
        }
    }

    private func targetLost(_ sample:RTFrame,reason:LossReason,step:Int?) {
        guard current(sample), sample.seq == frame?.seq else { return }
        queue.revokeLocal()
        if step == nil && reason == .absent && task.semantic?.trigger == "appearance" { return }
        if reason == .unobservable { return }
        let cause:Cause
        switch reason {
        case .absent: cause = .missing
        case .ambiguous: cause = .ambiguous
        case .noSafePoint: cause = .noSafePoint
        default: cause = .validationFailed
        }
        reassess("Target evidence requires review. Do not repeat prior inputs.",cause:cause,step:step,on:sample)
    }


    func geometryChanged() {
        guard !stopped else { return }
        surface.invalidatePending()
        queue.revokeLocal()
        task.vision.tracking.discardPending()
        task.vision.spatial.discardPending()
        task.lastClick = nil
        task.clearPlan()
        queue.unverifiedClicks.removeAll()
        invalidate()
        parked = nil
        retireFeedback(all: true)
        if let frame {
            decisionReason = .geometry
            event("plan_invalidated", task.requestID, revision, frame.seq, ["reason": "geometry"])
        }
    }

    private func prepareSpatial() {
        let r = task.vision.registry
        guard !stopped,let sample = r.analyzed,let target = r.target, let token = r.adapterToken,
              let instance = r.instanceID, r.unavailable != r.epoch else { return }
        let dependency = task.lastClick?.id
        func reusable(_ job:RTSpatialJob) -> Bool {
            job.stamp == task.stamp && job.epoch == r.epoch && job.adapterToken == token &&
            job.instanceID == instance && job.dependency == dependency
        }
        if let proof = r.solution, reusable(proof.job) {
            r.solution = proof.refreshed(sample,policy:task.semantic)
            return
        }
        if let job = r.solving, reusable(job) { return }
        task.nextSolve += 1
        let job = RTSpatialJob(stamp:task.stamp,sample:sample,target:target,epoch:r.epoch,
            dependency:dependency,previous:task.lastClick?.command,adapterToken:token,
            instanceID:instance,solveID:task.nextSolve,solveSeq:target.detectedSeq)
        r.solving = job
        task.vision.spatial.offer(job,compute:{ $0.compute() }) { [weak self] work,point in
            self?.dispatch(.solved(work,point))
        }
    }

    private func solved(_ work:RTSpatialJob,_ point:RTPointResult?) {
        let r = task.vision.registry
        guard !stopped,work.stamp == task.stamp,r.solving?.solveID == work.solveID,
              r.epoch == work.epoch, r.instanceID == work.instanceID,
              r.adapterToken == work.adapterToken,work.dependency == task.lastClick?.id,
              let sample = r.analyzed else { return }
        r.solving = nil
        var info:[String:Any] = ["solve_id":work.solveID,"solve_seq":work.solveSeq,"validated_seq":sample.seq,
            "instance_id":work.instanceID,"target_epoch":work.epoch]
        let policy = task.semantic
        info["intent_id"] = policy?.intentID
        info["step"] = policy?.step
        let request = policy?.request ?? task.requestID
        guard let point else {
            r.unavailable = r.epoch
            event("spatial_rejected",request,revision,sample.seq,info)
            if policy != nil { targetLost(sample,reason:.noSafePoint,step:policy?.step) }
            kick()
            return
        }
        info["method"] = point.method.rawValue
        let command = RTCommand(op:policy?.operation ?? "verify",x:point.x,y:point.y,callID:policy?.callID ?? "")
        r.solution = RTPlannedAction(job:work,point:point,validatedSeq:sample.seq,command:command).refreshed(sample,policy:policy)
        event("spatial_ready",request,revision,sample.seq,info)
        kick()
    }


    private func registerPlan(_ batch:Batch,on sample:RTFrame) {
        guard let first = batch.queue.first,batch.revision == revision else { return }
        if task.plan == nil && task.semantic == nil {
            batch.promoted = false
            watch(nil)
            if first.op == "follow_target" {
                guard let adapter = task.vision.adapter, adapter.id == first.text,batch.queue.count == 1,
                      let trigger = first.dispatch,["replacement","appearance"].contains(trigger) else { end("invalid_decision"); return }
                if task.follow.intentID == 0 { task.nextIntent += 1; task.follow.intentID = task.nextIntent }
                task.semantic = SemanticIntent(stamp:task.stamp,request:batch.id,targetID:first.text,callID:first.callID,
                    operation:"click",trigger:trigger,intentID:task.follow.intentID,step:nil,binding:.axTitle,
                    missing:trigger == "appearance" ? .wait : .review,description:adapter.description,phaseVersion:task.follow.phaseVersion)
                task.decisions.append((batch.id,revision,first.op))
                prepareSpatial()
                if let warm = task.vision.registry.solution {
                    log("step_bound",batch,["intent_id":task.follow.intentID,
                        "instance_id":warm.job.instanceID,"solve_id":warm.job.solveID,
                        "solve_seq":warm.job.solveSeq,"validated_seq":warm.validatedSeq,
                        "binding":"ax_title","trigger":trigger,"method":warm.method.rawValue])
                }
            } else {
                guard batch.queue.allSatisfy({ $0.callID == first.callID && $0.bindingKind != nil &&
                    ["click","doubleClick","rightClick","verify"].contains($0.dispatch ?? "") })
                else { end("invalid_decision"); return }
                let nodes = batch.queue.map { _ in task.issueNode() }
                task.plan = RTTaskPlan(stamp:task.stamp, request:batch.id,steps:batch.queue,nodes:nodes,source:batch.source)
            }
            let recurring = batch.queue.filter { $0.rule?.recurring == true || $0.op == "follow_target" }.count
            log("semantic_registered",batch,["steps":batch.queue.count,"plan_kind":first.op,"recurring_steps":recurring])
            for (i,step) in batch.queue.enumerated() {
                let trigger = step.op == "follow_target" ? step.dispatch! : step.rule?.trigger.rawValue ?? "once"
                log("step_registered",batch,["step":i,"trigger":trigger,
                    "intent_id":task.plan?.nodes[i].intentID ?? task.follow.intentID,
                    "binding":step.bindingKind?.rawValue ?? "ax_title"])
            }
        }
        guard !stopped,queue.owner === batch else { return }
        if let result = batch.request.result {
            guard reconcile(batch,result) else { return }
            queue.owner = nil
            batch.cancel()
        }
        progress(on:sample)
    }

    private func prepareCandidates(_ graph: RTTaskPlan, on sample: RTFrame) {
        for i in graph.ready where task.semantic?.step != i {
            let node = graph.nodes[i], step = graph.steps[i]
            if task.candidates[i] == nil {
                let adapter: RTVisualAdapter?
                let rule = node.expects ? step.expected : step.rule
                if let rule { adapter = task.bindRule?(rule,graph.source,step.box) }
                else if let box = step.box { adapter = task.bindVisual?(graph.source,box) }
                else { adapter = task.bind?(step.text) }
                guard let adapter else {
                    reassess("Binding unavailable.",cause:.validationFailed,step:i,on:sample)
                    continue
                }
                task.candidates[i] = RTCandidate(adapter)
            }
            guard let candidate = task.candidates[i],candidate.offered?.seq != sample.seq else { continue }
            candidate.offered = sample
            let job = RTTrackingJob(stamp:graph.stamp,sample:sample,adapter:candidate.adapter,step:i,phaseVersion:node.phaseVersion)
            candidate.work.offer(job,compute:{ $0.compute() }) { [weak self,weak candidate] work,output in
                guard let self,let candidate,self.task.candidates[i] === candidate,
                      self.task.stamp == work.stamp, self.task.plan?.nodes[i] === node,
                      node.phaseVersion == work.phaseVersion, self.task.semantic?.step != i else { return }
                candidate.result = (work.sample,output)
                self.consumeDetection(output,for:i,on:work.sample)
                self.kick()
            }
        }
    }

    private func releaseStep() {
        queue.revokeLocal()
        task.vision.registry.reset()
        task.vision.tracking.discardPending()
        task.vision.spatial.discardPending()
        task.vision.adapter = nil
        task.semantic = nil
    }

    private func completeStep(_ graph:RTTaskPlan,index:Int,sample:RTFrame,condition:String) {
        guard graph.stamp == task.stamp, current(sample), queue.outstanding.isEmpty else { return }
        let node = graph.nodes[index]
        let finish = graph.steps[index].finishOnCondition
        guard !finish || (queue.owner == nil && queue.review == nil) else { return }
        let proof = RTProof(condition:condition,frameSeq:sample.seq,actionID:graph.submitted[index],intentID:node.intentID)
        node.proof = proof
        node.phase = .complete
        node.phaseVersion += 1
        task.proofs.append(proof)
        task.plan?.completed.insert(index)
        task.candidates.removeValue(forKey:index)?.work.close()
        if task.semantic?.step == index { releaseStep() }
        event("step_verified",graph.request,revision,sample.seq,["step":index,"condition":condition,"intent_id":node.intentID])
        if finish && graph.nodes.allSatisfy({$0.proof != nil}) && graph.stamp == task.stamp && !stopped {
            task.completionSource = "observed_" + condition
            task.completionRequest = graph.request
            task.completionStep = index
            task.completionIntent = node.intentID
            end("done")
        } else { kick() }
    }

    private func independent(_ i:Int, in graph:RTTaskPlan) -> Bool {
        let adapter = task.candidates[i]?.adapter
        for j in graph.ready where j != i {
            let other = graph.nodes[j]
            let unresolved = other.phase == .blocked || other.detection?.state == "unobservable" ||
                other.detection?.state == "ambiguous"
            guard unresolved else { continue }
            // Only independently bound windows can act while a conflicting
            // scope is unresolved. An unknown scope supplies no such proof.
            guard let a = adapter?.window,let b = task.candidates[j]?.adapter.window,a != b else { return false }
        }
        return true
    }

    private func progress(on sample:RTFrame) {
        guard final, !stopped, ready else { return }
        defer { if !stopped { pumpReview(sample) } }
        guard let graph = task.plan else {
            if let policy = task.semantic, task.follow.phase != .blocked { drive(policy) }
            return
        }
        guard graph.stamp == task.stamp else { return }
        for (i,id) in graph.submitted where graph.nodes[i].phase == .awaitingReceipt {
            guard let record = task.history[id], record.delivery == .delivered, let down = record.down,
                  down > 0, sample.shown > down, sample.seq > record.seq else { continue }
            if graph.steps[i].releaseOnDelivery {
                completeStep(graph,index:i,sample:sample,condition:"delivery")
                return
            } else if graph.steps[i].expected != nil {
                graph.nodes[i].phase = .target
                reassess("Check unverified effect without replaying the action.",cause:.effectReview,step:i,on:sample)
            } else {
                // A terminal once node can omit both expected and
                // releaseOnDelivery. It has no observable proof, so do not
                // block on a read-only binding review; let the owner inspect
                // the latest complete image and report done or continue.
                graph.nodes[i].phase = .target
                graph.nodes[i].effectPending = true
            }
        }
        prepareCandidates(graph,on:sample)
        guard queue.outstanding.isEmpty, graph.posted == nil else { return }
        if let pending = graph.nodes.firstIndex(where: { $0.effectPending }),
           graph.steps.indices.allSatisfy({ $0 == pending || graph.nodes[$0].proof != nil }) {
            wholeReview("The final action was delivered without an explicit wait condition. Verify the user goal on the latest complete image; do not replay the action.", cause:.planReview, on:sample)
            return
        }
        if graph.nodes.allSatisfy({$0.proof != nil}) {
            wholeReview("All steps released. Verify the user goal on the latest complete image. A missing object alone does not establish an explicit end signal.",cause:.planReview,on:sample)
            return
        }
        var selectable = [Int]()
        for i in graph.ready {
            let node = graph.nodes[i],step = graph.steps[i]
            guard node.phase == .target || node.phase == .expected,
                  let candidate = task.candidates[i],let detection = node.detection,let source = node.observed else { continue }
            let adapter = candidate.adapter
            let search = coverage(adapter,source)
            guard source.seq == sample.seq || source.exactlyMatches(sample,in:search),
                  currentEvidence(source,search),adapter.observable(sample) else { continue }
            if let stale = node.staleFrame, stale.exactlyMatches(sample,in:search) { continue }
            if let prior = graph.submitted[i] {
                guard let record = task.history[prior], record.delivery == .delivered,
                      let down = record.down,source.shown > down,source.seq > record.seq else { continue }
            }
            let rule = node.expects ? step.expected : step.rule
            switch detection {
            case .unobservable: continue
            case .ambiguous:
                reassess("Ambiguous target.",cause:.ambiguous,step:i,on:sample)
            case .absent:
                switch rule?.missing ?? .review {
                case .review: reassess("Missing target.",cause:.missing,step:i,on:sample)
                case .advance:
                    if node.gapAccepted,graph.submitted[i] != nil {
                        completeStep(graph,index:i,sample:sample,condition:"absent")
                        return
                    }
                case .wait: break
                }
            case .found:
                if let token = node.activation(rule?.trigger.rawValue ?? "once"),
                   !node.consumed.contains(token) || node.expects {
                    selectable.append(i)
                }
            }
        }
        if let policy = task.semantic,let i = policy.step {
            guard independent(i,in:graph),graph.nodes[i].phase != .blocked,
                  graph.nodes[i].detection?.target != nil else {
                releaseStep()
                kick()
                return
            }
            if policy.operation == "verify" {
                guard let proof = task.vision.registry.solution, let adapter = task.vision.adapter,
                      currentEvidence(proof.job.sample,coverage(adapter,sample)),
                      adapter.observable(sample),current(sample) else { return }
                guard adapter.validate(sample,proof.command) else {
                    targetLost(sample,reason:.validationFailed,step:i)
                    return
                }
                completeStep(graph,index:i,sample:sample,condition:"present")
            } else { drive(policy) }
            return
        }
        guard let i = selectable.first(where:{ independent($0,in:graph) }),let candidate = task.candidates[i] else { return }
        let node = graph.nodes[i], step = graph.steps[i], adapter = candidate.adapter
        guard let detection = node.detection,let source = node.observed,
              let instance = node.instanceID,let op = node.expects ? "verify" : step.dispatch else { return }
        let rule = node.expects ? step.expected : step.rule
        task.plan?.index = i
        task.vision.adapter = adapter
        task.semantic = SemanticIntent(stamp:graph.stamp,request:graph.request,targetID:adapter.id,
            callID:step.callID,operation:op,trigger:rule?.trigger.rawValue ?? "once",intentID:node.intentID,
            step:i,binding:node.expects ? .visualRule : step.bindingKind!,missing:rule?.missing ?? .review,
            description:step.targetDescription ?? step.text,phaseVersion:node.phaseVersion)
        event("step_bound",graph.request,revision,source.seq,["step":i,"op":op,"after":graph.parents(i),
            "binding":task.semantic!.binding.rawValue,"trigger":task.semantic!.trigger,
            "instance_id":instance,"intent_id":node.intentID])
        task.vision.registry.update(detection,on:source,instanceID:instance,adapterToken:adapter.token)
        prepareSpatial()
    }

    private func need(_ cause:Cause, step:Int? = nil, predecessor:Int? = nil, node:RTNode? = nil) -> RTNeedKey {
        let key = RTNeedKey(taskID:task.id,revision:revision,geometry:task.vision.geometryEpoch,
            cause:cause == .lookahead ? .nextAction : cause,intentID:node?.intentID,step:step,
            predecessorAction:predecessor,observationVersion:node?.observationVersion ?? task.observationVersion,
            evidenceVersion:node?.evidenceVersion ?? 0)
        if task.pendingNeeds[key] == nil {
            task.nextDemand += 1
            task.demandIDs[key] = task.nextDemand
            task.pendingNeeds[key] = .queued
        }
        return key
    }

    private func reassess(_ note:String,cause:Cause,step:Int?,on sample:RTFrame) {
        guard let node = task.node(step),node.phase != .complete,node.phase != .awaitingReceipt else { return }
        let key = need(cause,step:step,predecessor:node.previousAction,node:node)
        guard node.blockedNeed != key else { return }
        node.phase = .blocked
        node.blockedNeed = key
        if let step, task.semantic?.step == step { releaseStep() }
        if step == nil { queue.revokeLocal() }
        guard case .queued = task.pendingNeeds[key] else { return }
        task.pendingReviews.append(key)
        var fields:[String:Any] = ["intent_id":node.intentID,"cause":cause.rawValue,"role":"review"]
        fields["step"] = step
        fields["demand_id"] = task.demandIDs[key]
        event("review_queued",task.plan?.request ?? task.semantic?.request ?? task.requestID,revision,sample.seq,fields)
        kick()
    }

    private func wholeReview(_ note:String,cause:Cause,on sample:RTFrame) {
        guard queue.owner == nil, queue.review == nil, queue.outstanding.isEmpty else { return }
        task.clearPlan()
        decisionNote = note
        decisionReason = cause
        parked = nil
        kick()
    }

    private func pumpReview(_ sample:RTFrame) {
        guard queue.owner == nil,queue.review == nil,!stopped,final else { return }
        while let key = task.pendingReviews.first {
            guard let node = task.node(key.step),node.blockedNeed == key,
                  node.intentID == key.intentID, node.phase == .blocked,
                  case .queued = task.pendingNeeds[key] else {
                task.pendingReviews.removeFirst()
                continue
            }
            let position = key.step.map(String.init) ?? "manual"
            let diagnostics = bindingDiagnostic(step: key.step)
            let note: String
            if node.initialReviewRequested {
                note = """
                The initial binding at step \(position) has not matched any target after sustained valid observation. Cause: \(key.cause.rawValue). Return one revised target_plan node with a corrected predicate, or stop to keep waiting. Region, trigger, missing, operation and parents stay fixed. Do not issue direct input. Runtime diagnostics: \(diagnostics)
                """
            } else {
                note = "Review only the blocked binding at step \(position). Cause: \(key.cause.rawValue). If appropriate return a single revised node preserving operation and authorization. Do not issue direct input. Runtime diagnostics: \(diagnostics)"
            }
            if launch(sample,need:key,role:.review,note:note) {
                task.pendingReviews.removeAll { $0 == key }
            }
            return
        }
    }

    private func bindingDiagnostic(step:Int?) -> String {
        let adapter = step.flatMap { task.candidates[$0]?.adapter } ?? task.vision.adapter
        return adapter?.trace()?.summary ?? "unavailable"
    }

    private func applyReview(_ batch:Batch,on sample:RTFrame) {
        guard queue.review === batch, let key = batch.need,let result = batch.request.result else { return }
        queue.review = nil
        task.pendingNeeds[key] = .parked
        guard let node = task.node(key.step) else { batch.cancel(); kick(); return }
        let wasInitial = node.initialReviewRequested
        if wasInitial {
            node.initialReviewRequested = false
            node.initialReviewDone = true
        }
        var applied = false
        func reject(_ reason: String) {
            log("review_rejected", batch, ["intent_id": node.intentID,
                "step": key.step ?? -1, "reason": reason])
        }
        defer {
            if wasInitial, !applied, node.phase == .blocked {
                // An unchanged, invalid or stopped review must not leave the
                // node blocked forever. Resume the model's declared wait.
                node.phase = node.expects ? .expected : .target
                node.blockedNeed = nil
                log("initial_review_waiting",batch,["intent_id":node.intentID,"step":key.step ?? -1])
            }
            batch.cancel(); kick()
        }
        guard node.blockedNeed == key,
              node.intentID == key.intentID,node.phase == .blocked, batch.revision == revision,
              batch.source.sameGeometry(as:sample),
              node.observationVersion == key.observationVersion,node.evidenceVersion == key.evidenceVersion,
              !stopped, !expired, current(sample) else { reject("stale"); return }
        if batch.queue.isEmpty || batch.queue.first?.op == "stop" {
            log("waiting_for_frame",batch,["reason":"stop"])
            return
        }
        if key.step == nil {
            guard batch.queue.count == 1, let c = batch.queue.first, c.op == "follow_target",
                  c.text == task.semantic?.targetID,c.dispatch == task.semantic?.trigger else { reject("shape"); return }
            guard let adapter = task.vision.adapter,currentEvidence(batch.source,coverage(adapter,batch.source)),
                  reconcile(batch,result) else { reject("evidence"); return }
            // A reviewed fixed binding remains blocked until its observed state changes.
            log("review_applied",batch,["intent_id":node.intentID])
            return
        }
        guard let i = key.step, var graph = task.plan,
              graph.nodes.indices.contains(i), graph.nodes[i] === node,
              batch.queue.count == 1, let proposed = batch.queue.first,proposed.op == "target_plan"
        else { reject("shape"); return }
        let old = graph.steps[i]
        guard proposed.dispatch == old.dispatch, proposed.bindingKind == old.bindingKind,
              proposed.rule?.trigger == old.rule?.trigger,proposed.rule?.missing == old.rule?.missing,
              proposed.releaseOnDelivery == old.releaseOnDelivery,
              proposed.finishOnCondition == old.finishOnCondition
        else { reject("shape"); return }
        // Scope, action, parents, and completion proof cannot be rewritten by
        // review. Rebuild the local binding from the revised proposal so a
        // template, AX title or previously unavailable binding can recover.
        var rebuilt: RTVisualAdapter?
        var replacementRule: RTVisualRule?
        var replacementExpected: RTVisualRule?
        var replacementBox: [Int]?
        var replacementText: String?
        if node.expects {
            guard let replacement = proposed.expected,let expected = old.expected,
                  replacement.region == expected.region,replacement.missing == expected.missing,
                  replacement != expected,!node.rejectedRules.contains(replacement)
            else { reject("rule"); return }
            replacementExpected = replacement
            rebuilt = task.bindRule?(replacement, graph.source, old.box)
        } else if old.bindingKind == .visualRule {
            guard old.expected == proposed.expected, old.box == proposed.box,
                  let replacement = proposed.rule,let rule = old.rule,
                  rule.region == replacement.region,rule != replacement,
                  !node.rejectedRules.contains(replacement)
            else { reject("rule"); return }
            replacementRule = replacement
            rebuilt = task.bindRule?(replacement, graph.source, old.box)
        } else if old.bindingKind == .template {
            guard old.expected == nil, proposed.expected == nil, proposed.rule == nil,
                  let box = proposed.box, box != old.box else { reject("rule"); return }
            replacementBox = box
            rebuilt = task.bindVisual?(graph.source, box)
        } else if old.bindingKind == .axTitle {
            guard old.expected == nil, proposed.expected == nil, proposed.rule == nil,
                  proposed.box == nil, proposed.text != old.text
            else { reject("rule"); return }
            replacementText = proposed.text
            rebuilt = task.bind?(proposed.text)
        } else {
            reject("binding"); return
        }
        guard let adapter = rebuilt else { reject("binding"); return }
        guard adapter.observable(sample),
              currentEvidence(batch.source, coverage(adapter, batch.source)) else { reject("evidence"); return }
        guard reconcile(batch,result) else { reject("reconcile"); return }
        // Commit only after reconciliation succeeds.
        if let replacementExpected, let expected = old.expected {
            node.rejectedRules.append(expected)
            graph.steps[i].expected = replacementExpected
        }
        if let replacementRule, let rule = old.rule {
            node.rejectedRules.append(rule)
            graph.steps[i].rule = replacementRule
        }
        if let replacementBox { graph.steps[i].box = replacementBox }
        if let replacementText { graph.steps[i].text = replacementText }
        node.phaseVersion += 1
        node.phase = node.expects ? .expected : .target
        node.blockedNeed = nil
        node.evidenceVersion += 1
        // The detection that triggered this review was produced by the old
        // predicate. Require a newer observation before selecting or asking
        // again; a new candidate will re-evaluate the current frame.
        if let seen = node.observed { node.staleFrame = seen }
        task.candidates.removeValue(forKey:i)?.work.close()
        task.candidates[i] = RTCandidate(adapter)
        task.plan = graph
        applied = true
        log("review_applied",batch,["intent_id":node.intentID,"step":i,
            "binding":old.bindingKind?.rawValue ?? "ax_title"])
    }


    private func authorizedNode(_ proof:RTPlannedAction,_ policy:SemanticIntent) -> RTNode? {
        let r = task.vision.registry
        let job = proof.job
        guard !stopped, !expired, ready, final, task.stamp == policy.stamp, job.stamp == task.stamp,
              task.semantic?.intentID == policy.intentID, task.semantic?.request == policy.request,
              let node = task.node(policy.step),node.intentID == policy.intentID,
              node.phaseVersion == policy.phaseVersion, node.phase != .blocked, !node.expects,
              node.instanceID == job.instanceID, job.target.id == policy.targetID,
              r.epoch == job.epoch,r.unavailable != job.epoch,r.solution?.job.solveID == job.solveID,
              task.vision.adapter?.token == job.adapterToken,job.dependency == task.lastClick?.id,
              policy.operation == proof.command.op, ["click","doubleClick","rightClick"].contains(policy.operation),
              let sample = frame, let adapter = task.vision.adapter,adapter.observable(sample),
              currentEvidence(job.sample,job.target.evidence.coverage(job.sample,bounds:job.target.bounds))
        else { return nil }
        if let i = policy.step, let graph = task.plan,!independent(i,in:graph) { return nil }
        if policy.step == nil && node.phase == .blocked { return nil }
        if let stale = node.staleFrame, stale.exactlyMatches(sample,in:coverage(adapter,sample)) { return nil }
        return node
    }

    private func eligible(_ plan:RTPlannedAction,_ policy:SemanticIntent) -> Bool {
        guard let node = authorizedNode(plan,policy), node.reserved == nil,
              let token = node.activation(policy.trigger), !node.consumed.contains(token),
              queue.outstanding.isEmpty,task.plan?.posted == nil else { return false }
        if let prior = node.previousAction, let record = task.history[prior] {
            guard record.delivery == .delivered,let down = record.down,plan.job.sample.shown > down else { return false }
        }
        let key = Pixel(x:plan.command.x,y:plan.command.y)
        guard queue.unverifiedClicks[key] == nil else { return false }
        return !queue.feedback.values.contains { $0.point == key && $0.policy?.intentID != policy.intentID }
    }

    private func stillAuthorized(inputID:Int,proof:RTPlannedAction) -> Bool {
        guard let input = queue.outstanding[inputID] ?? queue.reservation, input.id == inputID,
              let policy = input.policy, let node = authorizedNode(proof,policy),
              queue.outstanding.keys.allSatisfy({ $0 == inputID }),
              let activation = input.activation,node.reserved == activation,
              activation == node.activation(policy.trigger) else { return false }
        return true
    }

    private func drive(_ policy: SemanticIntent) {
        guard queue.confirming != task.stamp, queue.approval == nil, let plan = task.vision.registry.solution,
            eligible(plan, policy)
        else { return }
        queue.local = plan
        let token = queue.approvalID
        let command = plan.command
        queue.approval = Task { [weak self] in
            guard let self, !Task.isCancelled, token == self.queue.approvalID else { return }
            self.drain()
            guard !Task.isCancelled, token == self.queue.approvalID else { return }
            self.queue.confirming = policy.stamp
            let approved = self.eligible(plan, policy) ? await self.confirm(command.x, command.y) : nil
            if self.queue.confirming == policy.stamp { self.queue.confirming = nil }
            // A refusal belongs to the semantic instruction even when the target
            // moved during confirmation. It cannot terminate a replacement plan.
            let instructionLive = self.task.semantic?.request == policy.request &&
                self.task.semantic?.callID == policy.callID || self.task.plan?.request == policy.request
            if approved == false, self.task.stamp == policy.stamp, instructionLive, !self.stopped {
                self.end("declined")
                return
            }
            self.kick()
            self.drain()
            guard !Task.isCancelled, token == self.queue.approvalID else { return }
            self.queue.approval = nil
            self.queue.local = nil
            guard let approved,let refreshed = self.task.vision.registry.solution,
                  refreshed.job.solveID == plan.job.solveID, self.eligible(refreshed, policy) else {
                self.kick()
                return
            }
            guard approved else {
                self.end("declined")
                return
            }
            self.task.actionID += 1
            let input = Input(self.task.actionID,policy.request,self.revision,command,refreshed.job.sample)
            input.policy = policy
            input.proof = refreshed
            input.local = true
            input.targetEpoch = plan.job.epoch
            input.targetID = policy.targetID
            let coords = ["x": command.x, "y": command.y]
            self.report("authorized", input, coords)
            self.report("validated", input, coords)
            self.drain()
            guard let latest = self.task.vision.registry.solution, latest.job.solveID == plan.job.solveID,
                self.eligible(latest,policy), let current = self.frame, !Task.isCancelled
            else {
                self.kick()
                return
            }
            guard self.task.vision.adapter?.validate(current, command) == true else {
                self.targetLost(current,reason:.validationFailed,step:policy.step)
                self.kick()
                return
            }
            if self.expired {
                self.end("deadline")
                return
            }
            input.proof = latest
            self.submit(input, batch: nil, window: self.task.vision.adapter?.window, pipelined: false)
        }
    }

    // Event coalescing only. No actor call below suspends across a dependency.
    private func kick() {
        guard !scheduled, !stopped else { return }
        scheduled = true
        Task { [weak self] in
            guard let self else { return }
            self.scheduled = false
            self.drain()
            self.advance()
        }
    }

    private func advance() {
        guard !stopped, ready, let frame, !goal.isEmpty else { return }
        if expired {
            end("deadline")
            return
        }
        if let old = queue.historyOnly, queue.closing == nil, queue.outstanding.isEmpty,
            let result = old.request.result
        {
            guard reconcile(old, result) else { return }
            queue.historyOnly = nil
        }
        guard let turn = queue.owner else {
            if task.semantic != nil || task.plan != nil { progress(on:frame); return }
            if let parked, !frame.changed(from: parked) { return }
            let note = decisionNote ?? (queue.outstanding.isEmpty ? nil : "Earlier input is still unconfirmed. Do not replay it.")
            guard launch(frame,need:need(decisionReason ?? .nextAction),role:.owner,note:note) else { return }
            return
        }
        guard final else { return }
        if let parent = queue.closing {
            if let result = parent.request.result {
                guard reconcile(parent, result) else { return }
                queue.closing = nil
                parent.cancel()
                if turn.earlyFrom == parent.id { log("promoted", turn, ["predecessor": parent.id]) }
                if queue.historyOnly != nil {
                    kick()
                    return
                }
            } else if turn.earlyFrom != parent.id || independentWindow(parent: parent, child: turn) == nil {
                // Stay in tool order. A dependent action, an empty queue or
                // a changed scope waits for reconciliation, even if later
                // items might be independent.
                return
            }
        }
        if turn.goal.utf8.elementsEqual(goal.utf8) == false && turn.cursor == 0,
            !turn.queue.isEmpty, !RTRuntime.matchesVerb(turn.goal, command: turn.queue.first)
        {
            invalidate(keepTail: true)
            kick()
            return
        }
        if turn.cursor < turn.queue.count && !turn.stale {
            let command = turn.queue[turn.cursor]
            if command.op == "target_plan" || command.op == "follow_target" {
                registerPlan(turn,on:frame)
                return
            }
            if command.op == "done" || command.op == "stop" {
                turn.terminal = command.op
            } else if turn.approval == nil && canSend(command, in: turn) {
                authorize(command, in: turn)
                return
            } else {
                return
            }
        }
        guard turn.approval == nil else { return }
        if let input = turn.last, !turn.stale, turn.terminal == nil,
            !turn.childAttempted,
            (!["typeText","pressKey"].contains(input.command.op) || input.down != nil),
            input.changed(frame),
            turn.request.result == nil || !queue.outstanding.isEmpty
        {
            if !launch(
                frame,need:need(.lookahead,predecessor:input.id),role:.successor,after:turn,
                note:
                    "New observation after dispatch. The preceding action is not yet reconciled. Verify effects and do not repeat it."
            ) { return }
        }
        guard queue.outstanding.isEmpty else { return }
        if turn.request.result == nil, let child = queue.successor,
            independentWindow(parent: turn, child: child) != nil
        {
            // No in-flight input, no more actions allowed on the predecessor.
            // Keep its SSE and commit responsibilities alive without blocking
            // the child's independently verified clicks.
            queue.closing = turn
            child.earlyFrom = turn.id
            queue.owner = child
            queue.successor = nil
            child.promoted = true
            log("early_grant", child, ["predecessor": turn.id])
            kick()
            return
        }
        guard let result = turn.request.result else { return }
        // A completion decision after plan exhaustion belongs to the full
        // observation that produced it. Never commit a stale, input-free done.
        if turn.need?.cause == .planReview, turn.cursor == 0, turn.terminal == "done" {
            let full = CGRect(x:0,y:0,width:frame.width,height:frame.height)
            guard turn.actionSnapshot == task.actionID, turn.revision == revision,
                  turn.source.sameGeometry(as:frame), currentEvidence(turn.source,full) else {
                log("stale",turn)
                decisionReason = .planReview
                decisionNote = "The completion observation changed. Verify the current user goal."
                park(turn,on:turn.source)
                return
            }
        }
        guard reconcile(turn, result) else { return }
        if turn.terminal == "done" {
            task.completionRequest = turn.id
            end("done")
            return
        }
        if let child = queue.successor {
            if let input = turn.last, input.down != nil, input.changed(child.source), !turn.stale,
                turn.terminal == nil, !frame.changed(from: child.source)
            {
                queue.owner = child
                queue.successor = nil
                turn.cancel()
                child.promoted = true
                log("promoted", child, ["predecessor": turn.id])
                kick()
                return
            }
            discardSuccessor()
            task.observationVersion += 1
        }
        if turn.terminal != nil || turn.cursor == 0 {
            park(turn, on: turn.terminal == "stop" ? frame : turn.source)
            return
        }
        // Receipt and completed SSE can both precede the next visible frame.
        // Keep the reconciled turn parked on its input until causal evidence.
        if let last = turn.last, ["click","doubleClick","rightClick"].contains(last.command.op),
           !last.changed(frame), task.history[last.id]?.effect != .confirmed,
           task.history[last.id]?.effect != .rejected { return }
        guard launch(frame,need:need(.nextAction,predecessor:turn.last?.id),role:.owner) else { return }
    }

    private func park(_ turn: Batch, on sample: RTFrame) {
        turn.cancel()
        queue.owner = nil
        watch(nil)
        parked = sample
        if let key = turn.need { task.pendingNeeds[key] = .parked }
        log("waiting_for_frame", turn)
        kick()
    }

    private func reconcile(_ turn: Batch, _ result: RTDecision) -> Bool {
        if turn.reconciled { return true }
        do {
            if !result.commands.isEmpty {
                try model.commit(
                    result, completed: turn.cursor, request: turn.id, goal: turn.committedIntent ?? goal)
            }
        } catch {
            end(model.stopReason(error))
            return false
        }
        turn.reconciled = true
        if let key = turn.need { task.pendingNeeds[key] = .consumed }
        log("reconciled", turn, ["count": turn.cursor])
        return true
    }

    private func separate(_ a: RTCommand, _ b: RTCommand) -> Bool {
        abs(Double(a.x) - Double(b.x)) > 32 || abs(Double(a.y) - Double(b.y)) > 32
    }

    private func independentWindow(parent: Batch, child: Batch) -> UInt32? {
        guard surface.canPipelineClicks,
            final, !parent.stale, parent.terminal == nil, !child.stale,
            parent.revision == revision, child.revision == revision,
            queue.outstanding.values.allSatisfy({ $0.request == child.id }),
            child.cursor < child.queue.count, child.windows.count == child.cursor,
            parent.cursor == parent.queue.count, parent.windows.count == parent.cursor,
            let previous = parent.last, let down = previous.down, down > 0,
            previous.command.dispatch == "independent_last", previous.changed(child.source),
            let frame, !frame.changed(from: child.source)
        else { return nil }
        let click = child.queue[child.cursor]
        guard click.independentClick, let window = surface.clickScope(click, source: child.source),
            parent.windows.allSatisfy({ $0 == window }), child.windows.allSatisfy({ $0 == window }),
            parent.queue.allSatisfy({ $0.independentClick && separate($0, click) }),
            child.queue.prefix(child.cursor).allSatisfy({ $0.independentClick && separate($0, click) }),
            parent.focus(), child.focus()
        else { return nil }
        return window
    }

    private func canSend(_ command: RTCommand, in turn: Batch) -> Bool {
        if queue.outstanding.isEmpty { return true }
        guard surface.canPipelineClicks,
            command.op == "click"
        else { return false }
        if surface.desktop {
            guard command.independentClick, turn.focus(),
                turn.queue.prefix(turn.cursor).allSatisfy({ $0.independentClick && separate($0, command) }),
                let window = surface.clickScope(command, source: turn.source),
                turn.windows.allSatisfy({ $0 == window })
            else { return false }
        }
        return queue.outstanding.values.allSatisfy {
            $0.request == turn.id && $0.command.op == "click"
                && (!surface.desktop || $0.command.independentClick) && separate($0.command, command)
        }
    }

    private func valid(_ command: RTCommand, in turn: Batch) -> Bool {
        guard !stopped, queue.owner === turn, final, let frame else { return false }
        if let parent = queue.closing, independentWindow(parent: parent, child: turn) == nil {
            return false
        }
        if command.op == "typeText" || command.op == "pressKey" {
            return turn.focus()
        }
        if ["click","doubleClick","rightClick"].contains(command.op) && queue.unverifiedClicks[Pixel(x: command.x, y: command.y)] != nil {
            return false
        }
        if ["click","doubleClick","rightClick"].contains(command.op),
            queue.feedback.values.contains(where: {
                $0.revision == revision && ["click","doubleClick","rightClick"].contains($0.command.op) && $0.command.x == command.x
                    && $0.command.y == command.y
            })
        {
            return false
        }
        return turn.source.agrees(with: frame, x: command.x, y: command.y)
            && (command.op != "drag" || turn.source.agrees(with: frame, x: command.x2, y: command.y2))
    }

    private func authorize(_ command: RTCommand, in turn: Batch) {
        let pipelined = !queue.outstanding.isEmpty
        let scoped = queue.closing != nil || pipelined && surface.desktop
        let window = command.independentClick ? surface.clickScope(command, source: turn.source) : nil
        turn.approval = Task { [weak self, weak turn] in
            guard let self, let turn, self.queue.owner === turn, !Task.isCancelled else { return }
            self.drain()
            let stamp = self.task.stamp
            let approved = self.valid(command, in: turn) ? await self.confirm(command.x, command.y) : nil
            if approved == false, self.task.stamp == stamp, self.queue.owner === turn, !self.stopped {
                self.end("declined")
                return
            }
            guard self.queue.owner === turn, !self.stopped, !Task.isCancelled else { return }
            turn.approval = nil
            self.drain()
            guard let approved, self.valid(command, in: turn) else {
                turn.stale = true
                self.discardSuccessor()
                self.log("stale", turn)
                self.kick()
                return
            }
            guard approved else {
                self.end("declined")
                return
            }
            self.post(command, in: turn, window: window, scoped: scoped, pipelined: pipelined)
        }
    }

    private func post(
        _ command: RTCommand, in turn: Batch, window: UInt32?, scoped: Bool, pipelined: Bool
    ) {
        guard let current = frame else { return }
        task.actionID += 1
        let keyboard = command.op == "typeText" || command.op == "pressKey"
        let input = Input(
            task.actionID, turn.id, revision, command, keyboard && turn.cursor > 0 ? current : turn.source
        )
        let coords = ["x": command.x, "y": command.y]
        report("authorized", input, coords)
        report("validated", input, coords)
        guard !stopped, queue.owner === turn, !Task.isCancelled else { return }
        if scoped
            && (window == nil || !turn.focus() || !canSend(command, in: turn) || !valid(command, in: turn)
                || surface.clickScope(command, source: turn.source) != window)
        {
            log("stale", turn)
            if turn.promoted && turn.cursor == 0 {
                invalidatePrediction()
            } else {
                turn.stale = true
                kick()
            }
            return
        }
        if turn.promoted && turn.cursor == 0 && !claim(turn.source) {
            log("stale", turn)
            invalidatePrediction()
            kick()
            return
        }
        if expired {
            end("deadline")
            return
        }
        submit(input, batch: turn, window: window, pipelined: pipelined)
    }

    // The single input lane is shared by explicit tools and semantic actions.
    private func submit(_ input: Input, batch turn: Batch?, window: UInt32?, pipelined: Bool) {
        let command = input.command
        let keyboard = command.op == "typeText" || command.op == "pressKey"
        let ordinal = turn?.cursor ?? 0
        let dependency = input.local ? task.lastClick?.id : turn?.last?.id
        guard !expired,!stopped else { if expired { end("deadline") }; return }
        defer { queue.reservation = nil }
        do {
            input.posted = CACurrentMediaTime()
            if let proof = input.proof, let policy = input.policy {
                guard eligible(proof,policy),let node = task.node(policy.step),
                      let token = node.activation(policy.trigger),let adapter = task.vision.adapter else { return }
                queue.reservation = input
                input.activation = token
                input.previousSubmission = node.previousAction
                node.reserved = token
                let id = input.id
                task.pin?(id,proof.job.sample,proof.job.target.evidence.coverage(proof.job.sample,bounds:proof.job.target.bounds))
                try surface.postBound(command:command,source:proof.job.sample,clickWindow:window,
                    search:proof.job.target.evidence.coverage(proof.job.sample,bounds:proof.job.target.bounds),
                    validate:{ [weak self] latest in
                        guard let self,self.stillAuthorized(inputID:id,proof:proof),adapter.observable(latest),
                              adapter.validate(latest,command) else { return false }
                        return self.stillAuthorized(inputID:id,proof:proof)
                    },completion:{ [weak self] result in
                        let time = CACurrentMediaTime()
                        let failure = self?.surface.inputFailureStage
                        let occlusion = self?.surface.inputOcclusion ?? [:]
                        DispatchQueue.main.async {
                            switch result {
                            case .staleBeforeDown: self?.dispatch(.staleBeforeDown(input))
                            case .finished(let ok,let down): self?.dispatch(.receipt(input,ok,down,time,failure,occlusion))
                            }
                        }
                    })
            } else {
            try surface.post(
                command: command, source: input.source, clickWindow: window,
                focusGuard: keyboard ? turn?.focus : nil,
                motion: { [weak self] x, y, phase, at in
                    guard let self, !self.stopped, self.queue.owner === turn else { return }
                    self.report("motion", input, ["x": x, "y": y, "phase": phase, "at": at])
                },
                completion: { [weak self] ok, down in
                    let at = CACurrentMediaTime()
                    let failure = self?.surface.inputFailureStage
                    let occlusion = self?.surface.inputOcclusion ?? [:]
                    DispatchQueue.main.async { self?.dispatch(.receipt(input, ok, down, at, failure, occlusion)) }
                })
            }
        } catch {
            // The entry lock can reject a command before Surface starts a
            // callback. Mark the not-sent evidence so the audit still has a
            // terminal L1 record with a categorical reason.
            report("receipt", input, ["level":"L1","ok":false,"down":0.0,
                "delivery":"failed","input_failure":"entry_rejected"])
            end("post_failed")
            return
        }
        watch(nil)
        if let turn {
            if turn.committedIntent == nil { turn.committedIntent = goal }
            turn.windows.append(window)
            turn.cursor += 1
            turn.last = input
            turn.childAttempted = false
        } else if let policy = input.policy, let node = task.node(policy.step) {
            node.previousAction = input.id
            node.phase = .awaitingReceipt
            node.latestGap = nil
            node.gapAccepted = false
            if let i = policy.step {
                task.plan?.posted = input.id
                task.plan?.submitted[i] = input.id
            }
        }
        let parents = task.plan.map { graph in graph.parents(graph.index).compactMap { graph.submitted[$0] } } ?? []
        task.history[input.id] = RTActionRecord(
            id: input.id, request: input.request, revision: input.revision,
            seq: input.source.seq, target: input.targetID, targetEpoch: input.targetEpoch,
            geometry: task.vision.geometryEpoch, operation: command.op, x: command.x, y: command.y,
            dependency: task.plan == nil ? dependency : parents.last, prerequisites:parents, step: input.local ? task.plan?.index : nil)
        task.history[input.id]?.intentID = input.policy?.intentID
        task.history[input.id]?.instanceID = input.proof?.job.instanceID
        task.history[input.id]?.solveID = input.proof?.job.solveID
        task.history[input.id]?.solveSeq = input.proof?.job.solveSeq
        task.history[input.id]?.validatedSeq = input.proof?.validatedSeq
        task.history[input.id]?.method = input.proof?.method ?? .explicit
        if let graph = task.plan,let step = input.policy?.step {
            task.history[input.id]?.parentProofs = graph.parents(step).compactMap { graph.nodes[$0].proof }
        }
        queue.outstanding[input.id] = input
        if task.plan == nil { retireFeedback() }
        queue.feedback[input.id] = input
        report(
            "post", input,
            [
                "x": command.x, "y": command.y, "op": command.op,
                "independent": command.independentClick, "sealed": command.dispatch == "independent_last",
                "scope_verified": window != nil, "pipelined": pipelined, "early": queue.closing != nil,
                "x2": command.x2, "y2": command.y2, "at": input.posted, "ordinal": ordinal,
            ])
        kick()
    }

    private func settleStale(_ input:Input) {
        guard queue.outstanding.removeValue(forKey:input.id) != nil else { return }
        queue.feedback.removeValue(forKey:input.id)
        task.pin?(input.id,nil,.zero)
        task.history[input.id]?.delivery = .notSent
        if let policy = input.policy, policy.stamp == task.stamp,let node = task.node(policy.step),
           node.intentID == policy.intentID, node.previousAction == input.id {
            node.reserved = nil
            node.previousAction = input.previousSubmission
            node.latestGap = nil
            node.phase = .target
            node.staleFrame = input.proof?.job.sample
            if let i = policy.step {
                task.plan?.posted = nil
                task.plan?.submitted[i] = input.previousSubmission
                releaseStep()
            }
        }
        report("proof_stale",input,[:])
        var fields:[String:Any] = ["level":"L1","ok":false,"down":0.0]
        if let failure = surface.inputFailureStage { fields["input_failure"] = failure }
        for (key,value) in surface.inputOcclusion { fields[key] = value }
        report("receipt",input,fields)
        if stopped { settled() } else { kick() }
    }

    private func receipt(_ input: Input, ok: Bool, down: Double, at: Double,
                         failure: String? = nil, occlusion: [String:String] = [:]) {
        guard queue.outstanding.removeValue(forKey: input.id) != nil else { return }
        if input.local { task.pin?(input.id,nil,.zero) }
        let keyboard = ["typeText","pressKey"].contains(input.command.op)
        // Submission to Surface only queues work. A keyboard guard may reject
        // the first packet before a single key was posted.
        let inconsistent = !down.isFinite || down < 0 || (ok && down == 0)
        let ok = ok && !inconsistent
        let delivery:RTActionRecord.Delivery
        if inconsistent { delivery = .unknown }
        else if ok { delivery = .delivered }
        else if down > 0 { delivery = .partial }
        else { delivery = keyboard ? .notSent : .failed }
        task.history[input.id]?.delivery = delivery
        task.history[input.id]?.down = down
        if !input.local {
            model.noteReceipt(
                request: input.request, action: input.id, command: input.command, ok: ok, down: down)
        }
        var receiptFields: [String:Any] = ["level":"L1","ok":ok,"down":down,"at":at]
        if !ok {
            if keyboard { receiptFields["keyboard_failure"] = surface.keyboardFailureStage }
            if let failure { receiptFields["input_failure"] = failure }
            else if keyboard, let stage = surface.keyboardFailureStage { receiptFields["input_failure"] = stage }
            let detail = occlusion.isEmpty ? surface.inputOcclusion : occlusion
            for (key,value) in detail { receiptFields[key] = value }
            if keyboard {
                for (key,value) in surface.keyboardOcclusion { receiptFields[key] = value }
            }
        }
        report("receipt", input, receiptFields)
        guard !stopped else {
            if queue.outstanding.isEmpty { settled() }
            return
        }
        // A failed gesture that already emitted input has an unknown effect.
        // A revision cannot turn this into evidence of non-delivery.
        if !ok && down > 0 {
            end("partial_input")
            return
        }
        input.down = down
        if input.local {
            guard input.revision == revision,
                task.history[input.id]?.geometry == task.vision.geometryEpoch
            else {
                if ok { resolveFeedback(input) }
                queue.feedback.removeValue(forKey: input.id)
                kick()
                return
            }
            guard ok, down > 0 else {
                end("post_failed")
                return
            }
            guard let policy = input.policy,let node = task.node(policy.step),node.intentID == policy.intentID,
                  node.previousAction == input.id,let activation = input.activation else {
                resolveFeedback(input); kick(); return
            }
            if let previous = input.previousSubmission, let unknown = queue.feedback.removeValue(forKey:previous) {
                self.unknown += 1
                report("visual_feedback_unknown",unknown,["level":"L3"])
            }
            node.consumed.insert(activation)
            node.reserved = nil
            node.evidenceVersion += 1
            node.acceptGap(task.history[input.id])
            if node.gapAccepted, let target = node.detection?.target { acceptOccurrence(node,target:target) }
            task.lastClick = (input.id,input.command)
            resolveFeedback(input)
            if let i = policy.step, let graph = task.plan {
                task.plan?.posted = nil
                let step = graph.steps[i]
                if step.expected != nil {
                    node.expects = true
                    node.phaseVersion += 1
                    node.phase = .expected
                    node.detection = nil
                    node.observed = nil
                    node.instanceID = nil
                    node.lastTarget = nil
                    task.candidates.removeValue(forKey:i)?.work.close()
                } else if step.rule?.recurring == true {
                    node.phase = .target
                }
                releaseStep()
            } else {
                node.phase = .target
                if let sample = node.observed,let detection = node.detection,let adapter = task.vision.adapter {
                    task.vision.registry.update(detection,on:sample,instanceID:node.instanceID,adapterToken:adapter.token)
                    if sample.shown > down { prepareSpatial() }
                }
            }
            kick()
            return
        }
        if ok && ["click","doubleClick","rightClick"].contains(input.command.op), let current = frame, !input.changed(current) {
            queue.unverifiedClicks[input.point] = down
        }
        // Equivalent wording changes ASR revision IDs, not the owning request.
        guard queue.owner?.id == input.request || queue.closing?.id == input.request else {
            if !ok && queue.historyOnly?.id == input.request { queue.historyOnly = nil }
            queue.feedback.removeValue(forKey: input.id)
            kick()
            return
        }
        guard ok else {
            end("post_failed")
            return
        }
        resolveFeedback(input)
        kick()
    }
}

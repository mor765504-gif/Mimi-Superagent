import CoreGraphics
import Foundation

@available(macOS 14, *)
enum RTSpatialEvidence: Sendable {
    case segmented(RTSpatialSolver.Mask, RTSpatialSolver.Pair?, search: CGRect)
    case templateCenter(search: CGRect)
    case axBounds

    func coverage(_ frame:RTFrame, bounds:CGRect) -> CGRect {
        switch self {
        case .segmented(_,_,let search), .templateCenter(let search): return search
        case .axBounds: return bounds.integral
        }
    }
}

@available(macOS 14, *)
struct RTVisualTarget: Sendable {
    let id: String
    let bounds: CGRect
    let signature, actionKey: Data
    let evidence: RTSpatialEvidence
    let detectedSeq: Int
}

@available(macOS 14, *)
struct RTMatchSummary: Sendable, Equatable {
    let count: Int
    let lowerBound: Bool
    let signature: Data
}

@available(macOS 14, *)
enum RTDetection: Sendable {
    case absent, ambiguous(RTMatchSummary), unobservable, found(RTVisualTarget)
    var target: RTVisualTarget? {
        if case .found(let value) = self { return value }
        return nil
    }
    var state:String {
        switch self {
        case .absent: return "absent"
        case .ambiguous: return "ambiguous"
        case .unobservable: return "unobservable"
        case .found: return "found"
        }
    }
    func same(as other:Self?) -> Bool {
        switch (self,other) {
        case (.absent,.absent?),(.unobservable,.unobservable?): return true
        case (.ambiguous(let a),.ambiguous(let b)?): return a == b
        case (.found(let a),.found(let b)?):
            return a.bounds == b.bounds && a.signature == b.signature && a.actionKey == b.actionKey
        default: return false
        }
    }
}

@available(macOS 14, *)
struct RTVisualAdapter: Sendable {
    let token = UUID()
    let id: String
    let description: String
    var window: UInt32? = nil
    var search: CGRect? = nil
    var observable: @MainActor @Sendable (RTFrame) -> Bool = { _ in true }
    var validate: @MainActor @Sendable (RTFrame, RTCommand) -> Bool = { _, _ in true }
    // Optional categorical feedback from the last detection. Read only after
    // the matching detection is accepted; never used to authorize input.
    var trace: @Sendable () -> RTBindingTrace? = { nil }
    let detect: @Sendable (RTFrame) -> RTDetection
}

enum Cause:String {
    case initial, intent, geometry, lookahead, missing, ambiguous
    case nextAction = "next_action", noSafePoint = "no_safe_point"
    case effectReview = "effect_review", planReview = "plan_review"
    case validationFailed = "validation_failed"
}
enum RequestRole:String { case owner, successor, review }
enum LossReason { case absent, ambiguous, unobservable, noSafePoint, validationFailed }

struct RTNeedKey:Hashable {
    let taskID:UUID
    let revision, geometry:Int
    let cause:Cause
    let intentID,step,predecessorAction:Int?
    let observationVersion,evidenceVersion:Int
}
enum RTNeedState { case queued, inFlight(Int), consumed, parked }
struct RTProof {
    let condition:String
    let frameSeq:Int
    let actionID:Int?
    let intentID:Int
}
struct RTGap {
    let seq:Int
    let shown:Double
    let phaseVersion,actionID:Int
}
enum RTTriggerToken:Hashable {
    case once(Int), appearance(Int,Int), replacement(Int,Int,Int), relocation(Int,Int,Int,Int)
}

@available(macOS 14, *)
final class RTNode {
    enum Phase { case target, awaitingReceipt, expected, blocked, complete }
    var intentID:Int
    var phase = Phase.target
    var phaseVersion = 0
    var expects = false
    var proof:RTProof?
    var instanceID:Int?
    var appearanceVersion = 0, positionVersion = 0
    var observationVersion = 0, evidenceVersion = 0
    var detection:RTDetection?
    var observed:RTFrame?
    var lastTarget:RTVisualTarget?
    var latestGap:RTGap?
    var gapAccepted = false
    var consumed = Set<RTTriggerToken>()
    var reserved:RTTriggerToken?
    var previousAction:Int?
    var blockedNeed:RTNeedKey?
    var staleFrame:RTFrame?
    var rejectedRules = [RTVisualRule]()
    // Initial-binding recovery: a rule that has never matched gets one
    // read-only review after sustained valid observation.
    var firstMissingAt: Double?
    var firstMissingSeq: Int?
    var initialReviewRequested = false
    var initialReviewDone = false
    // A terminal once node without expected/release still needs a delivered
    // effect checked by the owner; it has no proof but must not stall.
    var effectPending = false
    init(_ id:Int) { intentID = id }

    func activation(_ trigger:String) -> RTTriggerToken? {
        guard let instanceID else { return nil }
        switch trigger {
        case "once": return .once(intentID)
        case "appearance": return .appearance(intentID,instanceID)
        case "replacement": return .replacement(intentID,instanceID,appearanceVersion)
        case "relocation": return .relocation(intentID,instanceID,appearanceVersion,positionVersion)
        default: return nil
        }
    }
    func acceptGap(_ record:RTActionRecord?) {
        guard let gap = latestGap, let record, gap.phaseVersion == phaseVersion,
              gap.actionID == record.id, record.delivery == .delivered, let down = record.down,
              down > 0, gap.seq > record.seq, gap.shown > down else { return }
        gapAccepted = true
        latestGap = nil
        evidenceVersion += 1
    }
}

/// At most one active job and the newest waiting snapshot. Consumers run on
/// MainActor, but extraction, comparisons and solving never inherit its executor.
@MainActor
final class RTLatestWork<Job: Sendable, Output: Sendable> {
    private var worker: Task<Void, Never>?
    private var pending: Job?
    private var closed = false

    func offer(
        _ job: Job, refresh: @escaping @MainActor (Job) -> Job = { $0 },
        compute: @escaping @Sendable (Job) -> Output,
        consume: @escaping @MainActor (Job, Output) -> Void
    ) {
        guard !closed else { return }
        if worker != nil {
            pending = job
            return
        }
        worker = Task { [weak self] in
            let output = await Task.detached(priority: .userInitiated) { compute(job) }.value
            guard let self, !self.closed else { return }
            self.worker = nil
            let next = self.pending
            self.pending = nil
            consume(job, output)
            if let next, self.worker == nil {
                self.offer(refresh(next), refresh: refresh, compute: compute, consume: consume)
            }
        }
    }

    func discardPending() { pending = nil }
    func close() {
        closed = true
        pending = nil
        worker?.cancel()
        worker = nil
    }
}

@available(macOS 14, *)
struct RTTaskStamp: Sendable, Equatable {
    let id: UUID
    let revision, geometry: Int
}

@available(macOS 14, *)
struct RTTaskPlan {
    let stamp: RTTaskStamp
    let request: Int
    var steps: [RTCommand]
    let nodes:[RTNode]
    let source: RTFrame
    var completed = Set<Int>()
    var submitted = [Int:Int]()
    var index = 0
    func parents(_ i: Int) -> [Int] { steps[i].after ?? (i == 0 ? [] : [i-1]) }
    var ready: [Int] {
        steps.indices.filter { i in
            nodes[i].phase != .complete && parents(i).allSatisfy { nodes[$0].proof != nil }
        }
    }
    var posted: Int?
    var step: RTCommand { steps[index] }
}

@available(macOS 14, *)
@MainActor final class RTCandidate {
    let adapter: RTVisualAdapter
    let work = RTLatestWork<RTTrackingJob, RTDetection>()
    var offered: RTFrame?
    var result: (RTFrame,RTDetection)?
    init(_ adapter: RTVisualAdapter) { self.adapter = adapter }
}

@available(macOS 14, *)
struct SemanticIntent {
    let stamp: RTTaskStamp
    let request: Int
    let targetID: String
    let callID: String
    let operation: String
    let trigger: String
    let intentID:Int
    let step:Int?
    let binding:RTBindingKind
    let missing:RTVisualRule.Missing
    let description:String
    let phaseVersion:Int
}

@available(macOS 14, *)
struct RTTrackingJob: Sendable {
    let stamp: RTTaskStamp
    let sample: RTFrame
    let adapter: RTVisualAdapter
    let step:Int?
    let phaseVersion:Int
    func compute() -> RTDetection { adapter.detect(sample) }
}

enum RTPointMethod:String, Sendable { case slq, templateCenter, axCenter, explicit }
struct RTPointResult:Sendable {
    let x,y:Int
    let method:RTPointMethod
    let side:Int?
}

@available(macOS 14, *)
struct RTSpatialJob: Sendable {
    let stamp: RTTaskStamp
    let sample: RTFrame
    let target: RTVisualTarget
    let epoch: Int
    let dependency: Int?
    let previous: RTCommand?
    let adapterToken:UUID
    let instanceID,solveID,solveSeq:Int
}

@available(macOS 14,*)
struct RTPlannedAction {
    let job:RTSpatialJob
    let point:RTPointResult
    var method:RTPointMethod { point.method }
    var validatedSeq:Int
    let command:RTCommand
}

@available(macOS 14,*)
extension RTSpatialJob {
    func compute() -> RTPointResult? {
        let bounds = target.bounds
        let p: CGPoint
        let method: RTPointMethod
        var side: Int? = nil
        switch target.evidence {
        case let .segmented(mask, pair, _):
            guard let grid = RTSpatialSolver.Grid(
                screenWidth: Double(sample.width),
                windowOrigin: CGPoint(x: -0.5, y: -0.5),
                columns: sample.width
            ) else { return nil }
            let last = previous.map { CGPoint(x: Double($0.x)+0.5, y: Double($0.y)+0.5) }
            guard let s = RTSpatialSolver.solve(mask, regions: pair, previous: last, grid: grid),
                  mask.contains(s.point) else { return nil }
            p = s.point
            side = pair == nil ? nil : s.selected
            method = .slq
        case .templateCenter:
            p = CGPoint(x: bounds.midX, y: bounds.midY)
            method = .templateCenter
        case .axBounds:
            p = CGPoint(x: bounds.midX, y: bounds.midY)
            method = .axCenter
        }
        guard p.x.isFinite, p.y.isFinite, p.x >= 0, p.y >= 0,
              p.x < CGFloat(sample.width), p.y < CGFloat(sample.height) else { return nil }
        let x = Int(p.x), y = Int(p.y)
        let center = CGPoint(x: Double(x)+0.5, y: Double(y)+0.5)
        guard bounds.contains(center) else { return nil }
        if case let .segmented(mask, _, _) = target.evidence,
           !mask.contains(center) { return nil }
        return RTPointResult(x: x, y: y, method: method, side: side)
    }
}

@available(macOS 14, *)
@MainActor final class TargetRegistry {
    private(set) var epoch = 0
    private(set) var detection: RTDetection?
    private(set) var adapterToken:UUID?
    private(set) var instanceID:Int?
    var target:RTVisualTarget? { detection?.target }
    private(set) var analyzed:RTFrame?
    var solution:RTPlannedAction?
    var solving:RTSpatialJob?
    var unavailable:Int?

    func update(_ detection:RTDetection, on frame:RTFrame, instanceID:Int?, adapterToken:UUID) {
        if !detection.same(as:self.detection) || self.adapterToken != adapterToken || self.instanceID != instanceID {
            reset()
        }
        self.adapterToken = adapterToken
        self.detection = detection
        self.instanceID = instanceID
        analyzed = frame
    }

    func reset() {
        epoch += 1
        detection = nil
        adapterToken = nil
        instanceID = nil
        analyzed = nil
        solution = nil
        solving = nil
        unavailable = nil
    }
}

@available(macOS 14, *)
struct RTEncodingPort {
    let offer: (RTFrame, @escaping @Sendable ([String:Double]) -> Void) -> Void
    let cancel: () -> Void
}

@available(macOS 14, *)
@MainActor final class PersistentVisionState {
    let registry = TargetRegistry()
    let tracking = RTLatestWork<RTTrackingJob, RTDetection>()
    let spatial = RTLatestWork<RTSpatialJob, RTPointResult?>()
    var adapter: RTVisualAdapter?
    let encoding: RTEncodingPort
    private(set) var current: RTFrame?
    private(set) var previous: RTFrame?
    private(set) var geometryEpoch = 0
    var dirty: CGRect?

    init(adapter: RTVisualAdapter?, encoding: RTEncodingPort) {
        self.adapter = adapter
        self.encoding = encoding
    }

    func accept(_ frame: RTFrame, encoded: @escaping @Sendable (Int,[String:Double]) -> Void) -> Bool {
        let moved = current.map { !frame.sameGeometry(as: $0) } ?? false
        if moved || current == nil { geometryEpoch += 1 }
        previous = moved ? nil : current
        current = frame
        if moved {
            registry.reset()
            dirty = nil
        }
        let epoch = geometryEpoch
        encoding.offer(frame) { encoded(epoch,$0) }
        return moved
    }

    func stop() {
        encoding.cancel()
        tracking.close()
        spatial.close()
        registry.reset()
        current = nil
        previous = nil
    }
}

@available(macOS 14, *)
struct RTActionRecord {
    enum Delivery: String { case queued, delivered, failed, partial, unknown, notSent = "not_sent" }
    let id, request, revision, seq: Int
    let target: String?
    let targetEpoch: Int?
    let geometry: Int
    let operation: String
    let x, y: Int
    let dependency: Int?
    var prerequisites: [Int] = []
    var step: Int?
    var intentID,instanceID,solveID,solveSeq,validatedSeq:Int?
    var method:RTPointMethod = .explicit
    var parentProofs:[RTProof] = []
    var delivery = Delivery.queued
    var down: Double?
    var changedAt: Int?
    // A pixel change is evidence only. Only an independent verifier may
    // classify the outcome as successful or failed.
    enum Effect { case unknown, changed, confirmed, rejected }
    var effect = Effect.unknown
}

/// The runtime is the only owner of task identity, authorization, revision
/// and durable input state. Histories contain metadata, never old pixel buffers.
@available(macOS 14, *)
@MainActor final class PersistentTaskContext {
    let id = UUID()
    let vision: PersistentVisionState
    let actions = RTActionQueue()
    let surface: any RTInputSurface
    let authorize: (Int, Int) async -> Bool
    let deadline: () -> Double?
    var goal: String
    var revision: Int
    var final = true
    var ready: Bool
    var started = false
    var cancelled = false
    var completionSource = "model"
    var completionRequest,completionStep,completionIntent:Int?
    var nextIntent = 0, nextInstance = 0, nextSolve = 0, nextDemand = 0
    var follow = RTNode(0)
    var suppressed = Set<RTNeedKey>()
    var requestDemands = [Int:Int]()
    var pendingNeeds = [RTNeedKey:RTNeedState]()
    var requestsByNeed = [RTNeedKey:Int]()
    var demandIDs = [RTNeedKey:Int]()
    var baseline:RTFrame?
    var observationVersion = 0
    var pendingReviews = [RTNeedKey]()
    var proofs = [RTProof]()
    func node(_ step:Int?) -> RTNode? {
        guard let step else { return follow }
        guard let plan, plan.nodes.indices.contains(step) else { return nil }
        return plan.nodes[step]
    }
    func issueNode() -> RTNode { nextIntent += 1; return RTNode(nextIntent) }
    var pin:((Int,RTFrame?,CGRect)->Void)?
    var bindRule: ((RTVisualRule,RTFrame,[Int]?) -> RTVisualAdapter?)?
    var bindVisual: ((RTFrame,[Int]) -> RTVisualAdapter?)?
    var bind: ((String) -> RTVisualAdapter?)?
    var plan: RTTaskPlan?
    var candidates = [Int:RTCandidate]()
    func resetCandidates() {
        for candidate in candidates.values { candidate.work.close() }
        candidates.removeAll()
    }
    var completed = false
    var semantic: SemanticIntent?
    func clearPlan() {
        resetCandidates()
        pendingReviews.removeAll()
        follow = RTNode(0)
        if plan != nil {
            vision.adapter = nil
            vision.tracking.discardPending()
            vision.spatial.discardPending()
            vision.registry.reset()
        }
        plan = nil
        semantic = nil
    }
    var ledger: String? {
        let local = history.values.filter { $0.target != nil }.sorted { $0.id < $1.id }
        guard !local.isEmpty || !proofs.isEmpty else { return nil }
        var rows = local.map { "#\($0.id) intent=\($0.intentID ?? -1) instance=\($0.instanceID ?? -1) request=\($0.request) revision=\($0.revision) step=\($0.step.map(String.init) ?? "-") operation=\($0.operation) delivery=\($0.delivery) effect=\($0.effect)" }
        rows += proofs.map { "intent=\($0.intentID) condition=\($0.condition) frame=\($0.frameSeq)" }
        return "Execution ledger. Changed pixels alone do not prove success. Never replay delivered actions automatically. " + rows.joined(separator:" | ")
    }
    var decisions = [(Int, Int, String)]()
    var history = [Int: RTActionRecord]()
    var lastClick: (id: Int, command: RTCommand)?
    var requestID = 0
    var actionID = 0
    var stamp: RTTaskStamp { .init(id: id, revision: revision, geometry: vision.geometryEpoch) }

    init(
        surface: any RTInputSurface, goal: String, adapter: RTVisualAdapter?,
        authorize: @escaping (Int, Int) async -> Bool, deadline: @escaping () -> Double?,
        encoding: RTEncodingPort
    ) {
        self.surface = surface
        self.authorize = authorize
        self.deadline = deadline
        self.goal = goal
        self.revision = goal.isEmpty ? 0 : 1
        self.ready = !goal.isEmpty
        self.vision = PersistentVisionState(adapter: adapter, encoding: encoding)
    }
}

@available(macOS 14,*)
extension RTPlannedAction {
    func refreshed(_ frame:RTFrame,policy:SemanticIntent?) -> Self {
        let updated = RTSpatialJob(stamp:job.stamp,sample:frame,target:job.target,epoch:job.epoch,
            dependency:job.dependency,previous:job.previous,adapterToken:job.adapterToken,
            instanceID:job.instanceID,solveID:job.solveID,solveSeq:job.solveSeq)
        return Self(job:updated,point:point,validatedSeq:frame.seq,
            command:RTCommand(op:policy?.operation ?? "verify",x:point.x,y:point.y,callID:policy?.callID ?? ""))
    }
}

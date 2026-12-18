#if MIMI_REALTIME
import Foundation

/// The model selects attributes, ranges, search scope and temporal semantics.
/// Per-row runs are retained across frames by a single adapter. Never consult
/// an application's files, test state, event counters or answers.
@available(macOS 14, *)
final class RTRegionBinding: @unchecked Sendable {
    private struct Run {
        let x, end, y: Int
        var length: Int { end-x }
    }
    private struct Component {
        var left = Int.max, right = 0, top = Int.max, bottom = 0, area = 0
        var runs = [Run]()
        var width: Int { right-left }
        var height: Int { bottom-top }
        mutating func add(_ r: Run) {
            left = min(left,r.x); right = max(right,r.end)
            top = min(top,r.y); bottom = max(bottom,r.y+1)
            area += r.length
            runs.append(r)
        }
        var center: CGPoint { CGPoint(x:Double(left)+Double(width)/2, y:Double(top)+Double(height)/2) }
        func qualifies(_ rule: RTVisualRule, in size: Int) -> Bool {
            func inside(_ v:Double,_ pair:[Double]?) -> Bool {
                guard let pair else { return true }
                return pair[0] <= v && v <= pair[1]
            }
            return inside(Double(area)/Double(size),rule.area)
                && inside(Double(area)/Double(width*height),rule.fill)
                && inside(Double(width)/Double(height),rule.aspect)
        }
        func hasHole() -> Bool {
            let w = width+2, h = height+2
            var occupied = [Bool](repeating:false,count:w*h)
            for r in runs {
                let start = (r.y-top+1)*w + r.x-left+1
                for j in start..<(start+r.length) { occupied[j] = true }
            }
            var stack = [0]
            occupied[0] = true
            while let i = stack.popLast() {
                for n in [i-w,i+w,i-1,i+1] where n >= 0 && n < occupied.count && !occupied[n] {
                    occupied[n] = true
                    stack.append(n)
                }
            }
            return occupied.contains(false)
        }
    }

    private let id = UUID().uuidString
    private let rule: RTVisualRule
    private let window: UInt32?
    private let rect: CGRect
    private let geometry: RTFrame
    private var rows = [[Run]]()
    private var cached: RTFrame?
    private var lastTrace: RTBindingTrace?
    private let lock = NSLock()

    init?(rule:RTVisualRule, source:RTFrame, anchor:[Int]?, workspace:Bool) {
        self.rule = rule
        geometry = source
        let scope: CGRect
        let frame = CGRect(x:0,y:0,width:source.width,height:source.height)
        if workspace {
            guard let a = anchor, a.count == 4, source.captureBounds.width > 0, source.captureBounds.height > 0,
                  let owner = source.windowAt(x:(a[0]+a[2])/2,y:(a[1]+a[3])/2),
                  let layer = source.windowLayers.first(where: { $0.0 == owner }) else { return nil }
            window = owner
            let sx = Double(source.width)/source.captureBounds.width
            let sy = Double(source.height)/source.captureBounds.height
            scope = CGRect(x:(layer.1.minX-source.captureBounds.minX)*sx,
                           y:(layer.1.minY-source.captureBounds.minY)*sy,
                           width:layer.1.width*sx,height:layer.1.height*sy).intersection(frame)
        } else { window = nil; scope = frame }
        guard !scope.isEmpty, !scope.isNull else { return nil }
        let b = rule.region
        rect = CGRect(x:scope.minX+b[0]*scope.width,y:scope.minY+b[1]*scope.height,
                      width:(b[2]-b[0])*scope.width,height:(b[3]-b[1])*scope.height).integral.intersection(frame)
        guard !rect.isEmpty else { return nil }
    }

    @MainActor func adapter(_ surface:any RTInputSurface) -> RTVisualAdapter {
        RTVisualAdapter(id:id, description:"visual predicate",window:window,search:rect,
            observable:{ [weak surface,window] frame in
                guard let surface else { return false }
                return window == nil || surface.observesLayers(frame)
            },
            validate:{ [weak surface,window,rect] frame, action in
                guard let surface, rect.contains(CGPoint(x:action.x,y:action.y)) else { return false }
                guard let window else { return true }
                return surface.observesLayers(frame) && frame.windowAt(x:action.x,y:action.y) == window &&
                    surface.clickScope(RTCommand(op:"click",x:action.x,y:action.y),source:frame) == window
            }, trace:{ [weak self] in self?.trace() },
            detect:{ [self] frame in detect(frame) })
    }

    func trace() -> RTBindingTrace? { lock.withLock { lastTrace } }

    private func record(_ trace: RTBindingTrace) {
        lock.withLock { lastTrace = trace }
    }

    private static func empty(_ reason: String) -> RTBindingTrace {
        .init(reason: reason, pixels: 0, components: 0, areaRejected: 0,
              fillRejected: 0, aspectRejected: 0, accepted: 0)
    }

    private func update(_ frame:RTFrame) {
        let first = Int(rect.minX), last = Int(rect.maxX)
        // Compare each scanline exactly: the generic RGB tolerance would miss
        // slow drift across a threshold if the baseline advances every frame.
        var changed = IndexSet()
        if let cached, cached.sameGeometry(as:frame) {
            frame.withBGRA { now,stride in
                cached.withBGRA { before,oldStride in
                    for y in Int(rect.minY)..<Int(rect.maxY) {
                        if memcmp(now.baseAddress!.advanced(by:y*stride+first*4),
                                  before.baseAddress!.advanced(by:y*oldStride+first*4),(last-first)*4) != 0 {
                            changed.insert(y)
                        }
                    }
                }
            }
        } else {
            rows = Array(repeating:[],count:Int(rect.height))
            changed.insert(integersIn:Int(rect.minY)..<Int(rect.maxY))
        }
        cached = frame
        guard !changed.isEmpty else { return }
        let low = rule.range[0]*255, high = rule.range[1]*255
        let rgb = (rule.reference ?? [0,0,0]).map { $0*255 }
        let metric = rule.metric
        frame.withBGRA { pixels,stride in
            for y in changed {
                var row = [Run]()
                var start: Int?
                for x in first..<last {
                    let i = y*stride+x*4
                    let r = Double(pixels[i+2]),g = Double(pixels[i+1]),b = Double(pixels[i])
                    let value: Double
                    switch metric {
                    case .chroma: value = max(r,g,b)-min(r,g,b)
                    case .luminance: value = 0.2126*r+0.7152*g+0.0722*b
                    case .rgbDistance: value = max(abs(r-rgb[0]),abs(g-rgb[1]),abs(b-rgb[2]))
                    }
                    if pixels[i+3] != 0 && low <= value && value <= high {
                        if start == nil { start = x }
                    } else if let left = start {
                        row.append(Run(x:left,end:x,y:y))
                        start = nil
                    }
                }
                if let start { row.append(Run(x:start,end:last,y:y)) }
                rows[y-Int(rect.minY)] = row
            }
        }
    }

    // Eight-connected components via a union of overlapping adjacent runs.
    // Filters are applied in a fixed order so the trace names the first
    // constraint that removed the target instead of only reporting absence.
    private func components() -> ([Component], RTBindingTrace) {
        var nodes = [Run](), parents = [Int]()
        func root(_ start:Int) -> Int {
            var i = start
            while parents[i] != i {
                parents[i] = parents[parents[i]]
                i = parents[i]
            }
            return i
        }
        var above = 0
        for row in rows {
            var j = above
            let end = nodes.count
            for r in row {
                let k = nodes.count
                nodes.append(r); parents.append(k)
                while j < end && nodes[j].end < r.x { j += 1 }
                var next = j
                while next < end && nodes[next].x <= r.end {
                    let prev = root(next)
                    parents[prev] = k
                    next += 1
                }
            }
            above = end
        }
        var groups = [Int:Component]()
        for (i,r) in nodes.enumerated() { groups[root(i),default:Component()].add(r) }
        let raw = Array(groups.values)
        let pixels = rows.reduce(0) { total, row in total + row.reduce(0) { $0 + $1.length } }
        let searchArea = Int(rect.width) * Int(rect.height)
        func inside(_ value: Double, _ pair: [Double]?) -> Bool {
            guard let pair else { return true }
            return pair[0] <= value && value <= pair[1]
        }
        var areaRejected = 0, fillRejected = 0, aspectRejected = 0
        var accepted = [Component]()
        for part in raw {
            guard inside(Double(part.area) / Double(searchArea), rule.area) else {
                areaRejected += 1
                continue
            }
            guard inside(Double(part.area) / Double(part.width * part.height), rule.fill) else {
                fillRejected += 1
                continue
            }
            guard inside(Double(part.width) / Double(part.height), rule.aspect) else {
                aspectRejected += 1
                continue
            }
            accepted.append(part)
        }
        let reason: String
        if pixels == 0 { reason = "no_pixels" }
        else if raw.isEmpty { reason = "no_components" }
        else if accepted.isEmpty {
            reason = areaRejected > 0 ? "filtered_area"
                : fillRejected > 0 ? "filtered_fill" : "filtered_aspect"
        } else { reason = "ok" }
        let trace = RTBindingTrace(reason: reason, pixels: pixels, components: raw.count,
            areaRejected: areaRejected, fillRejected: fillRejected,
            aspectRejected: aspectRejected, accepted: accepted.count)
        return (accepted.sorted { ($0.top,$0.left,$0.runs[0].x) < ($1.top,$1.left,$1.runs[0].x) }, trace)
    }

    func detect(_ frame:RTFrame) -> RTDetection {
        guard geometry.sameGeometry(as:frame), rect.maxX <= Double(frame.width), rect.maxY <= Double(frame.height)
        else {
            record(Self.empty("geometry"))
            return .unobservable
        }
        if let window {
            let area = frame.captureBounds
            let sx = area.width/Double(frame.width), sy = area.height/Double(frame.height)
            let roi = CGRect(x:area.minX+sx*rect.minX,y:area.minY+sy*rect.minY,
                             width:sx*rect.width,height:sy*rect.height)
            guard let owner = frame.windowLayers.firstIndex(where: { $0.0 == window }),
                  frame.windowLayers[owner].1.contains(roi),
                  !frame.windowLayers[..<owner].contains(where: { $0.1.intersects(roi) })
            else {
                record(Self.empty("window_layer"))
                return .unobservable
            }
        }
        let (parts, baseTrace) = lock.withLock {
            update(frame)
            let result = components()
            lastTrace = result.1
            return result
        }
        guard !parts.isEmpty else { return .absent }
        let expected = rule.equivalentPair == true ? 2 : 1
        guard parts.count == expected else {
            record(baseTrace.withReason(parts.count > expected ? "multiple" : "fewer_than_pair"))
            // Include exact run geometry and texture in deterministic scan order.
            var signature = Data()
            frame.withBGRA { pixels,stride in
                for part in parts {
                    signature.append(contentsOf:"\(part.runs.count):".utf8)
                    for run in part.runs {
                        signature.append(contentsOf:"\(run.y),\(run.x),\(run.end):".utf8)
                        let start = run.y*stride+run.x*4
                        signature.append(contentsOf:pixels[start..<(start+run.length*4)])
                    }
                }
            }
            return .ambiguous(.init(count:parts.count,lowerBound:false,signature:signature))
        }
        let x = parts.map(\.left).min()!, y = parts.map(\.top).min()!
        let w = parts.map(\.right).max()!-x, h = parts.map(\.bottom).max()!-y
        var bytes = Data(count:w*h)
        var labels = Data(count:parts.count == 2 ? w*h : 0)
        var colors = Data()
        frame.withBGRA { pixels,stride in
            for (label,part) in parts.enumerated() {
                for run in part.runs {
                    for u in run.x..<run.end {
                        bytes[(run.y-y)*w+u-x] = 1
                        let i = run.y*stride+u*4
                        if parts.count == 2 { labels[(run.y-y)*w+u-x] = UInt8(label) }
                        colors.append(pixels[i]); colors.append(pixels[i+1]); colors.append(pixels[i+2])
                    }
                }
            }
        }
        let bounds = CGRect(x:x,y:y,width:w,height:h)
        // Intrinsic appearance excludes position. Movement triggers only when requested.
        var key = Data("\(w),\(h):".utf8)
        key.append(bytes)
        key.append(colors)
        let mask = RTSpatialSolver.Mask(width:w,height:h,origin:bounds.origin,scale:1,pixels:bytes,
                                        labels:parts.count == 2 ? labels : nil)
        let triggerKey = rule.trigger == .relocation ? Data("\(x),\(y):".utf8)+key : key
        let pair: RTSpatialSolver.Pair? = parts.count == 2 ? .init(
            a:.init(center:parts[0].center,hasHole:parts[0].hasHole()),
            b:.init(center:parts[1].center,hasHole:parts[1].hasHole())) : nil
        return .found(RTVisualTarget(id:id,bounds:bounds,signature:key,actionKey:triggerKey,
            evidence:.segmented(mask,pair,search:rect),detectedSeq:frame.seq))
    }
}
#endif

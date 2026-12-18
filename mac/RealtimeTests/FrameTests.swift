// Compile with ToolCalls.swift, Surface.swift and -D MIMI_REALTIME -D MIMI_FRAME_TESTS.
import Foundation
import CoreVideo
import ImageIO

@available(macOS 14.0, *)
@main
struct FrameTests {
  static func main() throws {
    let id = UUID()
    func frame(_ seq: Int, _ rgb: UInt8 = 100, width: Int = 41, height: Int = 39,
      padding: Int = 0, binding: UUID? = nil, shown: Double? = nil,
      pixel: (Int, Int, Int, UInt8)? = nil) -> RTFrame {
      let stride = width * 4 + padding
      var data = Data(repeating: rgb, count: stride * height)
      for y in 0..<height {
        for x in 0..<width { data[y * stride + x * 4 + 3] = 255 }
      }
      if let (x, y, channel, value) = pixel { data[y * stride + x * 4 + channel] = value }
      return .fixture(seq: seq, shown: shown ?? Double(seq), width: width, height: height,
        binding: binding ?? id, stride: stride, pixels: data)
    }

    let source = frame(1)
    func allowed(_ command: RTCommand, _ newer: RTFrame? = nil) -> Bool {
      RTSurface.accepts(command, source: source, latest: newer ?? source)
    }
    for op in ["click", "rightClick", "doubleClick", "move"] {
      precondition(allowed(.init(op: op, x: 40, y: 38)))
      precondition(!allowed(.init(op: op, x: 41)))
      precondition(!allowed(.init(op: op), frame(2, binding: UUID())))
    }
    let drag = RTCommand(op: "drag", x2: 40, y2: 38)
    precondition(allowed(drag))
    precondition(!allowed(drag, frame(2, pixel: (40,38,0,200))))
    precondition(!allowed(drag, frame(2, pixel: (0,0,0,200))))
    precondition(!allowed(.init(op: "drag", x2: Int.max)))
    precondition(allowed(.init(op: "scroll", dx: -10, dy: 10)))
    precondition(allowed(.init(op: "scroll", dy: 11)))
    precondition(!allowed(.init(op: "scroll")))
    precondition(!allowed(.init(op: "scroll", dx: Int.max)))
    precondition(allowed(.init(op: "typeText", text: String(repeating: "x", count: 65537))))
    let literal = RTCommand(op: "typeText", text: "你好🙂")
    precondition(allowed(literal))
    precondition(allowed(literal, frame(2, pixel: (40,38,0,200))))
    precondition(!allowed(.init(op: "typeText", text: "x", modifiers: ["command"])))
    precondition(allowed(.init(op: "pressKey", text: "Tab", modifiers: ["shift"])))
    for key in ["Tab","Space","q","v","w"] {
      let shortcut = RTCommand(op: "pressKey", text: key, modifiers: ["command"])
      precondition(!allowed(shortcut))
      precondition(RTSurface.accepts(shortcut, source: source, latest: source, desktop: true))
    }
    precondition(!allowed(.init(op: "pressKey", text: "Up", modifiers: ["control"])))
    precondition(!allowed(.init(op: "stop")))
    let copy = source
    precondition(source.sameCapture(as: copy))
    precondition(!source.sameCapture(as: frame(1)))
    precondition(!source.sameCapture(as: frame(1, 101)))
    precondition(!frame(1, width: 1, height: 1).sameCapture(as: frame(1, width: 1, height: 1)))
    let shared = Data(repeating: 7, count: 64)
    func sharedFrame(_ seq: Int = 1, time: Double = 1, width: Int = 4, key: UUID? = nil) -> RTFrame {
      .fixture(seq: seq, shown: time, width: width, height: 4, binding: key ?? id,
        stride: 16, pixels: shared)
    }
    let original = sharedFrame()
    precondition(!original.sameCapture(as: sharedFrame(2)))
    precondition(!original.sameCapture(as: sharedFrame(time: 2)))
    precondition(!original.sameCapture(as: sharedFrame(width: 3)))
    precondition(!original.sameCapture(as: sharedFrame(key: UUID())))
    func check(_ next: RTFrame, changed: Bool, agrees: Bool, x: Int = 20, y: Int = 19,
      line: UInt = #line) {
      precondition((next.changedRegion(from: source) != nil) == changed, "region at line \(line)")
      precondition(next.changed(from: source) == changed, "full at line \(line)")
      precondition(source.agrees(with: next, x: x, y: y) == agrees, "ROI at line \(line)")
    }
    // Normalize row layout only. Padding and unaligned row starts aren't pixels.
    check(frame(2, padding: 7), changed: false, agrees: true)
    check(frame(2, 98, padding: 5), changed: false, agrees: true)
    let fullROI = CGRect(x: 0, y: 0, width: 41, height: 39)
    precondition(source.exactlyMatches(frame(2, padding: 7), in: fullROI))
    var layered = source
    layered.windowLayers = [(1, fullROI)]
    precondition(!source.exactlyMatches(layered, in: fullROI))
    for invalid in [CGRect.zero, fullROI.offsetBy(dx: 1, dy: 0),
                    CGRect(x: 0.5, y: 0, width: 1, height: 1),
                    CGRect(x: 2, y: 2, width: -1, height: 1)] {
      precondition(!source.exactlyMatches(source, in: invalid))
    }
    for channel in 0...3 {
      let far = frame(2, padding: 5, pixel: (40, 38, channel, channel == 3 ? 254 : 101))
      precondition(source.agrees(with: far, x: 10, y: 10))
      precondition(!source.exactlyMatches(far, in: fullROI))
      precondition(source.exactlyMatches(far, in: fullROI.insetBy(dx: 1, dy: 1)))
    }
    let middle = frame(2, 102)
    check(middle, changed: false, agrees: true)
    let end = frame(3, 104)
    precondition(!end.changed(from: middle) && middle.agrees(with: end, x: 20, y: 19))
    check(end, changed: true, agrees: false)
    precondition(frame(2, 255).changed(from: frame(1, 0)))
    for channel in 0...3 {
      let value: UInt8 = channel == 3 ? 254 : 103
      for x in [4, 5, 6, 7, 36] {
        check(frame(2, pixel: (x, 3, channel, value)), changed: true, agrees: false)
      }
      check(frame(2, pixel: (40, 38, channel, value)), changed: true, agrees: false, x: 40, y: 38)
    }
    check(frame(2, pixel: (16, 16, 0, 97)), changed: true, agrees: false, x: 0, y: 0)
    check(frame(2, pixel: (17, 16, 0, 97)), changed: true, agrees: true, x: 0, y: 0)
    check(frame(2, pixel: (40, 38, 1, 103)), changed: true, agrees: true)
    check(frame(1, binding: UUID()), changed: true, agrees: false)
    check(frame(2, width: 40), changed: true, agrees: false)
    check(frame(2, height: 38), changed: true, agrees: false)
    check(frame(0, shown: 2), changed: false, agrees: false)
    check(frame(2, shown: 0), changed: false, agrees: false)
    check(source, changed: false, agrees: false, x: -1)
    check(source, changed: false, agrees: false, y: 39)
    precondition(frame(2, width: 40).changedRegion(from: source) == CGRect(x: 0, y: 0, width: 40, height: 39))
    precondition(frame(2, binding: UUID()).changedRegion(from: source) == CGRect(x: 0, y: 0, width: 41, height: 39))
    let wide = frame(1, width: 131, height: 67, padding: 3)
    for x in [0, 63, 64, 130] {
      for y in [0, 31, 32, 66] {
        let next = frame(2, width: 131, height: 67, padding: 7, pixel: (x, y, 2, 0))
        precondition(next.changedRegion(from: wide) == CGRect(x: x, y: y, width: 1, height: 1))
      }
    }
    let a = frame(1, width: 131, height: 67, pixel: (5, 60, 0, 0))
    let b = frame(2, width: 131, height: 67, pixel: (128, 10, 3, 254))
    precondition(a.changedRegion(from: b) == CGRect(x: 5, y: 10, width: 124, height: 51))
    for rate in [30, 60, 120, 240] {
      let mode = try RTCaptureMode(["MIMI_RT_FPS": String(rate)])
      precondition(mode.fps == rate && !mode.adaptive && !mode.pooled && !mode.retain)
    }
    precondition((try? RTCaptureMode(["MIMI_RT_FPS": "030"])) == nil)
    precondition((try? RTCaptureMode(["MIMI_RT_BUFFER": "invalid"])) == nil)
    let mode = try RTCaptureMode(["MIMI_RT_FPS": "adaptive", "MIMI_RT_BUFFER": "pool"])
    precondition(mode.pooled && mode.fps == 0)
    precondition(!mode.deliver(frame(2, shown: 1.01), after: source))
    precondition(mode.deliver(frame(2, 103, shown: 1.01), after: source))
    precondition(mode.deliver(frame(2, shown: 1.04), after: source))

    // Real BGRA buffer with row padding, no screen or window required.
    var buffer: CVPixelBuffer?
    precondition(CVPixelBufferCreate(nil, 41, 39, kCVPixelFormatType_32BGRA,
      [kCVPixelBufferBytesPerRowAlignmentKey: 64] as CFDictionary, &buffer) == kCVReturnSuccess)
    let image = buffer!
    precondition(CVPixelBufferLockBaseAddress(image, []) == kCVReturnSuccess)
    let row = CVPixelBufferGetBytesPerRow(image)
    let base = CVPixelBufferGetBaseAddress(image)!
    let pool = RTSnapshotPool()
    func snapshot(_ index: Int) -> RTFrame {
      memset(base, Int32(index), row * 39)
      for y in 0..<39 {
        for x in 0..<41 { base.storeBytes(of: UInt8(255), toByteOffset: y * row + x * 4 + 3, as: UInt8.self) }
      }
      return .fixture(seq: index, shown: Double(index), width: 41, height: 39, binding: id,
        stride: row, pixels: pool.snapshot(base, count: row * 39))
    }
    var held = (10...16).map(snapshot)
    let retained = try held[0].cgImage()
    for (index, item) in held.enumerated() {
      precondition(!item.changed(from: frame(1, UInt8(index + 10))))
    }
    let png = try held[0].png()
    held.removeAll()
    for index in 20...50 {
      let current = snapshot(index)
      precondition(!current.changed(from: frame(1, UInt8(index))))
    }
    CVPixelBufferUnlockBaseAddress(image, [])
    precondition(retained.bytesPerRow == row && retained.width == 41 && retained.height == 39)
    precondition(retained.colorSpace?.name == CGColorSpace.sRGB)
    let bytes = retained.dataProvider!.data!
    withExtendedLifetime(bytes) {
      precondition(CFDataGetBytePtr(bytes)![38 * row + 160] == 10)
    }
    let decoded = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithData(png as CFData, nil)!, 0, nil)!
    precondition(decoded.width == 41 && decoded.height == 39)
    let pinMode = try RTCaptureMode(["MIMI_RT_BUFFER": "retain"])
    precondition(pinMode.retain && pinMode.pooled && !mode.retain)
    let secondPool = RTSnapshotPool()
    func aliases(_ data: Data, _ pointer: UnsafeMutableRawPointer) -> Bool {
      data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in raw.baseAddress == UnsafeRawPointer(pointer) }
    }
    weak var observed: CVPixelBuffer?
    func pinnedReader() -> Data {
      var other: CVPixelBuffer?
      precondition(CVPixelBufferCreate(nil, 16, 16, kCVPixelFormatType_32BGRA, nil, &other) == kCVReturnSuccess)
      observed = other
      let data = pool.capture(other!, mode: pinMode)!
      precondition(aliases(data, CVPixelBufferGetBaseAddress(other!)!))
      return data
    }
    var reader: Data? = pinnedReader()
    precondition(observed != nil)
    let fallback = secondPool.capture(image, mode: pinMode)!
    precondition(!aliases(fallback, base) && fallback.first == 50)
    withExtendedLifetime(reader) { precondition(observed != nil) }
    reader = nil
    precondition(observed == nil)
    let nextPin = secondPool.capture(image, mode: pinMode)!
    precondition(aliases(nextPin, CVPixelBufferGetBaseAddress(image)!))
    precondition(fallback.first == 50)
    let area = CGRect(x:10,y:10,width:120,height:90)
    func windowRow(_ id:UInt32,_ owner:Int32,_ bounds:CGRect,_ alpha:Double) -> [String:Any] {
      [kCGWindowNumber as String:id,kCGWindowOwnerPID as String:owner,
       kCGWindowBounds as String:bounds.dictionaryRepresentation,kCGWindowAlpha as String:alpha,
       kCGWindowLayer as String:0]
    }
    func failure(_ rows:[[String:Any]]) -> String? {
      RTSurface.keyboardWindowFailure(area,pid:7,id:9,rows:rows) { _,_,_ in false }
    }
    let bound = windowRow(9,7,area,1)
    let edge = CGRect(x:5,y:5,width:10,height:10)
    precondition(failure([bound]) == nil && failure([windowRow(8,5,edge,0),bound]) == nil)
    precondition(failure([windowRow(8,5,edge,1),bound]) == "window_occluded")
    precondition(failure([windowRow(9,8,area,1)]) == "window_owner")
    precondition(failure([windowRow(9,7,edge,1)]) == "window_geometry")
    precondition(failure([windowRow(9,7,area,0)]) == "window_hidden")
    precondition(failure([]) == "window_missing" && failure([[:]]) == "window_metadata")
    // Focus geometry is diagnostic only. Never skip a visible window at the edge.
    let editor = CGRect(x:20,y:30,width:96,height:60)
    let corner = CGRect(x:9,y:9,width:2,height:2)
    var observation = [String:String]()
    func check(_ overlays:[[String:Any]], _ focus:CGRect? = nil, _ target:[String:Any]? = nil) -> String? {
      observation = [:]
      return RTSurface.keyboardWindowFailure(area,pid:7,id:9,rows:overlays+[target ?? bound],
        editor:focus,observe:{ observation = $0 }) { _,_,_ in false }
    }
    let cornerWindow = windowRow(8,5,corner,1)
    let blocking = windowRow(10,6,CGRect(x:19,y:29,width:2,height:2),0.001)
    precondition(check([cornerWindow]) == "window_occluded")
    precondition(check([cornerWindow],editor) == "window_occluded")
    precondition(observation["editor_overlap"] == "outside" && observation["occlusion_area"] == "under_one_percent")
    precondition(check([cornerWindow,blocking],editor) == "window_occluded")
    precondition(check([windowRow(8,5,corner,0),blocking],editor) == "window_occluded")
    precondition(observation["editor_overlap"] == "inside" && observation["occlusion_alpha"] == "translucent")
    // Same-process auxiliary windows do not receive keyboard focus and must
    // not block typing; external opaque windows still block.
    precondition(check([windowRow(8,7,corner,1)],editor) == nil)
    precondition(check([windowRow(8,5,corner,1)],editor) == "window_occluded")
    precondition(check([cornerWindow],.zero) == "window_occluded")
    precondition(check([cornerWindow],area.offsetBy(dx:1,dy:0)) == "window_occluded")
    precondition(check([windowRow(8,5,corner,0)],editor,windowRow(9,8,area,1)) == "window_owner")
    var unknown = cornerWindow
    unknown.removeValue(forKey:kCGWindowAlpha as String)
    precondition(check([unknown],editor) == "window_occluded")
    // Mouse scope uses the same front-to-back rules, but a fully transparent
    // window must not block a click and occlusion details are exported.
    func mouse(_ rows:[[String:Any]], at point:CGPoint? = CGPoint(x:12,y:12),
               system: (Int32,Int,CGRect)->Bool = { _,_,_ in false }) -> (String?, [String:String]) {
      RTSurface.mouseWindowFailure(area, at: point, pid: 7, id: 9, rows: rows, system: system)
    }
    precondition(mouse([bound]).0 == nil)
    precondition(mouse([windowRow(8,5,edge,0), bound]).0 == nil)
    let blocked = mouse([windowRow(8,5,edge,1), bound])
    precondition(blocked.0 == "window_occluded" && blocked.1["occluder"] == "external"
      && blocked.1["occlusion_area"] == "under_one_percent")
    let sameProcess = mouse([windowRow(8,7,edge,1), bound])
    precondition(sameProcess.0 == "window_occluded" && sameProcess.1["occluder"] == "same_process")
    precondition(mouse([windowRow(8,5,edge,1), bound], system: { _,_,_ in true }).0 == nil)
    precondition(mouse([windowRow(9,8,area,1)]).0 == "window_owner")
    precondition(mouse([windowRow(9,7,edge,1)]).0 == "window_geometry")
    precondition(mouse([windowRow(9,7,area,0)]).0 == "window_hidden")
    precondition(mouse([]).0 == "window_missing" && mouse([[:]]).0 == "window_metadata")
    precondition(mouse([windowRow(8,5,edge,1), bound], at: nil).0 == nil)
    print("FrameTests PASS")
  }
}

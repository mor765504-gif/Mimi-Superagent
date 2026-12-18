#if MIMI_REALTIME
import Foundation
import AppKit
import ScreenCaptureKit
import CoreGraphics
import QuartzCore
import ImageIO

@available(macOS 14.0, *)
fileprivate enum SurfaceError: Error {
  case configuration, target, captureAccess, postAccess, monitor, inactive, invalidClick, encoding
}

@available(macOS 14.0, *)
struct RTCaptureMode {
  let fps: Int32
  let adaptive: Bool
  let pooled: Bool
  let retain: Bool

  init(_ env: [String: String]) throws {
    let rate = env["MIMI_RT_FPS"] ?? "native"
    let buffer = env["MIMI_RT_BUFFER"] ?? "copy"
    guard ["copy", "pool", "retain"].contains(buffer) else { throw SurfaceError.configuration }
    if rate == "native" || rate == "adaptive" { fps = 0 }
    else if let n = Int32(rate), n > 0, String(n) == rate { fps = n }
    else { throw SurfaceError.configuration }
    adaptive = rate == "adaptive"
    retain = buffer == "retain"
    pooled = buffer == "pool" || retain
  }

  func deliver(_ frame: RTFrame, after previous: RTFrame?) -> Bool {
    guard adaptive, let previous else { return true }
    return frame.shown - previous.shown >= 1.0 / 30 || frame.changed(from: previous)
  }
}

// Only owned memory enters the pool. Data and its image providers retain each
// slot until the last reader releases it, possibly on a different queue.
@available(macOS 14.0, *)
final class RTSnapshotPool: @unchecked Sendable {
  private let lock = NSLock()
  private var idle: [UnsafeMutableRawPointer] = []
  private var size = 0
  private var allocated = 0

  deinit { for pointer in idle { pointer.deallocate() } }

  // Shared across surfaces, including readers surviving a stream restart.
  private static let pin = DispatchSemaphore(value: 1)

  func capture(_ image: CVPixelBuffer, mode: RTCaptureMode) -> Data? {
    let height = CVPixelBufferGetHeight(image), stride = CVPixelBufferGetBytesPerRow(image)
    guard height > 0, stride > 0, stride <= Int.max / height,
      CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_32BGRA,
      CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { return nil }
    var transferred = false
    defer {
      if !transferred { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
    }
    guard let base = CVPixelBufferGetBaseAddress(image) else { return nil }
    let count = stride * height
    if mode.retain && Self.pin.wait(timeout: .now()) == .success {
      transferred = true
      // Strong capture keeps the backing store alive until the last Data reader.
      return Data(bytesNoCopy: base, count: count, deallocator: .custom { [image] _, _ in
        CVPixelBufferUnlockBaseAddress(image, .readOnly)
        RTSnapshotPool.pin.signal()
      })
    }
    return mode.pooled ? snapshot(base, count: count) : Data(bytes: base, count: count)
  }

  func snapshot(_ source: UnsafeRawPointer, count: Int) -> Data {
    let slot: UnsafeMutableRawPointer? = lock.withLock {
      if size != count {
        allocated -= idle.count
        for pointer in idle { pointer.deallocate() }
        idle.removeAll()
        size = count
      }
      if let pointer = idle.popLast() { return pointer }
      guard allocated < 4 else { return nil }
      allocated += 1
      return .allocate(byteCount: count, alignment: 64)
    }
    // Never wait on a reader while holding a stream buffer.
    guard let slot else { return Data(bytes: source, count: count) }
    slot.copyMemory(from: source, byteCount: count)
    return Data(bytesNoCopy: slot, count: count, deallocator: .custom { [self] pointer, length in
      lock.withLock {
        if size == length { idle.append(pointer) }
        else { allocated -= 1; pointer.deallocate() }
      }
    })
  }
}

/// One color space for capture bytes, image encoding and pixel predicates.
/// Display-native capture would silently shift an sRGB reference (for
/// example pure green) depending on the user's monitor profile.
@available(macOS 14.0, *)
enum RTVisualColor {
  static let space: CGColorSpace = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
}

@available(macOS 14.0, *)
struct RTFrame: @unchecked Sendable {
  let seq: Int
  let shown: Double
  let received: Double
  let width: Int
  let height: Int
  fileprivate let binding: UUID
  fileprivate let stride: Int
  fileprivate let pixels: Data
  var captureBounds: CGRect = .null
  var windowLayers = [(UInt32,CGRect)]()
  func windowAt(x: Int,y: Int) -> UInt32? {
    let p = CGPoint(x:captureBounds.minX+(Double(x)+0.5)*captureBounds.width/Double(width),
                    y:captureBounds.minY+(Double(y)+0.5)*captureBounds.height/Double(height))
    return windowLayers.first { $0.1.contains(p) }?.0
  }
  var displayBounds: CGRect = .null
  func sameGeometry(as other: RTFrame) -> Bool {
    binding == other.binding && width == other.width && height == other.height &&
      captureBounds == other.captureBounds && displayBounds == other.displayBounds &&
      windowLayers.elementsEqual(other.windowLayers, by: { $0.0 == $1.0 && $0.1 == $1.1 })
  }

  #if MIMI_FRAME_TESTS
  static func fixture(seq: Int, shown: Double, width: Int, height: Int,
    binding: UUID, stride: Int, pixels: Data) -> Self {
    precondition(width > 0 && height > 0 && stride >= width * 4 && pixels.count == stride * height)
    return Self(seq: seq, shown: shown, received: shown, width: width, height: height,
      binding: binding, stride: stride, pixels: pixels)
  }
  #endif

  func exactlyMatches(_ other: RTFrame, in roi: CGRect) -> Bool {
    guard sameGeometry(as: other),
      let x = Int(exactly: roi.origin.x), let y = Int(exactly: roi.origin.y),
      let w = Int(exactly: roi.size.width), let h = Int(exactly: roi.size.height),
      x >= 0, y >= 0, w > 0, h > 0, w <= width - x, h <= height - y else { return false }
    if sameCapture(as: other) { return true }
    return pixels.withUnsafeBytes { (a: UnsafeRawBufferPointer) in
      other.pixels.withUnsafeBytes { (b: UnsafeRawBufferPointer) in
        for row in y..<(y+h) {
          if memcmp(a.baseAddress! + row * stride + x * 4,
                    b.baseAddress! + row * other.stride + x * 4, w * 4) != 0 { return false }
        }
        return true
      }
    }
  }

  func sameCapture(as other: RTFrame) -> Bool {
    // Inline Data exposes temporary addresses. Treat tiny frames as cache misses.
    guard sameGeometry(as:other), seq == other.seq, shown == other.shown,
      received == other.received, width == other.width, height == other.height,
      stride == other.stride, pixels.count > 15 else { return false }
    return pixels.withUnsafeBytes { (a: UnsafeRawBufferPointer) in
      other.pixels.withUnsafeBytes { (b: UnsafeRawBufferPointer) in
        a.baseAddress == b.baseAddress
      }
    }
  }

  func withBGRA(_ body: (UnsafeBufferPointer<UInt8>,Int) -> Void) {
    pixels.withUnsafeBytes { body($0.bindMemory(to:UInt8.self),stride) }
  }

  func cgImage() throws -> CGImage {
    guard let provider = CGDataProvider(data: pixels as CFData),
      let image = CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32,
        bytesPerRow: stride, space: RTVisualColor.space,
        bitmapInfo: [.byteOrder32Little, CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedFirst.rawValue)],
        provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    else { throw SurfaceError.encoding }
    return image
  }

  func png() throws -> Data {
    let image = try cgImage()
    let output = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(output, "public.png" as CFString, 1, nil)
    else { throw SurfaceError.encoding }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else { throw SurfaceError.encoding }
    return output as Data
  }

  fileprivate func contains(_ x: Int, _ y: Int) -> Bool {
    (0..<width).contains(x) && (0..<height).contains(y)
  }

  func agrees(with newer: RTFrame, x: Int, y: Int) -> Bool {
    guard contains(x, y), sameGeometry(as:newer),
      seq <= newer.seq, shown <= newer.shown else { return false }
    if seq == newer.seq { return true }
    let left = max(0, x - 16)
    return matches(newer, left, min(width, x + 17), max(0, y - 16), min(height, y + 17))
  }

  func changed(from old: RTFrame) -> Bool {
    !sameGeometry(as:old) ||
      !matches(old, 0, width, 0, height)
  }

  func changedRegion(from old: RTFrame) -> CGRect? {
    guard sameGeometry(as:old) else {
      return CGRect(x: 0, y: 0, width: width, height: height)
    }
    var left = width, right = 0, top = height, bottom = 0
    // Reject clean tiles using the same SIMD predicate as click validation.
    // Refine only edges that can expand the accumulated rectangle.
    for y in Swift.stride(from: 0, to: height, by: 32) {
      let endY = min(height, y + 32)
      for x in Swift.stride(from: 0, to: width, by: 64) {
        let endX = min(width, x + 64)
        if matches(old, x, endX, y, endY) { continue }
        var t = y, b = endY, l = x, r = endX
        while t < top && matches(old, x, endX, t, t + 1) { t += 1 }
        while b > bottom && matches(old, x, endX, b - 1, b) { b -= 1 }
        while l < left && matches(old, l, l + 1, t, b) { l += 1 }
        while r > right && matches(old, r - 1, r, t, b) { r -= 1 }
        left = min(left, l)
        right = max(right, r)
        top = min(top, t)
        bottom = max(bottom, b)
      }
    }
    guard right > left else { return nil }
    return CGRect(x: left, y: top, width: right - left, height: bottom - top)
  }

  private static let rgbTolerance = SIMD16<UInt8>(2, 2, 2, 0, 2, 2, 2, 0, 2, 2, 2, 0, 2, 2, 2, 0)

  private func matches(_ other: RTFrame, _ left: Int, _ right: Int, _ top: Int, _ bottom: Int) -> Bool {
    // Capture is BGRA8. Ignore only small RGB fluctuations relative to the source.
    let limit = Self.rgbTolerance
    let bytes = (right - left) * 4
    return pixels.withUnsafeBytes { (a: UnsafeRawBufferPointer) in
      other.pixels.withUnsafeBytes { (b: UnsafeRawBufferPointer) in
        for row in top..<bottom {
          let p = a.baseAddress!.advanced(by: row * stride + left * 4)
          let q = b.baseAddress!.advanced(by: row * other.stride + left * 4)
          if memcmp(p, q, bytes) == 0 { continue }
          var offset = 0
          while offset + 16 <= bytes {
            let u = p.loadUnaligned(fromByteOffset: offset, as: SIMD16<UInt8>.self)
            let v = q.loadUnaligned(fromByteOffset: offset, as: SIMD16<UInt8>.self)
            let delta = (u &- v).replacing(with: v &- u, where: u .< v)
            if any(delta .> limit) { return false }
            offset += 16
          }
          while offset < bytes {
            let u = p.load(fromByteOffset: offset, as: UInt8.self)
            let v = q.load(fromByteOffset: offset, as: UInt8.self)
            if abs(Int(u) - Int(v)) > (offset % 4 == 3 ? 0 : 2) { return false }
            offset += 1
          }
        }
        return true
      }
    }
  }
}

@available(macOS 14.0, *)
enum RTBoundResult {
  case staleBeforeDown
  case finished(ok: Bool, down: Double)
}

@available(macOS 14.0, *)
struct RTBoundCheck {
  let search: CGRect
  let validate: @MainActor (RTFrame) -> Bool
}

@available(macOS 14.0, *)
final class RTSurface: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
  private let mode = try? RTCaptureMode(ProcessInfo.processInfo.environment)
  private let pool = RTSnapshotPool()
  private let pid: Int32
  private let windowID: UInt32
  private let displayID: CGDirectDisplayID?
  // Single-window capture can live on a secondary display. Keep its display
  // for displayBounds comparisons without changing the desktop/workspace mode.
  private var windowDisplay: CGDirectDisplayID = CGMainDisplayID()
  private let workspace: [UInt32:Int32]
  private var workspaceFrames = [UInt32:CGRect]() // frozen before starting capture
  private var keyboardWindow: UInt32? // main thread, set by a directed click
  private let deadline: @Sendable () -> Double?
  private var generation = 0
  private let binding = UUID()
  private let marker = Int64.random(in: 1...Int64.max)
  private let capture = DispatchQueue(label: "mimi.surface.capture", qos: .userInteractive)
  private let input = DispatchQueue(label: "mimi.surface.input", qos: .userInteractive)
  private let lock = NSLock()
  private var closed = false
  private var started = false
  private var active = false
  private var bounds = CGRect.zero
  private var latest: RTFrame?
  private var stream: SCStream?
  private var observer: DispatchSourceTimer?
  private var frameHandler: ((RTFrame) -> Void)?
  private var stopHandler: ((String) -> Void)?
  // Main run loop only.
  private var tap: CFMachPort?

  init(pid: Int32, windowID: UInt32, displayID: CGDirectDisplayID? = nil, workspace: [UInt32:Int32] = [:],
       deadline: @escaping @Sendable () -> Double? = { nil }) {
    self.deadline = deadline
    self.displayID = displayID
    self.workspace = workspace
    self.pid = pid
    self.windowID = windowID
    super.init()
  }

  @MainActor private func monitor() throws {
    guard !lock.withLock({ closed }) else { throw SurfaceError.inactive }
    let types: [CGEventType] = workspace.isEmpty ? [.keyDown, .keyUp, .flagsChanged, .mouseMoved, .scrollWheel,
      .leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp, .otherMouseDown,
      .otherMouseUp, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged] : [.keyDown]
    let mask = types.reduce(CGEventMask(0)) { $0 | (1 << $1.rawValue) }
    guard let port = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap,
      options: .listenOnly, eventsOfInterest: mask, callback: { _, type, event, context in
        let surface = Unmanaged<RTSurface>.fromOpaque(context!).takeUnretainedValue()
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
          surface.finish("monitor_lost")
        } else if event.getIntegerValueField(.eventSourceUserData) != surface.marker {
          if surface.workspace.isEmpty || (type == .keyDown && event.getIntegerValueField(.keyboardEventKeycode) == 53) {
            surface.finish("takeover")
          }
        }
        return Unmanaged.passUnretained(event)
      }, userInfo: Unmanaged.passUnretained(self).toOpaque()),
      let source = CFMachPortCreateRunLoopSource(nil, port, 0)
    else { throw SurfaceError.monitor }
    tap = port
    CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
    CGEvent.tapEnable(tap: port, enable: true)
  }

  func start(onFrame: @escaping (RTFrame) -> Void, onStop: @escaping (String) -> Void) async throws {
    guard let mode else { throw SurfaceError.configuration }
    guard CGPreflightScreenCaptureAccess() else { throw SurfaceError.captureAccess }
    guard CGPreflightPostEventAccess() else { throw SurfaceError.postAccess }
    try lock.withLock {
      guard !started, !closed else { throw SurfaceError.inactive }
      started = true
      frameHandler = onFrame
      stopHandler = onStop
    }
    do {
      guard workspace.isEmpty || (displayID != nil) else { throw SurfaceError.configuration }
      try await monitor()
      let list = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
      let filter: SCContentFilter
      let rect: CGRect
      if let displayID {
        guard let display = list.displays.first(where: { $0.displayID == displayID }) else { throw SurfaceError.target }
        rect = CGDisplayBounds(displayID)
        if !workspace.isEmpty {
          let targets = list.windows.filter { window in
            guard let owner = workspace[window.windowID], owner > 0, owner != getpid() else { return false }
            return window.owningApplication?.processID == owner && rect.contains(window.frame)
          }
          guard targets.count == workspace.count else { throw SurfaceError.target }
          workspaceFrames = Dictionary(uniqueKeysWithValues: targets.map { ($0.windowID,$0.frame) })
          filter = SCContentFilter(display: display, including: targets)
          if #available(macOS 14.2, *) { filter.includeMenuBar = false }
        } else {
          // The feedback HUD must never become evidence for the model.
          let own = list.applications.filter { $0.processID == getpid() }
          guard !own.isEmpty else { throw SurfaceError.target }
          filter = SCContentFilter(display: display, excludingApplications: own, exceptingWindows: [])
          if #available(macOS 14.2, *) { filter.includeMenuBar = true }
        }
      } else {
        guard pid > 0, windowID != 0,
          let target = list.windows.first(where: { $0.windowID == windowID && $0.owningApplication?.processID == pid })
        else { throw SurfaceError.target }
        rect = target.frame
        var display = CGDirectDisplayID()
        var count: UInt32 = 0
        if CGGetDisplaysWithPoint(CGPoint(x: rect.midX, y: rect.midY), 1, &display, &count) == .success,
           count == 1 {
          windowDisplay = display
        }
        filter = SCContentFilter(desktopIndependentWindow: target)
      }
      guard rect.width >= 1, rect.height >= 1, valid(rect) else { throw SurfaceError.target }
      let config = SCStreamConfiguration()
      let scale: CGFloat = CGFloat(filter.pointPixelScale)
      guard scale.isFinite, scale > 0 else { throw SurfaceError.configuration }
      config.width = max(1, Int((rect.width * scale).rounded()))
      config.height = max(1, Int((rect.height * scale).rounded()))
      config.minimumFrameInterval = mode.fps == 0 ? .zero : CMTime(value: 1, timescale: mode.fps)
      config.pixelFormat = kCVPixelFormatType_32BGRA
      // Keep predicate pixels and model images comparable across displays.
      config.colorSpaceName = CGColorSpace.sRGB
      config.showsCursor = false
      config.ignoreShadowsSingleWindow = true
      let session = SCStream(filter: filter, configuration: config, delegate: self)
      try session.addStreamOutput(self, type: .screen, sampleHandlerQueue: capture)
      try lock.withLock {
        guard !closed else { throw SurfaceError.inactive }
        bounds = rect
        stream = session
      }
      try await session.startCapture()
      let timer = DispatchSource.makeTimerSource(queue: input)
      timer.schedule(deadline: .now(), repeating: .milliseconds(250))
      timer.setEventHandler { [weak self] in
        guard let self else { return }
        if !self.valid(rect) { self.finish("target_lost") }
      }
      timer.resume()
      let cancelled = lock.withLock {
        if closed { return true }
        observer = timer
        active = true
        return false
      }
      if cancelled {
        timer.cancel()
        try? await session.stopCapture()
        throw SurfaceError.inactive
      }
    } catch {
      stop()
      throw error
    }
  }

  func invalidatePending() { lock.withLock { generation += 1 } }

  func cancel() { finish(nil) }
  func stop() { finish(nil) }

  private func finish(_ reason: String?) {
    lock.lock()
    guard !closed else { lock.unlock(); return }
    closed = true
    let notify = stopHandler
    let running = active ? stream : nil
    observer?.cancel()
    observer = nil
    stream = nil
    latest = nil
    frameHandler = nil
    stopHandler = nil
    lock.unlock()
    DispatchQueue.main.async { [self] in
      if let tap { CFMachPortInvalidate(tap) }
      tap = nil
    }
    running?.stopCapture(completionHandler: nil)
    if let reason { notify?(reason) }
  }

  func stream(_ stream: SCStream, didStopWithError error: Error) { finish("capture_error") }

  private static func displayTime(_ sample: CMSampleBuffer) -> Double? {
    guard let meta = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
      as? [[SCStreamFrameInfo:Any]])?.first,
      let raw = meta[.displayTime] as? UInt64, raw > 0 else { return nil }
    var info = mach_timebase_info_data_t()
    mach_timebase_info(&info)
    return Double(raw) * Double(info.numer) / Double(info.denom) / 1e9
  }

  func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
    let received = CACurrentMediaTime()
    guard type == .screen, let image = sample.imageBuffer,
      let meta = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
        as? [[SCStreamFrameInfo: Any]])?.first,
      let status = meta[.status] as? Int, status == SCFrameStatus.complete.rawValue,
      let shown = Self.displayTime(sample) else { return }
    _ = accept(image, shown: shown, received: received)
  }

  private func accept(_ image: CVPixelBuffer, shown: Double, received: Double) -> Bool {
    guard let mode else { return false }
    let width = CVPixelBufferGetWidth(image), height = CVPixelBufferGetHeight(image)
    let stride = CVPixelBufferGetBytesPerRow(image)
    guard width > 0, height > 0, width <= stride / 4,
      let data = pool.capture(image, mode: mode) else { return false }
    // The serial capture queue is the only producer. Keep diff work off the posting lock.
    let previous = lock.withLock { latest }
    guard shown >= (previous?.shown ?? 0) else { return false }
    var frame = RTFrame(seq: (previous?.seq ?? 0) + 1, shown: shown, received: received,
      width: width, height: height, binding: binding, stride: stride, pixels: data)
    let initialBounds = lock.withLock { bounds }
    let captureBounds = initialBounds
    frame.captureBounds = captureBounds
    if !workspace.isEmpty {
      guard let order = workspaceWindows() else { return false }
      frame.windowLayers = order.compactMap { id in workspaceFrames[id].map { (id,$0) } }
    }
    frame.displayBounds = CGDisplayBounds(displayID ?? windowDisplay)
    guard mode.deliver(frame, after: previous) else { return false }
    lock.lock()
    guard !closed else { lock.unlock(); return false }
    latest = frame
    let handler = frameHandler
    lock.unlock()
    handler?(frame)
    return true
  }

  private static func systemSurface(bundle: String?, layer: Int, area: CGRect, display: CGRect) -> Bool {
    area == display && ((layer == 23 && bundle == "com.apple.notificationcenterui") ||
      (layer == 20 && bundle == "com.apple.dock"))
  }

  // Preserve the display-space z order of the capture allowlist. A PID
  // alone is insufficient when the same application owns another window.
  private func workspaceWindows() -> [UInt32]? {
    guard let rows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)
      as? [[String:Any]] else { return nil }
    var ordered = [UInt32]()
    for row in rows {
      guard let id = row[kCGWindowNumber as String] as? UInt32, let owner = workspace[id] else { continue }
      guard row[kCGWindowOwnerPID as String] as? Int32 == owner,
            row[kCGWindowLayer as String] as? Int == 0,
            (row[kCGWindowAlpha as String] as? Double ?? 0) > 0,
            let bounds = row[kCGWindowBounds as String] as? NSDictionary,
            let area = CGRect(dictionaryRepresentation: bounds), workspaceFrames[id] == area else { return nil }
      ordered.append(id)
    }
    return ordered.count == workspace.count ? ordered : nil
  }

  @MainActor func observesLayers(_ frame:RTFrame) -> Bool {
    guard frame.binding == binding, !workspace.isEmpty, let live = workspaceWindows() else { return false }
    return live == frame.windowLayers.map { $0.0 }
  }

  private func taskWindow(at point: CGPoint) -> UInt32? {
    guard let id = workspaceWindows()?.first(where: { workspaceFrames[$0]?.contains(point) == true }),
          let owner = workspace[id],
          let list = CGWindowListCopyWindowInfo(.optionOnScreenOnly,kCGNullWindowID) as? [[String:Any]]
    else { return nil }
    for row in list where row[kCGWindowOwnerPID as String] as? Int32 == owner {
      guard let bounds = row[kCGWindowBounds as String] as? NSDictionary,
            let area = CGRect(dictionaryRepresentation:bounds) else { return nil }
      if area.contains(point) { return row[kCGWindowNumber as String] as? UInt32 == id ? id : nil }
    }
    return nil
  }

  private func sendToTask(_ event: CGEvent, window: UInt32, owner: Int32, keyboard: Bool = false) {
    if !keyboard {
      event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value:Int64(window))
      event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value:Int64(window))
    }
    event.postToPid(owner)
  }

  // Routing follows the bound window, never a synthetic pointer hit.
  // Editor bounds explain a rejection but cannot widen window authorization.
  static func keyboardWindowFailure(_ rect: CGRect, pid: Int32, id: UInt32,
    rows: [[String:Any]], editor: CGRect? = nil,
    observe: (([String:String]) -> Void)? = nil, system: (Int32,Int,CGRect) -> Bool) -> String? {
    // Only typeText supplies a verified AX editor. Keep checking the entire
    // z-order through the bound window, even after a disjoint overlay.
    let focus = editor.flatMap { box in
      !box.isEmpty && !box.isInfinite && rect.contains(box) ? box : nil
    }
    for row in rows {
      guard let number = row[kCGWindowNumber as String] as? UInt32,
            let dict = row[kCGWindowBounds as String] as? NSDictionary,
            let area = CGRect(dictionaryRepresentation:dict) else { return "window_metadata" }
      if number == id {
        guard row[kCGWindowOwnerPID as String] as? Int32 == pid else { return "window_owner" }
        guard area == rect else { return "window_geometry" }
        guard (row[kCGWindowAlpha as String] as? Double ?? 0) > 0 else { return "window_hidden" }
        return nil
      }
      // Keyboard routing follows the verified AX focus, not the pointer.
      // The target application may own auxiliary windows inside the target
      // frame (for example a 66x20 TextEdit titlebar "Window" appearing in
      // front of the document). A different same-process window that takes
      // key focus makes the AX focus check fail earlier; an auxiliary one
      // does not receive key events and must not block typing. Mouse scope
      // stays strict and still treats same-process windows as occluders.
      if row[kCGWindowOwnerPID as String] as? Int32 == pid { continue }
      if !area.intersects(rect) { continue }
      if let alpha = row[kCGWindowAlpha as String] as? Double, alpha == 0 { continue }
      guard let owner = row[kCGWindowOwnerPID as String] as? Int32,
            let layer = row[kCGWindowLayer as String] as? Int else { return "window_metadata" }
      if system(owner,layer,area) { continue }
      let alpha = row[kCGWindowAlpha as String] as? Double
      let outside = focus.map { !area.intersects($0) } ?? false
      let visible = alpha.map { $0 > 0 && $0 <= 1 } ?? false
      let overlap = rect.intersection(area)
      let ratio = overlap.width * overlap.height / (rect.width * rect.height)
      observe?(["occluder":owner == pid ? "same_process" : "external",
                "occlusion_layer":layer == 0 ? "normal" : "other",
                "occlusion_alpha":visible ? (alpha == 1 ? "opaque" : "translucent") : "unknown",
                "occlusion_area":ratio >= 1 ? "full" : ratio < 0.01 ? "under_one_percent" : "partial",
                "editor_overlap":focus == nil ? "unknown" : outside ? "outside" : "inside"])
      return "window_occluded"
    }
    return "window_missing"
  }

  // AX and CGWindowList use the same global point space. Do not use the
  // caret, screenshot pixels, text contents or a guessed window inset.
  @MainActor private func textEditorBounds(_ element:AXUIElement) -> CGRect? {
    func read(_ name:String) -> CFTypeRef? {
      var value:CFTypeRef?
      guard AXUIElementCopyAttributeValue(element,name as CFString,&value) == .success else { return nil }
      return value
    }
    var origin = CGPoint.zero, size = CGSize.zero
    guard let role = read(kAXRoleAttribute) as? String,
          role == kAXTextAreaRole || role == kAXTextFieldRole,
          read(kAXEnabledAttribute) as? Bool == true,
          let p = read(kAXPositionAttribute), let s = read(kAXSizeAttribute),
          CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
          AXValueGetValue(p as! AXValue,.cgPoint,&origin),
          AXValueGetValue(s as! AXValue,.cgSize,&size),
          origin.x.isFinite, origin.y.isFinite, size.width.isFinite, size.height.isFinite,
          size.width > 0, size.height > 0 else { return nil }
    return CGRect(origin:origin,size:size)
  }

  @MainActor private func keyboardScopeFailure(_ rect:CGRect, route:UInt32?, editor:CGRect?) -> String? {
    if displayID != nil {
      guard workspace.isEmpty || (route != nil && keyboardWindow == route) else { return "route" }
      return valid(rect) ? nil : "window_geometry"
    }
    guard let rows = CGWindowListCopyWindowInfo(.optionOnScreenOnly,kCGNullWindowID) as? [[String:Any]]
    else { return "window_metadata" }
    return Self.keyboardWindowFailure(rect,pid:pid,id:windowID,rows:rows,editor:editor,
      observe:{ self.keyboardOcclusion = $0 }) { owner,layer,area in
      guard let display = NSScreen.screens.compactMap({ $0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? UInt32 })
        .first(where:{ CGDisplayBounds($0) == area && area.contains(rect) }) else { return false }
      return Self.systemSurface(bundle:NSRunningApplication(processIdentifier:owner)?.bundleIdentifier,
                                layer:layer,area:area,display:CGDisplayBounds(display))
    }
  }

  // Front to back. Even a recognized display surface needs a separate
  // mouse-down hit test. Return the first categorical reason instead of a
  // bare boolean so a failed pre-send guard is diagnosable after the fact.
  // Pure window-list logic is separated so offline tests can cover it.
  static func mouseWindowFailure(_ rect: CGRect, at point: CGPoint?, pid: Int32, id: UInt32,
                                 rows: [[String:Any]], unobstructed: Bool = false,
                                 system: (Int32, Int, CGRect) -> Bool) -> (String?, [String:String]) {
    func occlusion(_ window: [String:Any], _ area: CGRect, _ owner: Int32) -> [String:String] {
      let alpha = window[kCGWindowAlpha as String] as? Double
      let visible = alpha.map { $0 > 0 && $0 <= 1 } ?? false
      let overlap = rect.intersection(area)
      let ratio = rect.width > 0 && rect.height > 0
        ? overlap.width * overlap.height / (rect.width * rect.height) : 0
      return [
        "occluder": owner == pid ? "same_process" : "external",
        "occlusion_layer": (window[kCGWindowLayer as String] as? Int) == 0 ? "normal" : "other",
        "occlusion_alpha": visible ? (alpha == 1 ? "opaque" : "translucent") : "unknown",
        "occlusion_area": ratio >= 1 ? "full" : ratio < 0.01 ? "under_one_percent" : "partial",
      ]
    }
    for window in rows {
      guard let dict = window[kCGWindowBounds as String] as? NSDictionary,
        let area = CGRect(dictionaryRepresentation: dict),
        let number = window[kCGWindowNumber as String] as? UInt32 else { return ("window_metadata", [:]) }
      if number == id {
        guard window[kCGWindowOwnerPID as String] as? Int32 == pid else { return ("window_owner", [:]) }
        guard rect == area else { return ("window_geometry", [:]) }
        guard (window[kCGWindowAlpha as String] as? Double ?? 0) > 0 else { return ("window_hidden", [:]) }
        return (nil, [:])
      }
      if let point, area.contains(point) || (unobstructed && area.intersects(rect)) {
        // A fully transparent window neither receives the event nor occludes
        // the target. Keyboard checks already skip alpha zero; keep mouse
        // scope consistent with them.
        if let alpha = window[kCGWindowAlpha as String] as? Double, alpha == 0 { continue }
        guard let layer = window[kCGWindowLayer as String] as? Int,
          let owner = window[kCGWindowOwnerPID as String] as? Int32
        else { return ("window_metadata", [:]) }
        if system(owner, layer, area) { continue }
        return ("window_occluded", occlusion(window, area, owner))
      }
    }
    return ("window_missing", [:])
  }

  private func mouseScopeFailure(_ rect: CGRect, at point: CGPoint? = nil,
                                 unobstructed: Bool = false) -> (String?, [String:String]) {
    if let displayID {
      if !workspace.isEmpty && workspaceWindows() == nil { return ("workspace_layers", [:]) }
      if CGDisplayIsActive(displayID) == 0 { return ("display_inactive", [:]) }
      if CGDisplayBounds(displayID) != rect { return ("display_geometry", [:]) }
      if let point, !rect.contains(point) { return ("point_outside", [:]) }
      return (nil, [:])
    }
    guard let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)
      as? [[String: Any]] else { return ("window_metadata", [:]) }
    return Self.mouseWindowFailure(rect, at: point, pid: pid, id: windowID, rows: windows,
                                   unobstructed: unobstructed) { owner, layer, area in
      guard let point else { return false }
      var display = CGDirectDisplayID()
      var count: UInt32 = 0
      guard CGGetDisplaysWithPoint(point, 1, &display, &count) == .success, count == 1
      else { return false }
      return Self.systemSurface(bundle: NSRunningApplication(processIdentifier: owner)?.bundleIdentifier,
                                layer: layer, area: area, display: CGDisplayBounds(display))
    }
  }

  private func valid(_ rect: CGRect, at point: CGPoint? = nil, unobstructed: Bool = false) -> Bool {
    mouseScopeFailure(rect, at: point, unobstructed: unobstructed).0 == nil
  }

  private static let keys: [String: CGKeyCode] = [
    "a":0,"s":1,"d":2,"f":3,"h":4,"g":5,"z":6,"x":7,"c":8,"v":9,"b":11,
    "q":12,"w":13,"e":14,"r":15,"y":16,"t":17,"1":18,"2":19,"3":20,"4":21,
    "6":22,"5":23,"=":24,"9":25,"7":26,"-":27,"8":28,"0":29,"]":30,"o":31,
    "u":32,"[":33,"i":34,"p":35,"return":36,"enter":36,"l":37,"j":38,"'":39,
    "k":40,";":41,"\\":42,",":43,"/":44,"n":45,"m":46,".":47,"tab":48,
    "space":49," ":49,"`":50,"backspace":51,"escape":53,"esc":53,"home":115,
    "pageup":116,"delete":117,"end":119,"pagedown":121,"left":123,"right":124,
    "down":125,"up":126,"arrowleft":123,"arrowright":124,"arrowdown":125,"arrowup":126
  ]

  static func key(_ command: RTCommand, desktop: Bool = false) -> (CGKeyCode, CGEventFlags)? {
    guard let code = keys[command.text.lowercased()] else { return nil }
    var flags = CGEventFlags()
    for name in command.modifiers {
      switch name.lowercased() {
      case "shift": flags.insert(.maskShift)
      case "cmd", "command", "meta": flags.insert(.maskCommand)
      case "alt", "option": flags.insert(.maskAlternate)
      case "ctrl", "control": flags.insert(.maskControl)
      default: return nil
      }
    }
    // A display session permits cross-application input. A window session
    // cannot transfer its authorization to a different foreground app.
    if desktop { return (code, flags) }
    let chord = flags.subtracting(.maskShift)
    if chord == .maskCommand {
      guard [0,6,123,124,125,126].contains(code) else { return nil }
    } else if chord == .maskAlternate {
      guard [51,117,123,124,125,126].contains(code) else { return nil }
    } else if chord == .maskControl {
      guard [0,2,3,11,14].contains(code) else { return nil }
    } else if !chord.isEmpty { return nil }
    return (code, flags)
  }

  static func accepts(_ c: RTCommand, source: RTFrame, latest: RTFrame, desktop: Bool = false) -> Bool {
    if c.op != "pressKey" && !c.modifiers.isEmpty { return false }
    switch c.op {
    case "typeText","pressKey":
      // Pixel animations do not identify the input recipient. Window/focus
      // identity is checked again on the main actor before each key packet.
      guard source.binding == latest.binding, source.seq <= latest.seq, source.shown <= latest.shown,
            source.width == latest.width, source.height == latest.height else { return false }
      if c.op == "pressKey" { return key(c, desktop: desktop) != nil }
      return !c.text.isEmpty && !c.text.utf8.contains(0)
    case "drag":
      guard source.agrees(with: latest, x: c.x2, y: c.y2),
        c.x != c.x2 || c.y != c.y2 else { return false }
    case "scroll":
      guard Int32(exactly: c.dx) != nil, Int32(exactly: c.dy) != nil,
        c.dx != 0 || c.dy != 0 else { return false }
    case "click","doubleClick","rightClick","move": break
    default: return false
    }
    return source.agrees(with: latest, x: c.x, y: c.y)
  }

  // AX does not expose a public CGWindowID. Require an unambiguous geometry
  // match and a focused child of the same AX window.
  @MainActor private func focused(_ rect: CGRect, matching expected: UInt32? = nil) -> AXUIElement? {
    let expected = workspace.isEmpty ? expected : (expected ?? keyboardWindow)
    let taskPID = expected.flatMap { workspace[$0] }
    guard let pid = workspace.isEmpty ? (displayID == nil ? self.pid : NSWorkspace.shared.frontmostApplication?.processIdentifier) : taskPID,
          pid > 0, pid != getpid() else { return nil }
    let app = AXUIElementCreateApplication(pid)
    func attribute(_ item: AXUIElement, _ name: String) -> CFTypeRef? {
      var value: CFTypeRef?
      guard AXUIElementCopyAttributeValue(item, name as CFString, &value) == .success else { return nil }
      return value
    }
    var origin = CGPoint.zero, size = CGSize.zero
    guard let window = attribute(app, kAXFocusedWindowAttribute),
      CFGetTypeID(window) == AXUIElementGetTypeID(),
      let child = attribute(app, kAXFocusedUIElementAttribute),
      CFGetTypeID(child) == AXUIElementGetTypeID(),
      let parent = attribute(child as! AXUIElement, kAXWindowAttribute), CFEqual(parent, window),
      let p = attribute(window as! AXUIElement, kAXPositionAttribute),
      let s = attribute(window as! AXUIElement, kAXSizeAttribute),
      CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
      AXValueGetValue(p as! AXValue, .cgPoint, &origin),
      AXValueGetValue(s as! AXValue, .cgSize, &size), (displayID == nil ? CGRect(origin: origin, size: size) == rect :
        rect.contains(CGRect(origin: origin, size: size))),
      let list = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]]
    else { return nil }
    if let expected {
      let geometry = CGRect(origin: origin, size: size)
      let matching = list.compactMap { row -> UInt32? in
        guard row[kCGWindowOwnerPID as String] as? Int32 == pid,
              row[kCGWindowLayer as String] as? Int == 0,
              let data = row[kCGWindowBounds as String] as? NSDictionary,
              CGRect(dictionaryRepresentation:data) == geometry else { return nil }
        return row[kCGWindowNumber as String] as? UInt32
      }
      guard matching == [expected] else { return nil }
    }
    if displayID != nil { return (child as! AXUIElement) }
    for item in list where item[kCGWindowOwnerPID as String] as? Int32 == pid &&
      item[kCGWindowNumber as String] as? UInt32 != windowID {
      guard let d = item[kCGWindowBounds as String] as? NSDictionary,
        let area = CGRect(dictionaryRepresentation: d), area != rect else { return nil }
    }
    return (child as! AXUIElement)
  }

  var desktop: Bool { displayID != nil }
  var canPipelineClicks: Bool { true }

  // For pipelining only. An ordinary cross-app click is still possible on
  // the ordered path, but never treat a change of foreground window as independent.
  @MainActor private func foregroundWindow(at point: CGPoint) -> UInt32? {
    if !workspace.isEmpty { return taskWindow(at:point) }
    let screen = NSPoint(x:point.x, y:CGDisplayBounds(CGMainDisplayID()).height-point.y)
    guard let id = UInt32(exactly:NSWindow.windowNumber(at:screen, belowWindowWithWindowNumber:0)), id > 0,
          let app = NSWorkspace.shared.frontmostApplication, app.processIdentifier != getpid(),
          let row = (CGWindowListCopyWindowInfo(.optionIncludingWindow,id) as? [[String:Any]])?.first,
          row[kCGWindowOwnerPID as String] as? Int32 == app.processIdentifier,
          row[kCGWindowLayer as String] as? Int == 0,
          row[kCGWindowIsOnscreen as String] as? Bool == true else { return nil }
    let rect = lock.withLock { bounds }
    guard focused(rect,matching:id) != nil else { return nil }
    return id
  }

  @MainActor func clickScope(_ command: RTCommand, source: RTFrame) -> UInt32? {
    guard canPipelineClicks, command.op == "click", source.binding == binding,
          source.contains(command.x, command.y) else { return nil }
    let rect = lock.withLock { bounds }
    let point = CGPoint(x:rect.minX+(CGFloat(command.x)+0.5)*rect.width/CGFloat(source.width),
                        y:rect.minY+(CGFloat(command.y)+0.5)*rect.height/CGFloat(source.height))
    guard valid(rect,at:point) else { return nil }
    return foregroundWindow(at:point)
  }

  // Keyboard packets are exclusive until the L1 callback settles. Only
  // categorical observations are exported, without text, IDs or bounds.
  @MainActor private(set) var keyboardFailureStage: String?
  @MainActor private(set) var keyboardOcclusion = [String:String]()
  // Same contract for every input kind. A failed pre-send guard must name its
  // stage so an L1 failure is never an unclassified boolean.
  @MainActor private(set) var inputFailureStage: String?
  @MainActor private(set) var inputOcclusion = [String:String]()

  @MainActor func keyboardGuard() -> @MainActor () -> Bool {
    let rect = lock.withLock { bounds }
    let initial = focused(rect)
    let target = keyboardWindow
    return { [weak self] in
      guard let self, target == self.keyboardWindow, let initial, let current = self.focused(rect) else { return false }
      return CFEqual(initial, current)
    }
  }

  func post(command c: RTCommand, source: RTFrame, clickWindow: UInt32? = nil,
            focusGuard: (@MainActor () -> Bool)? = nil,
            motion: @escaping @MainActor (Double, Double, String, Double) -> Void = { _,_,_,_ in },
            completion: @escaping (Bool, Double) -> Void) throws {
    try postImpl(command: c, source: source, clickWindow: clickWindow, focusGuard: focusGuard,
                 check: nil, motion: motion) { result in
      if case let .finished(ok, down) = result { completion(ok, down) }
      else { completion(false, 0) }
    }
  }

  @MainActor func postBound(command: RTCommand, source: RTFrame, clickWindow: UInt32?,
    search: CGRect, validate: @escaping @MainActor (RTFrame) -> Bool,
    completion: @escaping (RTBoundResult) -> Void) throws {
    guard ["click", "doubleClick", "rightClick"].contains(command.op),
      command.modifiers.isEmpty, source.contains(command.x, command.y) else { throw SurfaceError.invalidClick }
    try postImpl(command: command, source: source, clickWindow: clickWindow, focusGuard: nil,
      check: RTBoundCheck(search: search, validate: validate), motion: { _,_,_,_ in }, completion: completion)
  }

  // Snapshot only. Validation can re-enter Surface through AX and scope checks.
  @MainActor private func validatedSnapshot(_ source: RTFrame, check: RTBoundCheck) -> RTFrame? {
    guard source.binding == binding, let snapshot = lock.withLock({ latest }),
      snapshot.seq >= source.seq, snapshot.shown >= source.shown,
      source.exactlyMatches(snapshot, in: check.search), check.validate(snapshot) else { return nil }
    return snapshot
  }

  private func postImpl(command c: RTCommand, source: RTFrame, clickWindow: UInt32?,
    focusGuard: (@MainActor () -> Bool)?, check: RTBoundCheck?,
    motion: @escaping @MainActor (Double, Double, String, Double) -> Void,
    completion: @escaping (RTBoundResult) -> Void) throws {
    if c.op == "click" && c.modifiers.isEmpty {
      try plainClick(x:c.x, y:c.y, source:source, clickWindow:clickWindow, check:check, completion:completion)
      return
    }
    let (rect, ticket) = try lock.withLock {
      // Bound commands have already passed shape checks. Resolve stale evidence
      // through completion at the physical boundary, outside this lock.
      if check == nil {
        guard !closed, source.binding == binding, let latest,
          Self.accepts(c, source: source, latest: latest, desktop: self.displayID != nil && self.workspace.isEmpty)
        else { throw SurfaceError.invalidClick }
      }
      return (bounds, generation)
    }
    DispatchQueue.main.async { [self] in
      let keyboard = c.op == "typeText" || c.op == "pressKey"
      inputFailureStage = nil
      inputOcclusion = [:]
      if keyboard { keyboardFailureStage = "route"; keyboardOcclusion = [:]; inputFailureStage = "route" }
      @MainActor func mark(_ stage: String) {
        inputFailureStage = stage
        if keyboard { keyboardFailureStage = stage }
      }
      let focus = keyboard ? focused(rect) : nil
      func point(_ x: Int, _ y: Int) -> CGPoint {
        CGPoint(x: rect.minX + (CGFloat(x) + 0.5) * rect.width / CGFloat(source.width),
          y: rect.minY + (CGFloat(y) + 0.5) * rect.height / CGFloat(source.height))
      }
      let scopedKeys = keyboard && focusGuard != nil
      let start = keyboard ? (scopedKeys ? .zero : CGPoint(x:rect.midX,y:rect.midY)) : point(c.x,c.y)
      let end = c.op == "drag" ? point(c.x2, c.y2) : start
      let route = workspace.isEmpty ? nil : (keyboard ? keyboardWindow : taskWindow(at:start))
      let owner = route.flatMap { workspace[$0] }
      guard workspace.isEmpty || (owner != nil && (clickWindow == nil || clickWindow == route) && (keyboard || taskWindow(at:end) == route))
      else {
        mark("workspace_route")
        completion(check == nil ? .finished(ok: false, down: 0) : .staleBeforeDown)
        return
      }
      var batches = [[CGEvent]]()
      var cursor = c.text.unicodeScalars.startIndex
      func keyPacket() throws -> [CGEvent] {
        let code: CGKeyCode
        let flags: CGEventFlags
        var units = [UniChar]()
        if c.op == "pressKey" {
          guard let key = Self.key(c, desktop: self.displayID != nil && self.workspace.isEmpty) else { throw SurfaceError.target }
          (code, flags) = key
        } else {
          code = 0
          flags = []
          // A CGEvent carries one short Unicode packet. Continue from the
          // same scalar boundary on the next main-queue turn.
          while cursor != c.text.unicodeScalars.endIndex {
            let scalar = c.text.unicodeScalars[cursor]
            if units.count + scalar.utf16.count > 20 { break }
            units.append(contentsOf: scalar.utf16)
            c.text.unicodeScalars.formIndex(after: &cursor)
          }
        }
        return try [true,false].map { down in
          guard let event = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down)
          else { throw SurfaceError.postAccess }
          event.flags = flags
          if !units.isEmpty { event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units) }
          return event
        }
      }
      do {
        if keyboard {
          mark("missing_focus")
          guard focus != nil else { throw SurfaceError.target }
        } else if c.op == "scroll" {
          guard let event = CGEvent(scrollWheelEvent2Source: nil, units: .line,
            wheelCount: 2, wheel1: Int32(c.dy), wheel2: Int32(c.dx), wheel3: 0)
          else { throw SurfaceError.postAccess }
          event.location = start
          event.flags = []
          batches = [[event]]
        } else {
          let right = c.op == "rightClick"
          func mouse(_ type: CGEventType, _ location: CGPoint, _ count: Int64) throws -> CGEvent {
            guard let event = CGEvent(mouseEventSource: nil, mouseType: type,
              mouseCursorPosition: location, mouseButton: right ? .right : .left)
            else { throw SurfaceError.postAccess }
            event.flags = []
            event.setIntegerValueField(.mouseEventClickState, value: count)
            if displayID == nil {
              event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(windowID))
              event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(windowID))
            }
            return event
          }
          if c.op == "move" { batches = [[try mouse(.mouseMoved, start, 0)]] }
          else if c.op == "drag" {
            // The path belongs to input. No animation callback can delay or
            // authorize a sample. Emit an up at the last sent point on abort.
            let distance = hypot(end.x - start.x, end.y - start.y)
            let steps = max(2, Int(ceil(distance / 12)))
            let release = try mouse(.leftMouseUp, start, 1)
            let down = try mouse(.leftMouseDown, start, 1)
            var last = start
            var began = 0.0
            func send(_ event: CGEvent) {
              event.setIntegerValueField(.eventSourceUserData, value: self.marker)
              if let route, let owner { self.sendToTask(event,window:route,owner:owner,keyboard:keyboard) }
              else if self.displayID == nil { event.postToPid(self.pid) }
              else { event.post(tap: .cghidEventTap) }
            }
            @MainActor func advance(_ index: Int) {
              let t = CGFloat(index) / CGFloat(steps)
              let p = CGPoint(x:start.x + (end.x-start.x)*t, y:start.y + (end.y-start.y)*t)
              let screen = CGPoint(x:p.x, y:CGDisplayBounds(CGMainDisplayID()).height-p.y)
              let validTarget = self.valid(rect, at:p, unobstructed:true) &&
                (self.workspace.isEmpty || self.taskWindow(at:p) == route) &&
                (self.displayID != nil || (NSWorkspace.shared.frontmostApplication?.processIdentifier == self.pid &&
                NSWindow.windowNumber(at:screen, belowWindowWithWindowNumber:0) == Int(self.windowID)))
              if !validTarget { self.inputFailureStage = "drag_scope" }
              let event: CGEvent? = index == 0 ? down : (try? mouse(.leftMouseDragged,p,1))
              let at: Double? = self.lock.withLock {
                guard validTarget, !self.closed, self.generation == ticket, let event, let current = self.latest,
                      current.binding == source.binding, current.width == source.width, current.height == source.height,
                      index > 0 || Self.accepts(c, source:source, latest:current)
                else { return nil }
                let stamp = CACurrentMediaTime()
                if let cutoff = self.deadline(), stamp >= cutoff { return nil }
                send(event)
                last = p
                return stamp
              }
              if let at {
                if index == 0 { began = at }
                motion(Double(c.x)+Double(c.x2-c.x)*Double(t), Double(c.y)+Double(c.y2-c.y)*Double(t),
                       index == 0 ? "drag_start" : "drag_move", at)
                if index < steps {
                  DispatchQueue.main.asyncAfter(deadline:.now() + 1.0/120) { advance(index+1) }
                  return
                }
              }
              if began > 0 {
                release.location = last
                let ended = CACurrentMediaTime()
                send(release)
                if at != nil { motion(Double(c.x2), Double(c.y2), "drag_end", ended) }
              }
              completion(.finished(ok: at != nil, down: began))
            }
            advance(0)
            return
          } else {
            var events = [try mouse(right ? .rightMouseDown : .leftMouseDown, start, 1)]
            events.append(try mouse(right ? .rightMouseUp : .leftMouseUp, end, 1))
            if c.op == "doubleClick" {
              events += [try mouse(.leftMouseDown, start, 2), try mouse(.leftMouseUp, start, 2)]
            }
            batches = [events]
          }
        }
      } catch {
        if inputFailureStage == nil || inputFailureStage == "route" { mark("event_source") }
        completion(.finished(ok: false, down: 0))
        return
      }

      var first = 0.0
      @MainActor func deliver(_ index: Int) {
        if keyboard {
          self.keyboardOcclusion = [:]
          mark("focus_guard")
          guard focusGuard?() ?? true else { completion(.finished(ok:false,down:first)); return }
          mark("focus_changed")
          guard let focus, let current = self.focused(rect), CFEqual(focus, current)
          else { completion(.finished(ok: false, down: first)); return }
        }
        if scopedKeys {
          let editor = c.op == "typeText" && self.displayID == nil ? focus.flatMap(self.textEditorBounds) : nil
          if let failure = self.keyboardScopeFailure(rect,route:route,editor:editor) {
            mark(failure)
            completion(.finished(ok:false,down:first))
            return
          }
        } else {
        mark("window_scope")
        for p in start == end ? [start] : [start,end] {
          let screen = NSPoint(x: p.x, y: CGDisplayBounds(CGMainDisplayID()).height - p.y)
          guard self.workspace.isEmpty || (keyboard ? self.keyboardWindow == route : self.taskWindow(at:p) == route)
          else {
            mark("workspace_route")
            completion(check == nil ? .finished(ok: false, down: first) : .staleBeforeDown)
            return
          }
          guard rect.contains(p) else {
            mark("point_outside")
            completion(check == nil ? .finished(ok: false, down: first) : .staleBeforeDown)
            return
          }
          let scope = self.mouseScopeFailure(rect, at: p, unobstructed: keyboard || c.op == "drag")
          if let failure = scope.0 {
            self.inputOcclusion = scope.1
            mark(failure)
            completion(check == nil ? .finished(ok: false, down: first) : .staleBeforeDown)
            return
          }
          guard self.displayID != nil ||
            NSWindow.windowNumber(at: screen, belowWindowWithWindowNumber: 0) == Int(self.windowID)
          else {
            mark("window_hit")
            completion(check == nil ? .finished(ok: false, down: first) : .staleBeforeDown)
            return
          }
        }
        }
        mark("permission")
        guard CGPreflightScreenCaptureAccess() else {
          mark("permission_screen"); completion(.finished(ok:false,down:first)); return
        }
        guard CGPreflightPostEventAccess() else {
          mark("permission_post"); completion(.finished(ok:false,down:first)); return
        }
        mark("foreground")
        guard self.displayID != nil || NSWorkspace.shared.frontmostApplication?.processIdentifier == self.pid
        else { completion(.finished(ok: false, down: first)); return }
        let packet: [CGEvent]
        do {
          if keyboard { mark("packet"); packet = try keyPacket() }
          else { packet = batches[index] }
        }
        catch { mark("packet"); completion(.finished(ok: false, down: first)); return }
        let verified = check.flatMap { self.validatedSnapshot(source, check: $0) }
        mark("capture")
        let outcome: (Bool, String?) = self.lock.withLock {
          guard !self.closed, ticket == self.generation else { return (false, "closed") }
          guard let latest = self.latest else { return (false, "capture") }
          guard check == nil || verified?.sameCapture(as: latest) == true else { return (false, "bound_capture") }
          if index == 0 {
            guard Self.accepts(c, source: source, latest: latest, desktop: self.displayID != nil && self.workspace.isEmpty)
            else { return (false, "source_stale") }
          } else {
            // Earlier chunks change pixels. Continue only in the same focused
            // element and capture geometry, never across a stream replacement.
            guard keyboard, latest.binding == source.binding, latest.seq >= source.seq,
              latest.width == source.width, latest.height == source.height else { return (false, "capture") }
          }
          if let cutoff = self.deadline(), CACurrentMediaTime() >= cutoff {
            return (false, "deadline")
          }
          if index == 0 { first = CACurrentMediaTime() }
          for event in packet {
            event.setIntegerValueField(.eventSourceUserData, value: self.marker)
            if let route, let owner { self.sendToTask(event,window:route,owner:owner,keyboard:keyboard) }
            else if self.displayID == nil { event.postToPid(self.pid) }
            else { event.post(tap: .cghidEventTap) }
          }
          return (true, nil)
        }
        if let failure = outcome.1 { mark(failure) }
        let sent = outcome.0
        if sent { self.inputFailureStage = nil; if keyboard { self.keyboardFailureStage = nil } }
        if sent && c.op == "typeText" && cursor != c.text.unicodeScalars.endIndex {
          DispatchQueue.main.async { deliver(index + 1) }
        } else if !sent && check != nil && first == 0 {
          completion(.staleBeforeDown)
        } else { completion(.finished(ok: sent, down: first)) }
      }
      deliver(0)
    }
  }

  func post(x: Int, y: Int, source: RTFrame, completion: @escaping (Bool, Double) -> Void) throws {
    guard !desktop else { throw SurfaceError.invalidClick }
    try plainClick(x:x, y:y, source:source, clickWindow:nil) { result in
      if case let .finished(ok, down) = result { completion(ok, down) }
      else { completion(false, 0) }
    }
  }

  // Both scopes post a complete down/up pair before returning on MainActor.
  // Desktop clicks use global Quartz coordinates, without a synthetic window ID.
  private func plainClick(x: Int, y: Int, source: RTFrame, clickWindow: UInt32?,
                          check: RTBoundCheck? = nil, completion: @escaping (RTBoundResult) -> Void) throws {
    let (rect, ticket) = try lock.withLock {
      if check == nil {
        guard !closed, source.binding == binding, let latest, source.agrees(with: latest, x: x, y: y)
        else { throw SurfaceError.invalidClick }
      }
      return (bounds, generation)
    }
    let send: @MainActor () -> Void = { [self] in
      let stale: RTBoundResult = check == nil ? .finished(ok: false, down: 0) : .staleBeforeDown
      inputFailureStage = nil
      inputOcclusion = [:]
      guard source.displayBounds.isNull || source.displayBounds == CGDisplayBounds(displayID ?? windowDisplay)
      else { inputFailureStage = "source_display"; completion(stale); return }
      guard source.captureBounds.isNull || source.captureBounds == rect
      else { inputFailureStage = "source_capture"; completion(stale); return }
      let point = CGPoint(x:rect.minX+(CGFloat(x)+0.5)*rect.width/CGFloat(source.width),
                          y:rect.minY+(CGFloat(y)+0.5)*rect.height/CGFloat(source.height))
      guard rect.contains(point) else { inputFailureStage = "point_outside"; completion(.finished(ok: false, down: 0)); return }
      guard let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: point, mouseButton: .left),
        let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: point, mouseButton: .left)
      else { inputFailureStage = "event_source"; completion(.finished(ok: false, down: 0)); return }
      for event in [down, up] {
        event.setIntegerValueField(.eventSourceUserData, value: marker)
        event.flags = []
        if !desktop {
          event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(windowID))
          event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(windowID))
        }
        event.setIntegerValueField(.mouseEventClickState, value: 1)
      }
      // AppKit uses the bottom-left of the primary display, Quartz the top-left.
      let screenPoint = NSPoint(x: point.x, y: CGDisplayBounds(CGMainDisplayID()).height - point.y)
      guard CGPreflightScreenCaptureAccess() else { inputFailureStage = "permission_screen"; completion(.finished(ok: false, down: 0)); return }
      guard CGPreflightPostEventAccess() else { inputFailureStage = "permission_post"; completion(.finished(ok: false, down: 0)); return }
      let scope = mouseScopeFailure(rect, at: point)
      inputOcclusion = scope.1
      if let failure = scope.0 {
        inputFailureStage = failure
        completion(stale)
        return
      }
      if !desktop {
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else {
          inputFailureStage = "foreground"
          completion(stale)
          return
        }
        guard NSWindow.windowNumber(at: screenPoint, belowWindowWithWindowNumber: 0) == Int(windowID) else {
          inputFailureStage = "window_hit"
          completion(stale)
          return
        }
      }
      guard clickWindow == nil || foregroundWindow(at:point) == clickWindow else {
        inputFailureStage = "click_window"
        completion(stale)
        return
      }
      let route = workspace.isEmpty ? nil : taskWindow(at:point)
      let owner = route.flatMap { workspace[$0] }
      guard workspace.isEmpty || (owner != nil && (clickWindow == nil || clickWindow == route))
      else { inputFailureStage = "workspace_route"; completion(stale); return }
      let verified = check.flatMap { self.validatedSnapshot(source, check: $0) }
      let outcome: (Double, String?) = lock.withLock {
        guard !closed, ticket == generation else { return (0, "closed") }
        guard let latest else { return (0, "capture") }
        guard check == nil || verified?.sameCapture(as: latest) == true else { return (0, "bound_capture") }
        guard source.agrees(with: latest, x: x, y: y) else { return (0, "source_stale") }
        let at = CACurrentMediaTime()
        if let limit=deadline(), at >= limit { return (0, "deadline") }
        if let route, let owner {
          sendToTask(down,window:route,owner:owner)
          sendToTask(up,window:route,owner:owner)
          keyboardWindow = route
        } else {
          down.post(tap: .cghidEventTap)
          up.post(tap: .cghidEventTap)
        }
        return (at, nil)
      }
      if let failure = outcome.1 { inputFailureStage = failure }
      completion(outcome.0 > 0 ? .finished(ok: true, down: outcome.0) : stale)
    }
    // Keep MainActor authorization and posting in the same turn.
    if Thread.isMainThread {
      MainActor.assumeIsolated { send() }
    } else {
      DispatchQueue.main.async { send() }
    }
  }
}
#endif

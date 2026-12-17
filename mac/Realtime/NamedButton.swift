#if MIMI_REALTIME
    import AppKit
    import ApplicationServices

    /// Exact-title binding within the selected window, rechecked before input.
    @available(macOS 14, *)
    struct RTNamedButton: Sendable {
        let pid: Int32
        let title: String
        var buttonsOnly = true
        private var identifier: String { buttonsOnly ? "named_button" : "named_control" }

        private func attr(_ e: AXUIElement, _ key: String) -> CFTypeRef? {
            var value: CFTypeRef?
            guard AXUIElementCopyAttributeValue(e, key as CFString, &value) == .success else {
                return nil
            }
            return value
        }

        private func rect(_ element: AXUIElement) -> CGRect? {
            var origin = CGPoint.zero
            var size = CGSize.zero
            guard let p = attr(element, kAXPositionAttribute), let s = attr(element, kAXSizeAttribute),
                CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
                AXValueGetValue(p as! AXValue, .cgPoint, &origin),
                AXValueGetValue(s as! AXValue, .cgSize, &size),
                size.width > 0, size.height > 0
            else { return nil }
            return CGRect(origin: origin, size: size)
        }

        private var roles: [String] {
            buttonsOnly ? [kAXButtonRole] :
                [kAXButtonRole,kAXCheckBoxRole,kAXRadioButtonRole,"AXLink",kAXTextFieldRole]
        }

        private func matches(_ element: AXUIElement) -> Bool {
            guard let role = attr(element, kAXRoleAttribute) as? String, roles.contains(role),
                attr(element, kAXEnabledAttribute) as? Bool == true
            else { return false }
            let label = (attr(element, kAXTitleAttribute) as? String) ?? ""
            return (label.isEmpty ? attr(element, kAXDescriptionAttribute) as? String : label) == title
        }

        private func focused(_ app: AXUIElement, _ frame: RTFrame) -> AXUIElement? {
            guard let w = attr(app, kAXFocusedWindowAttribute), CFGetTypeID(w) == AXUIElementGetTypeID(),
                rect(w as! AXUIElement) == frame.captureBounds
            else { return nil }
            return (w as! AXUIElement)
        }

        enum Read<T> {
            case value(T), missing, failure
        }
        private typealias AttributeRead = Read<CFTypeRef>

        private func readAttr(_ element: AXUIElement, _ key: String) -> AttributeRead {
            var value: CFTypeRef?
            switch AXUIElementCopyAttributeValue(element, key as CFString, &value) {
            case .success:
                guard let value else { return .failure }
                return .value(value)
            case .noValue, .attributeUnsupported: return .missing
            default: return .failure
            }
        }

        private func typed<T>(_ element: AXUIElement, _ key: String) -> Read<T> {
            switch readAttr(element, key) {
            case .missing: return .missing
            case .failure: return .failure
            case .value(let raw):
                guard let value = raw as? T else { return .failure }
                return .value(value)
            }
        }

        enum Match {
            case absent, unobservable, ambiguous(RTMatchSummary), found(CGRect)
        }

        // Lazy reads avoid requiring control attributes on containers or
        // consulting a description when an explicit title is authoritative.
        func classify(role: Read<String>, label: @autoclosure () -> Read<String>,
                      detail: @autoclosure () -> Read<String>,
                      enabled: @autoclosure () -> Read<Bool>,
                      box: @autoclosure () -> CGRect?, within window: CGRect) -> Match {
            guard case .value(let role) = role else { return .unobservable }
            guard roles.contains(role) else { return .absent }
            let name: String
            switch label() {
            case .failure: return .unobservable
            case .value(let text) where !text.isEmpty: name = text
            default:
                switch detail() {
                case .failure: return .unobservable
                case .missing: return .absent
                case .value(let text): name = text
                }
            }
            guard name == title else { return .absent }
            guard case .value(let active) = enabled() else { return .unobservable }
            guard active else { return .absent }
            guard let bounds = box(), !bounds.isEmpty, window.contains(bounds) else { return .unobservable }
            return .found(bounds)
        }

        static func summarize(_ boxes: [CGRect], complete: Bool) -> Match {
            guard complete else { return .unobservable }
            guard let first = boxes.first else { return .absent }
            if boxes.count == 1 { return .found(first) }
            let keys = boxes.map { "\($0.minX),\($0.minY),\($0.width),\($0.height)" }.sorted()
            return .ambiguous(.init(count: boxes.count, lowerBound: false,
                                    signature: Data(keys.joined(separator: ";").utf8)))
        }

        static func descendants<T>(_ children: Read<[T]>) -> [T]? {
            switch children {
            case .missing: return []
            case .failure: return nil
            case .value(let elements): return elements
            }
        }

        private func unique(_ frame: RTFrame) -> Match {
            let app = AXUIElementCreateApplication(pid)
            guard let root = focused(app, frame) else { return .unobservable }
            var stack = [root]
            var seen = Set<AXUIElement>()
            var boxes = [CGRect]()
            while let element = stack.popLast() {
                guard seen.insert(element).inserted else { continue }
                switch classify(role: typed(element, kAXRoleAttribute),
                                label: typed(element, kAXTitleAttribute),
                                detail: typed(element, kAXDescriptionAttribute),
                                enabled: typed(element, kAXEnabledAttribute),
                                box: rect(element), within: frame.captureBounds) {
                case .found(let box): boxes.append(box)
                case .absent: break
                default: return .unobservable
                }
                let children: Read<[AXUIElement]> = typed(element, kAXChildrenAttribute)
                guard let elements = Self.descendants(children) else { return .unobservable }
                stack.append(contentsOf: elements)
            }
            return Self.summarize(boxes, complete: focused(app, frame).map { CFEqual($0, root) } ?? false)
        }

        private func validate(_ frame: RTFrame, _ command: RTCommand) -> Bool {
            let app = AXUIElementCreateApplication(pid)
            guard let window = focused(app, frame), case .found(let box) = unique(frame),
                let current = focused(app, frame), CFEqual(current, window) else { return false }
            let rect = frame.captureBounds
            let x = rect.minX + (Double(command.x) + 0.5) * rect.width / Double(frame.width)
            let y = rect.minY + (Double(command.y) + 0.5) * rect.height / Double(frame.height)
            var hit: AXUIElement?
            guard box.contains(CGPoint(x: x, y: y)),
                AXUIElementCopyElementAtPosition(app, Float(x), Float(y), &hit) == .success,
                let hit, matches(hit), self.rect(hit) == box, let owner = attr(hit, kAXWindowAttribute),
                CFEqual(owner, window)
            else { return false }
            return true
        }

        var adapter: RTVisualAdapter {
            RTVisualAdapter(
                id: identifier,
                description: "the unique enabled control named \(title) in the selected window",
                validate: { frame, command in validate(frame, command) }
            ) { frame in
                let box: CGRect
                switch unique(frame) {
                case .absent: return .absent
                case .unobservable: return .unobservable
                case .ambiguous(let summary): return .ambiguous(summary)
                case .found(let value): box = value
                }
                let frameBox = frame.captureBounds
                let sx = Double(frame.width) / frameBox.width
                let sy = Double(frame.height) / frameBox.height
                let bounds = CGRect(
                    x: (box.minX - frameBox.minX) * sx, y: (box.minY - frameBox.minY) * sy,
                    width: box.width * sx, height: box.height * sy)
                return .found(RTVisualTarget(
                    id: identifier, bounds: bounds, signature: Data(title.utf8),
                    actionKey: Data(title.utf8), evidence: .axBounds, detectedSeq: frame.seq))
            }
        }
    }
#endif

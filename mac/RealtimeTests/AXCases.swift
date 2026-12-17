#if MIMI_REALTIME && MIMI_FRAME_TESTS
import Foundation

@available(macOS 14, *)
enum AXCases {
    @MainActor static func run() {
        typealias Button = RTNamedButton
        let button = Button(pid: 0, title: "Save")
        let window = CGRect(x: 0, y: 0, width: 100, height: 80)
        let a = CGRect(x: 3, y: 4, width: 20, height: 10)
        let b = a.offsetBy(dx: 30, dy: 0)
        func node(_ label: Button.Read<String>, role: Button.Read<String> = .value("AXButton"),
                  enabled: Button.Read<Bool> = .value(true), box: CGRect? = nil,
                  control: Button? = nil) -> Button.Match {
            (control ?? button).classify(role: role, label: label, detail: .value("Save"),
                                         enabled: enabled, box: box, within: window)
        }
        guard case .found(let bounds) = node(.missing, box: a), bounds == a,
              case .absent = node(.value("save"), box: a),
              case .absent = node(.value("Save"), enabled: .value(false), box: a),
              case .absent = node(.missing, role: .value("AXCheckBox"), box: a),
              case .found = node(.missing, role: .value("AXCheckBox"), box: a,
                                 control: Button(pid: 0, title: "Save", buttonsOnly: false)),
              case .unobservable = node(.failure, box: a),
              case .unobservable = node(.missing, role: .failure, box: a),
              case .unobservable = node(.missing, enabled: .failure, box: a),
              case .unobservable = node(.missing),
              case .unobservable = node(.missing, box: a.offsetBy(dx: 100, dy: 0))
        else { fatalError("AX control evidence") }

        let leaf: [Int]? = Button.descendants(.missing)
        let failed: [Int]? = Button.descendants(.failure)
        guard leaf == [], failed == nil,
              case .absent = Button.summarize([], complete: true),
              case .found(let only) = Button.summarize([a], complete: true), only == a,
              case .unobservable = Button.summarize([a, b], complete: false),
              case .ambiguous(let pair) = Button.summarize([a, b], complete: true),
              case .ambiguous(let reversed) = Button.summarize([b, a], complete: true),
              case .ambiguous(let changed) = Button.summarize([a, a], complete: true),
              pair.count == 2, !pair.lowerBound, pair.signature == reversed.signature,
              pair.signature != changed.signature
        else { fatalError("AX traversal evidence") }
    }
}
#endif

import Foundation

@available(macOS 14.0, *)
enum RTBindingKind: String, Sendable {
    case visualRule = "visual_rule", template, axTitle = "ax_title"
}

/// Categorical, model-facing and audit-safe explanation of the last local
/// binding attempt. It contains counts and a reason tag only; never screen
/// text, target labels, coordinates or raw pixels.
@available(macOS 14, *)
struct RTBindingTrace: Sendable, Equatable {
    let reason: String
    let pixels: Int
    let components: Int
    let areaRejected: Int
    let fillRejected: Int
    let aspectRejected: Int
    let accepted: Int

    var summary: String {
        "reason=\(reason) matched_pixels=\(pixels) components=\(components) "
            + "area_rejected=\(areaRejected) fill_rejected=\(fillRejected) "
            + "aspect_rejected=\(aspectRejected) accepted=\(accepted)"
    }

    func withReason(_ reason: String) -> RTBindingTrace {
        .init(reason: reason, pixels: pixels, components: components,
              areaRejected: areaRejected, fillRejected: fillRejected,
              aspectRejected: aspectRejected, accepted: accepted)
    }
}

/// Declarative predicates chosen by the semantic producer. Coordinates here
/// are fractions of the authorized view, independent of encoder resolution.
@available(macOS 14, *)
struct RTVisualRule: Sendable, Equatable, Decodable {
    enum Metric: String, Decodable { case chroma, luminance, rgbDistance }
    enum Trigger: String, Decodable { case once, appearance, replacement, relocation }
    enum Missing: String, Decodable { case wait, review, advance }
    let equivalentPair: Bool?
    let metric: Metric
    let range: [Double]
    let reference: [Double]?
    let area: [Double]
    let fill: [Double]?
    let aspect: [Double]?
    let region: [Double]
    let trigger: Trigger
    let missing: Missing
    var recurring: Bool { trigger != .once }

    static let schema: [String:Any] = {
        func vector(_ length:Int, _ description:String) -> [String:Any] {
            ["type":"array","items":["type":"number"],"minItems":length,"maxItems":length,
             "description":description]
        }
        let properties: [String:Any] = [
            "equivalentPair":["type":"boolean","description":"True only if exactly two disconnected regions are interchangeable for the same action. Otherwise require uniqueness."],
            "metric":["type":"string","enum":["chroma","luminance","rgbDistance"]] as [String:Any],
            "reference":vector(3,"RGB of the target color in 0..1. Required only for rgbDistance; sample it from the target object on the latest image."),
            "range":vector(2,"Inclusive min,max in 0..1. Chroma = max minus min RGB (0 gray, 1 saturated). Luminance is 0..1. rgbDistance = maximum per-channel distance from reference (0 same, 1 opposite). Use a generous range for solid colors; anti-aliasing and color profiles shift edge pixels."),
            "area":vector(2,"Optional min,max component area divided by the search region's pixel area (not object area or full screen). Omit for any area; prefer wide bounds when size varies."),
            "fill":vector(2,"Optional min,max foreground fraction of the component bounding box. Omit when round or irregular shapes alternate."),
            "aspect":vector(2,"Optional min,max width divided by height. Omit when shape or orientation varies."),
            "region":vector(4,"Optional normalized left,top,right,bottom search extent. Omit for the whole authorized view; specify only to exclude lookalikes outside the intended area."),
            "trigger":["type":"string","enum":["once","appearance","replacement","relocation"],
                "description":"appearance requires disappearance before another activation; replacement also allows new intrinsic appearance; relocation also treats position changes as new. Repeat only when explicitly requested."] as [String:Any],
            "missing":["type":"string","enum":["wait","review","advance"],
                "description":"wait for reappearance, review an uncertain binding, or advance after a delivered recurring action and verified absence."] as [String:Any]]
        return ["type":"object","properties":properties,"additionalProperties":false,
                "required":["metric","range","trigger","missing"]]
    }()

    static let predicateSchema: [String:Any] = {
        var result = schema
        let policy = ["trigger", "missing"]
        result["properties"] = (schema["properties"] as! [String:Any]).filter { !policy.contains($0.key) }
        result["required"] = (schema["required"] as! [String]).filter { !policy.contains($0) }
        return result
    }()

    static func parsePredicate(_ object: Any, trigger: Trigger, missing: Missing) throws -> RTVisualRule {
        guard var fields = object as? [String:Any], fields["trigger"] == nil, fields["missing"] == nil
        else { throw Invalid.rule }
        fields["trigger"] = trigger.rawValue
        fields["missing"] = missing.rawValue
        return try parse(fields)
    }

    static func parse(_ object: Any) throws -> RTVisualRule {
        guard var fields = object as? [String:Any],
              let allowed = schema["properties"] as? [String:Any],
              Set(fields.keys).isSubset(of:allowed.keys), !fields.values.contains(where: { $0 is NSNull })
        else { throw Invalid.rule }
        // Area and search region are optional. Omitting them means any
        // component and the whole authorized view, which avoids forcing the
        // semantic producer to guess pixel fractions it cannot observe.
        if fields["area"] == nil { fields["area"] = [0.0, 1.0] }
        if fields["region"] == nil { fields["region"] = [0.0, 0.0, 1.0, 1.0] }
        let r = try JSONDecoder().decode(Self.self, from:JSONSerialization.data(withJSONObject:fields))
        func interval(_ pair:[Double], max:Double = 1) -> Bool {
            pair.count == 2 && pair[0] >= 0 && pair[0] <= pair[1] && pair[1] <= max
        }
        guard interval(r.range), interval(r.area), r.area[1] > 0,
              r.fill.map({ interval($0) }) ?? true,
              r.aspect.map({ interval($0,max:.greatestFiniteMagnitude) && $0[1] > 0 }) ?? true,
              r.region.count == 4, r.region.allSatisfy({ (0...1).contains($0) }),
              r.region[0] < r.region[2], r.region[1] < r.region[3],
              (r.metric == .rgbDistance) == (r.reference != nil),
              r.reference.map({ $0.count == 3 && $0.allSatisfy { (0...1).contains($0) } }) ?? true,
              r.recurring || r.missing != .advance else { throw Invalid.rule }
        return r
    }
    enum Invalid: Error { case rule }
}

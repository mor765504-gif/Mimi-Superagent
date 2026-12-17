#if MIMI_REALTIME && MIMI_FRAME_TESTS
import AppKit

@main struct ControlsTests {
    @MainActor static func main() {
        guard #available(macOS 14, *) else { fatalError("Requires macOS 14") }
        _ = NSApplication.shared
        var events = RTBeamEvents()
        for id in 1...3 {
            precondition(events.accept(["kind":"post","action_id":id,"op":"click"]).isEmpty)
        }
        precondition(events.accept(["kind":"receipt","action_id":3,"ok":true]).isEmpty)
        precondition(events.accept(["kind":"receipt","action_id":2,"ok":false]).isEmpty)
        let trail = events.accept(["kind":"receipt","action_id":1,"ok":true])
        precondition(trail.compactMap { $0["action_id"] as? Int } == [1,1,3,3])
        precondition(events.accept(["kind":"receipt","action_id":1,"ok":true]).isEmpty)
        let audit = RTSessionAudit()
        audit.record(["kind":"request_started","cause":"initial","request_id":1,"title":"private-title","key":"secret"])
        audit.record(["kind":"frame","pixels":Data([1])])
        let exported = try! JSONSerialization.jsonObject(with:audit.data()) as! [String:Any]
        let rows = exported["events"] as! [[String:Any]]
        precondition(rows.count == 1 && audit.starts == 1 && rows[0]["cause"] as? String == "initial")
        precondition(rows[0]["key"] == nil && rows[0]["title"] == nil)
        // F13 Stage A fixtures. Real D/E producer coverage is a separate run.
        let task = UUID().uuidString
        let fixture = RTSessionAudit()
        let eventsToExport: [[String:Any]] = [
            ["kind":"request_started","task_id":task,"request_id":4,"demand_id":2,"role":"owner",
             "cause":"initial","requested_effort":"none","title":"private","key":"private"],
            ["kind":"semantic_registered","request_id":4,"plan_kind":"target_plan","recurring_steps":1],
            ["kind":"step_registered","request_id":4,"step":0,"intent_id":5,"trigger":"replacement",
             "binding":"visual_rule","target_id":"private","callID":"private","arguments":["private"]],
            ["kind":"post","intent_id":5,"action_id":6,"instance_id":7,"solve_id":8,"solve_seq":9,
             "validated_seq":10,"dependency":3,"method":"slq","local":true,"x":22,"y":17,"mask":Data([1])],
            ["kind":"receipt","action_id":6,"level":"L1","delivery":"delivered","ok":true],
            ["kind":"feedback","action_id":6,"level":"L3"],
            ["kind":"stopped","reason":"done"],
            ["kind":"drain_finished","missing_reports":1,"network_expired":true],
            ["kind":"review_queued","cause":"private","role":"private","trigger":"private",
             "method":"private","task_id":"private","step":false,"intent_id":-1,"seq":1.5,
             "local":1,"at":Double.infinity,"request_id":true,"count":Double.nan,"ok":0]
        ]
        for event in eventsToExport { fixture.record(event) }
        let data = try! fixture.data()
        let second = try! fixture.data()
        precondition(data == second && fixture.starts == 1)
        let envelope = try! JSONSerialization.jsonObject(with:data) as! [String:Any]
        let trace = envelope["events"] as! [[String:Any]]
        precondition(envelope["version"] as? Int == 2 && envelope["starts"] as? Int == 1)
        precondition(trace.count == eventsToExport.count && trace[8].count == 1)
        precondition(trace[0]["task_id"] as? String == task.lowercased() && trace[0]["demand_id"] as? Int == 2)
        precondition(trace[1]["trigger"] == nil && trace[2]["trigger"] as? String == "replacement")
        precondition(trace[3]["method"] as? String == "slq" && trace[3]["validated_seq"] as? Int == 10)
        precondition(trace[4]["level"] as? String == "L1" && trace[5]["level"] as? String == "L3")
        precondition(trace[7]["missing_reports"] as? Int == 1)
        for row in trace {
            for key in ["title","key","arguments","target_id","callID","x","y","mask"] {
                precondition(row[key] == nil)
            }
        }
        precondition(!String(decoding:data,as:UTF8.self).contains("private"))
        if let path = ProcessInfo.processInfo.environment["MIMI_F13_AUDIT_PATH"] {
            try! data.write(to:URL(fileURLWithPath:path), options:.withoutOverwriting)
        }
        let keyboard = RTSessionAudit()
        keyboard.record(["kind":"receipt","keyboard_failure":"focus_guard","text":"sensitive"])
        keyboard.record(["kind":"receipt","keyboard_failure":"sensitive"])
        let safe = String(decoding:try! keyboard.data(),as:UTF8.self)
        precondition(safe.contains("focus_guard") && !safe.contains("sensitive"))
        AXCases.run()
        RTControls.smokeTest()
        print("ControlsTests PASS")
    }
}
#endif

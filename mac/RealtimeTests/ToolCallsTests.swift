#if MIMI_REALTIME
import Foundation

@main
struct ToolCallsTests {
    typealias Dict = [String:Any]
    static func main() throws {
        guard #available(macOS 14.0, *) else { fatalError("Requires macOS 14") }
        try run()
    }

    @available(macOS 14.0, *)
    static func run() throws {
        func plan(_ steps: [Dict]) throws -> [RTCommand] {
            let bytes = try JSONSerialization.data(withJSONObject:["steps":steps])
            return try RTToolStream.plan(id:"p",arguments:String(decoding:bytes,as:UTF8.self))
        }
        func invalid(_ steps: [Dict]) {
            precondition((try? plan(steps)) == nil)
        }
        let predicate: Dict = ["metric":"chroma","range":[0.35,1],"area":[0.005,0.4],"region":[0,0,1,1]]
        let visual: Dict = ["description":"spot","binding":"visual_rule","predicate":predicate]
        let step: Dict = ["target":visual,"operation":"click","trigger":"replacement",
                          "on_missing":"advance","on_ambiguous":"review"]
        var rule = predicate
        rule["trigger"] = "replacement"
        rule["missing"] = "advance"
        let legacy = try plan([["title":"spot","operation":"click","rule":rule]])
        let modern = try plan([step])
        precondition(legacy == modern && modern[0].bindingKind == .visualRule)
        // Area and search region are optional. Omitting them must decode to
        // the documented defaults instead of forcing a guessed pixel fraction.
        let minimal = try RTVisualRule.parse(["metric":"chroma","range":[0.35,1],
                                              "trigger":"once","missing":"review"])
        precondition(minimal.area == [0,1] && minimal.region == [0,0,1,1])
        let minimalStep: Dict = ["target":["description":"spot","binding":"visual_rule",
                                           "predicate":["metric":"chroma","range":[0.35,1]]],
                                 "operation":"click","trigger":"once","on_missing":"review",
                                 "on_ambiguous":"review"]
        let minimalPlan = try plan([minimalStep])
        precondition(minimalPlan[0].rule == minimal)
        let distance = try RTVisualRule.parse(["metric":"rgbDistance","reference":[0,1,0],
                                               "range":[0,0.3],"trigger":"once","missing":"review"])
        precondition(distance.reference == [0,1,0] && distance.area == [0,1] && distance.region == [0,0,1,1])
        invalid([["target":["description":"spot","binding":"visual_rule","predicate":["metric":"chroma"]],
                  "operation":"click","trigger":"once","on_missing":"review","on_ambiguous":"review"]])
        invalid([["target":["description":"spot","binding":"visual_rule",
                            "predicate":["metric":"rgbDistance","range":[0,0.3]]],
                  "operation":"click","trigger":"once","on_missing":"review","on_ambiguous":"review"]])
        func replacing(_ input: Dict, _ key: String, _ value: Any) -> Dict {
            var copy = input
            copy[key] = value
            return copy
        }
        for target in [replacing(visual,"predicate",Dict()),replacing(visual,"predicate",rule),
                       replacing(visual,"box",[1,2,3,4]),replacing(visual,"exact_title","x"),
                       replacing(visual,"description"," "),replacing(visual,"extra",true)] {
            invalid([replacing(step,"target",target)])
        }
        for (key,value) in [("operation","rightClick"),("title","legacy"),("on_ambiguous","wait"),("extra","x")] {
            invalid([replacing(step,key,value)])
        }
        let template: Dict = ["description":"icon","binding":"template","box":[1,2,3,4]]
        let once: Dict = ["target":template,"operation":"doubleClick","trigger":"once",
                          "on_missing":"review","on_ambiguous":"review"]
        let ax: Dict = ["description":"button","binding":"ax_title","exact_title":" Go "]
        let named = replacing(once,"target",ax)
        let button = try plan([named])[0]
        precondition(button.text == " Go " && button.targetDescription == "button" && button.bindingKind == .axTitle)
        let icon = try plan([once])[0]
        precondition(icon.bindingKind == .template && icon.box == [1,2,3,4])
        invalid([replacing(once,"target",replacing(template,"box",[true,2,3,4] as [Any]))])
        invalid([replacing(named,"trigger","appearance")])
        invalid([replacing(once,"on_missing","wait")])
        invalid([replacing(once,"expected",rule)])
        invalid([replacing(step,"on_missing","wait"),once])
        invalid([replacing(once,"operation","verify")])
        let root = replacing(replacing(once,"after",[Int]()),"releaseOnDelivery",true)
        let join = replacing(named,"after",[1,2])
        let graph = try plan([join,root,root])
        precondition(graph[0].after == [1,2])
        invalid([replacing(join,"after",[1,1]),root])
        invalid([replacing(root,"after",[1]),replacing(root,"after",[0])])
        invalid([replacing(join,"after",[2]),root])
        let terminal = replacing(replacing(step,"after",[Int]()),"finishOnCondition",true)
        invalid([terminal,root])
        invalid([terminal,once])
        invalid([replacing(root,"finishOnCondition",true),root])
        let condition = replacing(replacing(rule,"trigger","once"),"missing","review")
        invalid([replacing(root,"expected",condition)])
        invalid([replacing(once,"expected",replacing(condition,"missing","advance"))])
        let checked = try plan([replacing(once,"expected",condition),named])
        precondition(checked[0].expected?.trigger == .once && checked[1].after == [0])
        func call(_ name: String, _ args: String, _ index: Any = 0, _ id: String = "a") -> Dict {
            ["index":index,"id":id,"type":"function","function":["name":name,"arguments":args]]
        }
        func event(_ calls: [Dict], _ reason: Any = "tool_calls") -> Dict {
            ["choices":[["index":0,"delta":["tool_calls":calls],"finish_reason":reason] as Dict]]
        }
        func batch(_ calls: [Dict]) throws -> [RTCommand] {
            var stream = RTToolStream()
            return try stream.feed(event(calls)) ?? []
        }
        func rejected(_ calls: [Dict]) {
            do { _ = try batch(calls); fatalError("accepted malformed batch") } catch {}
        }
        func program(_ code: String) -> Dict {
            let data = try! JSONEncoder().encode(["code":code,"description":"Offline"])
            return call("run_code",String(decoding:data,as:UTF8.self))
        }
        precondition(RTToolStream.tools.count == 11 && JSONSerialization.isValidJSONObject(RTToolStream.tools))
        var stream = RTToolStream()
        let partial = try stream.feed(event([call("type",#"{"text":"中\uD83"#,1,"b"),
                                             call("cl",#"{"x":1,"#,0,"a")],NSNull()))
        precondition(partial == nil)
        let result = try stream.feed(event([call("ick",#""y":2}"#,0,"1"),
                                            call("Text",#"D\uDE80"}"#,1,"2")]))
        precondition(result == [RTCommand(op:"click",x:1,y:2,callID:"a1"),
                                RTCommand(op:"typeText",text:"中🚀",callID:"b2")])
        let usage = try stream.feed(["choices":[Dict](),"usage":["total_tokens":42]])
        precondition(usage == nil)
        do { _ = try stream.feed(event([])); fatalError("replay") } catch {}
        let code = #"""
        await window.click([1,2]);
        await window.click([3,4],{"clickCount":2});
        await window.click([5,6],{"mouseButton":"right"});
        await window.mouseMove([7,8]);
        await window.drag([1,2],[3,4]);
        await window.scroll({"x":1,"y":2,"deltaLinesX":0,"deltaLinesY":-2});
        await window.typeText("a); \"中文\"");
        await window.pressKey("Tab", ["shift"]);
        """#
        let actions = try batch([program(code),call("done","{}",1,"end")])
        precondition(actions.map(\.op) == ["click","doubleClick","rightClick","move","drag","scroll","typeText","pressKey","done"])
        precondition(actions[4].y2 == 4 && actions[5].dy == -2 && actions[6].text == "a); \"中文\"" && actions[7].modifiers == ["shift"])
        let point = #"{"x":1,"y":2}"#
        let independent = try RTToolStream.decode(id:"f",name:"click",arguments:#"{"x":1,"y":2,"dispatch":"independent_last"}"#)
        precondition(independent[0].independentClick)
        rejected([call("click",#"{"x":1,"y":2,"dispatch":"anything"}"#)])
        rejected([call("move",#"{"x":1,"y":2,"dispatch":"independent"}"#)])
        let direct = try batch([call("click",point),call("doubleClick",point,1,"b"),call("rightClick",point,2,"c"),
            call("scroll",#"{"x":1,"y":2,"dx":-1,"dy":0}"#,3,"d"),call("move",point,4,"e"),
            call("drag",#"{"x":1,"y":2,"x2":3,"y2":4}"#,5,"f"),call("typeText",#"{"text":"字"}"#,6,"g"),
            call("pressKey",#"{"key":"Tab"}"#,7,"h"),call("click",point,8,"i"),call("stop","{}",9,"j")])
        precondition(direct.count == 10 && direct.last?.op == "stop")
        for args in [#"{"x":true,"y":2}"#,#"{"x":1,"\u0078":2,"y":2}"#,#"{"x":1.0,"y":2}"#,
                     #"{"x":01,"y":2}"#,point+"{}", "{}",String(repeating:" ",count:65537)] {
            rejected([call("click",args)])
        }
        for bad in ["window.click([1,2])","await window.click([1,2]); eval(1)",
                    "await app.typeText(1)", "await window.click([true,2])", "await window.click([1,2],{relative:true})",
                    "await window.click([1,2]); await window.pressKey('Tab')"] {
            rejected([program(bad)])
        }
        let series = try batch([program(String(repeating:"await window.click([1,2]);",count:41))])
        precondition(series.count == 41)
        let calls = try batch((0..<42).map { call("click",point,$0,"item\($0)") })
        precondition(calls.count == 42)
        let text = String(repeating:"文",count:25000)
        let longText = try batch([call("typeText", #"{"text":"\#(text)"}"#)])
        precondition(longText.first?.text == text)
        let scroll = try batch([call("scroll",#"{"x":0,"y":0,"dx":-50,"dy":100}"#)])
        precondition(scroll.first?.dy == 100)
        rejected([call("scroll",#"{"x":0,"y":0,"dx":2147483648,"dy":1}"#)])
        rejected([call("click",point,false)])
        rejected([call("done","{}",1)])
        rejected([call("click",point),call("stop","{}",1)])
        rejected([call("click",point),call("stop","{}",0,"b")])
        rejected([call("stop","{}"),call("click",point,1,"b")])
        rejected([call("typeText",#"{"text":"\uD800"}"#)])
        var broken = RTToolStream()
        do { _ = try broken.feed(event([call("click",point)],"length")); fatalError("length") } catch {}
        do { _ = try broken.feed(event([])); fatalError("retry") } catch {}
        print("RTToolStream offline PASS")
    }
}
#endif

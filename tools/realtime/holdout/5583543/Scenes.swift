import AppKit
import WebKit
func logEvent(_ s:String) { print(ProcessInfo.processInfo.systemUptime,s); fflush(stdout) }
final class Board:NSView {
    var turn=0
    var tiles=[CGRect]()
    var selected=0
    func next() {
        tiles=[]
        selected=Int.random(in:0..<3)
        while tiles.count<3 {
            let r=CGRect(x:Int.random(in:24...500),y:Int.random(in:24...316),width:56,height:56)
            if !tiles.contains(where:{$0.intersects(r.insetBy(dx:-8,dy:-8))}) {tiles.append(r)}
        }
        needsDisplay=true
    }
    override func draw(_ dirtyRect:NSRect){
        NSColor.darkGray.setFill();bounds.fill()
        if turn==4 { ("完成" as NSString).draw(at:NSPoint(x:240,y:170),withAttributes:[.font:NSFont.systemFont(ofSize:42),.foregroundColor:NSColor.white]);return }
        for (i,r) in tiles.enumerated() {
            (i==selected ? NSColor.yellow : (i+turn)%2==0 ? NSColor.magenta : NSColor.blue).setFill()
            if (i+turn)%2==0 {NSBezierPath(ovalIn:r).fill()} else { r.fill() }
        }
    }
    override func mouseDown(with e:NSEvent) {
        let p=convert(e.locationInWindow,from:nil)
        let r=tiles[selected]
        let hit=turn<4 && ((selected+turn)%2==0 ? NSBezierPath(ovalIn:r).contains(p) : r.contains(p))
        logEvent("turn \(turn) hit \(hit)")
        if hit {turn+=1;next()}
    }
}
final class Listener:NSObject,WKScriptMessageHandler {
    func userContentController(_ c:WKUserContentController,didReceive m:WKScriptMessage){if let s=m.body as? String {logEvent(s)}}
}
let app=NSApplication.shared
app.setActivationPolicy(.regular)
let win=NSWindow(contentRect:NSRect(x:0,y:0,width:600,height:420),styleMask:[.titled,.closable],backing:.buffered,defer:false)
win.isReleasedWhenClosed=false
win.title="Exercise"
let listener=Listener()
if CommandLine.arguments.last=="web" {
    let cfg=WKWebViewConfiguration()
    cfg.userContentController.add(listener,name:"record")
    let web=WKWebView(frame:win.contentView!.bounds,configuration:cfg)
    win.contentView=web
    let options=["配送","自提"].shuffled().map{"<button onclick='selectOption(this)'>\($0)</button>"}.joined()
    web.loadHTMLString("""
    <meta charset=utf-8><style>body{margin:55px;font:26px system-ui}button{font-size:26px;margin:10px;padding:14px 30px} .chosen{background:#2263bd;color:white}</style>
    <h2>取货方式</h2>\(options)<hr><button id=ok disabled onclick="send('confirm '+choice);document.body.innerText='已确认：'+choice">确认</button>
    <script>let choice;function send(s){window.webkit.messageHandlers.record.postMessage(s)}function selectOption(b){choice=b.innerText;send(choice);document.querySelectorAll('button').forEach(x=>x.className='');b.className='chosen';document.getElementById('ok').disabled=false}</script>
    """,baseURL:nil)
} else {
    let board=Board(frame:win.contentView!.bounds);board.next();win.contentView=board
}
win.center();win.makeKeyAndOrderFront(nil);app.activate(ignoringOtherApps:true)
NSEvent.addLocalMonitorForEvents(matching:.leftMouseDown){ e in
    logEvent("down \(e.cgEvent?.getIntegerValueField(.eventSourceUnixProcessID) ?? -1)")
    return e
}
logEvent("ready \(ProcessInfo.processInfo.processIdentifier) \(win.windowNumber)")
app.run()

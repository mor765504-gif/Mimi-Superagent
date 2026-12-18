import AppKit

// Corrected rerun harness for the green-distractor task. The archived
// 96f6c9e/Scenes.swift forgot to install Board; this source keeps an explicit
// self-check so the same omission cannot silently produce a blank window.
func logEvent(_ s: String) {
    print(ProcessInfo.processInfo.systemUptime, s)
    fflush(stdout)
}

final class Board: NSView {
    var turn = 0
    var tiles = [CGRect]()
    var selected = 0

    func next() {
        tiles = []
        selected = Int.random(in: 0..<3)
        while tiles.count < 3 {
            let size = Int.random(in: 48...72)
            let r = CGRect(x: Int.random(in: 24...500), y: Int.random(in: 24...316),
                           width: size, height: size)
            if !tiles.contains(where: { $0.intersects(r.insetBy(dx: -8, dy: -8)) }) {
                tiles.append(r)
            }
        }
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.darkGray.setFill()
        bounds.fill()
        if turn == 4 {
            ("已完成" as NSString).draw(at: NSPoint(x: 220, y: 170),
                withAttributes: [.font: NSFont.systemFont(ofSize: 42), .foregroundColor: NSColor.white])
            return
        }
        for (i, r) in tiles.enumerated() {
            (i == selected ? NSColor.green : (i + turn) % 2 == 0 ? NSColor.red : NSColor.blue).setFill()
            if (i + turn) % 2 == 0 { NSBezierPath(ovalIn: r).fill() } else { r.fill() }
        }
    }

    override func mouseDown(with e: NSEvent) {
        let p = convert(e.locationInWindow, from: nil)
        let r = tiles[selected]
        let hit = turn < 4 && ((selected + turn) % 2 == 0 ? NSBezierPath(ovalIn: r).contains(p) : r.contains(p))
        logEvent("turn \(turn) hit \(hit)")
        if hit {
            turn += 1
            next()
        }
    }
}

if CommandLine.arguments.contains("--self-check") {
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 420),
                       styleMask: [.titled, .closable], backing: .buffered, defer: false)
    let board = Board(frame: win.contentView!.bounds)
    board.next()
    win.contentView = board
    precondition(board.tiles.count == 3 && board.tiles.indices.contains(board.selected))
    precondition(win.contentView === board, "Board was not installed as the content view")
    precondition(board.bounds.contains(board.tiles[board.selected]), "selected tile is outside the board")
    print("selfcheck ok tiles=3 selected=\(board.selected)")
    exit(0)
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 420),
                   styleMask: [.titled, .closable], backing: .buffered, defer: false)
win.isReleasedWhenClosed = false
win.title = "Exercise"
let board = Board(frame: win.contentView!.bounds)
board.next()
win.contentView = board
win.center()
win.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
NSEvent.addLocalMonitorForEvents(matching: .leftMouseDown) { e in
    logEvent("down \(e.cgEvent?.getIntegerValueField(.eventSourceUnixProcessID) ?? -1)")
    return e
}
precondition(win.contentView === board && board.tiles.count == 3)
logEvent("ready \(ProcessInfo.processInfo.processIdentifier) \(win.windowNumber) board=green tiles=3")
app.run()

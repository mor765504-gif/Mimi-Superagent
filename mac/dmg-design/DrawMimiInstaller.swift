import AppKit
let W:CGFloat = 680, H:CGFloat = 390
let bmp = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:Int(W*2),pixelsHigh:Int(H*2),bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
bmp.size = NSSize(width:W,height:H)
let canvas = NSGraphicsContext(bitmapImageRep:bmp)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = canvas
func rgb(_ hex:Int, _ a:CGFloat = 1) -> NSColor { NSColor(srgbRed:CGFloat((hex>>16)&255)/255,green:CGFloat((hex>>8)&255)/255,blue:CGFloat(hex&255)/255,alpha:a) }
func rr(_ x:CGFloat,_ top:CGFloat,_ w:CGFloat,_ h:CGFloat,_ r:CGFloat,_ fill:NSColor,_ line:NSColor?=nil) {
 let p=NSBezierPath(roundedRect:NSRect(x:x,y:H-top-h,width:w,height:h),xRadius:r,yRadius:r)
 fill.setFill();p.fill()
 if let line {line.setStroke();p.lineWidth=1;p.stroke()}
}
func centered(_ string:String,_ top:CGFloat,_ font:NSFont,_ color:NSColor) {
 let t=NSAttributedString(string:string,attributes:[.font:font,.foregroundColor:color])
 let s=t.size()
 t.draw(at:NSPoint(x:(W-s.width)/2,y:H-top-s.height))
}
NSGradient(starting:rgb(0xF9FBFF),ending:rgb(0xE4EDFF))!.draw(in:NSRect(x:0,y:0,width:W,height:H),angle:275)
rr(282,23,116,24,12,rgb(0xFFFFFF,0.80),rgb(0xBACDF3))
centered("ALPHA  ·  MACOS",28,NSFont.monospacedSystemFont(ofSize:10,weight:.semibold),rgb(0x214EAD))
centered("秘秘 Mimi",61,NSFont.systemFont(ofSize:34,weight:.bold),rgb(0x132647))
centered("你的工作，由你掌控。",110,NSFont.systemFont(ofSize:14,weight:.medium),rgb(0x516483))
rr(125,159,174,131,24,rgb(0xFFFFFF,0.77),rgb(0xD0DDF5))
rr(381,159,174,131,24,rgb(0xFFFFFF,0.77),rgb(0xD0DDF5))
let line=NSBezierPath();line.lineWidth=2.5;line.lineCapStyle = .round;line.lineJoinStyle = .round
line.move(to:NSPoint(x:316,y:H-212));line.line(to:NSPoint(x:363,y:H-212))
line.move(to:NSPoint(x:355,y:H-220));line.line(to:NSPoint(x:363,y:H-212));line.line(to:NSPoint(x:355,y:H-204))
rgb(0x386CE7).setStroke();line.stroke()
centered("将 Mimi 拖到 Applications",310,NSFont.systemFont(ofSize:16,weight:.semibold),rgb(0x132647))
centered("Drag Mimi to Applications",338,NSFont.systemFont(ofSize:12,weight:.medium),rgb(0x516483))
NSGraphicsContext.restoreGraphicsState()
try bmp.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:CommandLine.arguments[1]))

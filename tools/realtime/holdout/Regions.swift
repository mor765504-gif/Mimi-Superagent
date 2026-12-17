import Foundation

// Offline component falsification only. No language model or input execution.
@main struct Regions {
    @available(macOS 14, *)
    static func check() throws {
        let rule = try RTVisualRule.parse(["metric":"rgbDistance","reference":[1,0,0],
            "range":[0,0.25],"area":[0.001,0.3],"region":[0,0,1,1],
            "trigger":"replacement","missing":"review"] as [String:Any])
        var failures = 0
        for scale in [1,2,3] {
            let w = 192*scale, h = 128*scale, stride = w*4+12, binding = UUID()
            var detector: RTRegionBinding?
            for i in 0..<60 {
                let shape = i%4
                let duplicate = i%5 == 1, absent = i%5 == 2
                let dx = 28+(i*13)%36, dy = 28+(i*17)%68
                func inside(_ x:Int,_ y:Int)->Bool {
                    let u=x-dx,v=y-dy,r=u*u+v*v
                    switch shape {
                    case 0: return r >= 81 && r <= 400
                    case 1: return abs(u)<18 && abs(v)<20 && (u < -7 || v > 8)
                    case 2: return abs(u)+abs(v)<20
                    default: return 4*u*u+v*v<=400
                    }
                }
                var bytes=Data(repeating:255,count:h*stride)
                for y in 0..<h { for x in 0..<w {
                    let j = y*stride+4*x, a=x/scale, b=y/scale
                    let bg=UInt8(25+(a*7+b*3)%120)
                    bytes[j]=bg;bytes[j+1]=bg;bytes[j+2]=bg
                    if (a-151)*(a-151)+(b-74)*(b-74)<400 {bytes[j]=250;bytes[j+1]=205}
                    if (!absent && inside(a,b)) || (duplicate && inside(a-64,b)) {
                        bytes[j]=UInt8(a%40);bytes[j+1]=UInt8(b%50);bytes[j+2]=UInt8(210+a%46)
                    }
                }}
                let f=RTFrame.fixture(seq:i+1,shown:Double(i+1),width:w,height:h,binding:binding,stride:stride,pixels:bytes)
                if detector == nil { detector=RTRegionBinding(rule:rule,source:f,anchor:nil,workspace:false) }
                switch detector!.detect(f) {
                case .found(let t) where !duplicate && !absent:
                    let job=RTSpatialJob(stamp:.init(id:binding,revision:1,geometry:1),sample:f,target:t,epoch:i,dependency:nil,previous:nil,adapterToken:binding,instanceID:i,solveID:i,solveSeq:f.seq)
                    guard let p=job.compute(),p.method == .slq,inside(p.x/scale,p.y/scale) else { failures+=1;continue }
                case .ambiguous where duplicate, .absent where absent: break
                default: failures+=1
                }
            }
        }
        print("180 synthetic cases, failures",failures)
        if failures != 0 { exit(1) }
    }
    static func main() throws { if #available(macOS 14,*) {try check()} else {exit(2)} }
}

import Foundation
import CoreGraphics

// Offline regression fixtures. The full source screenshots stay outside the app.
// These include calibration crops, so they cannot measure unseen-table accuracy.
@main struct VerifyVision {
    static func main() throws {
        setbuf(stdout,nil)
        let base=URL(fileURLWithPath:CommandLine.arguments[1])
        let vision=try BoardVision(url:URL(fileURLWithPath:"glyphs.json"))
        var total=0
        let cases:[(String,[[Int]],[String],[[Int]])]=[
            ("22.12.47",[[0,55,206,437],[186,0,560,128],[739,57,270,435]],
             ["7s4p6z4m6z","2z9m5z9s8s","3z8p5m6z"],[[],[],[]]),
            ("22.14.59",[[0,55,197,437],[182,0,554,120],[736,57,182,435]],
             ["9p1p9s9s4p6p","5z6m0s2z1z5m","5z9m8s2z6z5z"],[[5],[],[]]),
            ("22.17.35",[[0,55,196,437],[182,0,554,120],[736,57,182,445]],
             ["3s5z5s6z","3z2m7m","9m6z"],[[],[],[]]),
            ("22.16.22",[[0,209,390,468],[385,0,540,264],[920,210,426,448]],
             ["9p1p9s9s4p6p5p9m4s7p7s9p7z2p6p","5z6m0s2z1z5m1s8s1p3z3m6m9m5s1s4p",
              "5z9m8s2z6z5z3s6p7s7z9s1m7z9m1s4z"],[[5],[12],[]])
        ]
        for (stamp,rects,expected,marks) in cases {
            let file=base.appendingPathComponent("Screenshot 2026-12-26 at "+stamp+".png")
            guard let shot=Rivers.load(file) else {throw CocoaError(.fileNoSuchFile)}
            for (i,r) in rects.enumerated() {
                let area=CGRect(x:r[0],y:r[1],width:r[2],height:r[3])
                let image=Rivers.upright(shot.cropping(to:area)!,angle:Rivers.angles[i],index:i)!
                guard let matches=try? vision.extract(image,i) else {print("Rejected",stamp,i);exit(1)}
                let codes=matches.map(\.code).joined()
                let rotations=matches.indices.filter{matches[$0].rotated}
                guard codes==expected[i],rotations==marks[i] else {
                    print("Unexpected",stamp,i,codes,rotations)
                    exit(1)
                }
                total+=matches.count
                print(stamp,i,codes,rotations)
            }
        }
        print("Verified",total,"discards from twelve river regions")
        let images=Rivers.allIDs.compactMap{Rivers.load(URL(fileURLWithPath:"../示例/"+$0+".png"))}
        let demo=try vision.read(images)
        guard demo.boxes["right"]?["melds"]=="7s0s6s | 7z7z7z",
              demo.boxes["left"]?["melds"]=="9s7s8s",demo.marks["right"]==[0,0] else {exit(1)}
        let shot=base.appendingPathComponent("Screenshot 2026-12-26 at 22.42.00.png")
        let raster=TableRaster(Rivers.upright(Rivers.load(shot)!,angle:270,index:0)!)!
        let faces=raster.lightRegions(slope:-0.255,minArea:820).sorted{$0.x<$1.x}.compactMap {
            vision.reader.match(raster,region:$0,rotated:Double($0.w)/Double($0.h)>0.73)
        }
        guard faces.allSatisfy(\.confident),BoardVision.split(faces)?.map({$0.map(\.code).joined()})==["7s0s6s","7z7z7z"]
            else {throw Unreadable(area:"下家副露")}
        print("Verified exposed groups, red five and sideways tiles")
        var readings=[Double]()
        for _ in 0..<100 {
            let start=ProcessInfo.processInfo.systemUptime
            guard try vision.read(images)==demo else {exit(1)}
            readings.append(1000*(ProcessInfo.processInfo.systemUptime-start))
        }
        print("100 six-region reads, P90 ms",readings.sorted()[89],"max",readings.max()!)
    }
}

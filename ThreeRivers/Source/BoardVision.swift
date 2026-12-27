import Foundation
import CoreGraphics

// Each observation is a complete, time-aligned set of the six public areas.
struct BoardSight: Equatable {
    var boxes=[String:[String:String]]()
    var marks=[String:[Int]]()
    var ready=[String]()
    var watch:[String:Any] {["marks":marks,"ready":ready]}
}

struct Unreadable: LocalizedError {
    let area:String
    var errorDescription:String? {"请核对"+area+"或调整框选，暂不追加"}
}

struct BoardVision {
    let reader:FaceReader
    static let names=["left","opposite","right"]
    static let labels=["上家","对家","下家"]
    init(url:URL?) throws {
        guard let url else {throw Unreadable(area:"识别资源")}
        reader=try FaceReader(data:Data(contentsOf:url))
    }

    func read(_ images:[CGImage]) throws -> BoardSight {
        guard images.count==6 else {throw Unreadable(area:"六区")}
        var sight=BoardSight()
        for i in 0..<3 {
            let name=Self.names[i]
            let river=try extract(images[i],i)
            let open=try extract(images[i+3],i+3)
            guard let groups=Self.split(open) else {throw Unreadable(area:Self.labels[i]+"副露分组")}
            let sideways=river.filter(\.rotated)
            guard sideways.count<=1, sideways.isEmpty || groups.isEmpty else {
                throw Unreadable(area:Self.labels[i]+"横置牌")
            }
            if !sideways.isEmpty {sight.ready.append(name)}
            sight.boxes[name]=["river":river.isEmpty ? "无" : river.map(\.code).joined(),
                               "melds":groups.isEmpty ? "无" : groups.map{$0.map(\.code).joined()}.joined(separator:" | ")]
            sight.marks[name]=groups.map{$0.firstIndex(where:\.rotated)!}
        }
        return sight
    }

    // Mahjong Soul displays open groups starting on the right. The single
    // sideways face determines the source. A stacked pair can be a kakan.
    static func split(_ input:[FaceMatch])->[[FaceMatch]]? {
        if input.isEmpty {return []}
        guard input.count<=16 else {return nil}
        var alternatives=[[[FaceMatch]]]()
        for n in [3,4] where n<=input.count {
            let first=Array(input.prefix(n))
            let codes=first.map{$0.code.replacingOccurrences(of:"0",with:"5")}
            let ranks=codes.compactMap{Int($0.prefix(1))}.sorted()
            let sequence=n==3 && Set(codes.map(\.last)).count==1 && codes[0].last != "z" &&
                ranks.count==3 && ranks[0]+1==ranks[1] && ranks[1]+1==ranks[2]
            let marks=first.indices.filter{first[$0].rotated}
            guard (sequence && marks==[0]) ||
                    (Set(codes).count==1 && (marks.count==1 || (n==4 && marks.count==2 && marks[0]+1==marks[1]))),
                  let tail=split(Array(input.dropFirst(n))), tail.count<4 else {continue}
            alternatives.append([first]+tail)
        }
        return alternatives.count==1 ? alternatives[0] : nil
    }

    func extract(_ image:CGImage,_ index:Int) throws -> [FaceMatch] {
        let seat=index%3, across=seat==1, meld=index>=3
        let problem=Unreadable(area:Self.labels[seat]+(meld ? "副露":"牌河"))
        let pitch=Double(image.width)*[0.146,0.155,0.146,0.070,0.065,0.063][index]
        guard pitch>=23,let r=TableRaster(image) else {throw problem}
        let slope=[0.10,0,-0.10,0.255,0,-0.255][index]
        let regions=r.lightRegions(slope:slope,minArea:Int(pitch*pitch*0.13))
        var candidates=[FaceRegion]()
        for b in regions {
            let w=Double(b.w)/pitch,h=Double(b.h)/pitch
            if meld && h < (across ? 0.34:0.78) {continue} // thin edges of face-down tiles
            if !meld && (h<(across ? 0.30:0.52) || w<0.25) {continue}
            let minHeight=meld ? (across ? 0.43:0.93) : (across ? 0.40:0.84)
            guard h>=minHeight,h<=(across ? 1.26:2.67),w>=0.52,w<=1.93 else {throw problem}
            candidates.append(b)
        }
        if candidates.isEmpty {
            // Do not interpret a blank/hidden window as an empty table.
            var felt=0, seen=0
            for y in stride(from:0,to:r.height,by:6) {
                for x in stride(from:0,to:r.width,by:6) {
                    let p=4*(r.width*y+x)
                    if r.data[p+3]<220 {continue}
                    seen+=1
                    if Int(max(r.data[p+1],r.data[p+2]))>Int(r.data[p])+23 {felt+=1}
                }
            }
            guard seen>100,felt*6>seen else {throw problem}
            return []
        }
        var ordered=[FaceRegion]()
        if meld {
            ordered=candidates.sorted{$0.midX<$1.midX}
            guard ordered.count<=16, ordered.last!.midX>Double(r.width)*0.75 else {throw problem}
        } else {
            let line=pitch*(across ? 0.88:1.82)
            var rows=[[FaceRegion]]()
            for b in candidates.sorted(by:{$0.midY<$1.midY}) {
                if let last=rows.last?.first {
                    let gap=b.midY-last.midY
                    if gap<line*0.42 {
                        rows[rows.count-1].append(b)
                        continue
                    }
                    guard gap<line*1.46, rows.last!.count==6 else {throw problem}
                } else if b.midY>line*1.50 {throw problem}
                rows.append([b])
            }
            guard rows.count<=4 else {throw problem}
            for row in rows {
                let parts=row.sorted{$0.x<$1.x}
                guard parts.count<=6,Double(parts[0].x)<pitch*1.12 else {throw problem}
                for (prev,next) in zip(parts,parts.dropFirst()) {
                    let gap=Double(next.x-prev.x-prev.w)/pitch
                    guard gap > -0.17 && gap<0.48 else {throw problem}
                }
                ordered+=parts
            }
        }
        return try ordered.map { b in
            let ratio=Double(b.w)/Double(b.h)
            guard across ? (0.80...2.92).contains(ratio) : (0.32...1.29).contains(ratio) else {throw problem}
            let rotated=ratio>(across ? 1.70:0.73)
            guard let hit=reader.match(r,region:b,rotated:rotated),hit.confident else {throw problem}
            return hit
        }
    }
}

// A frame is eligible once. A time gap or failed recognition breaks consensus.
struct StableBoard {
    private var last:BoardSight?
    private var since:TimeInterval=0
    private var time:TimeInterval=0
    private var samples=0
    mutating func push(_ sight:BoardSight?,at now:TimeInterval)->BoardSight? {
        guard let sight else {self=StableBoard();return nil}
        if sight != last || now-time>0.65 || now<=time {
            last=sight; since=now; samples=0
        }
        time=now
        samples+=1
        return samples>=3 && now-since>=0.15 ? sight : nil
    }
}

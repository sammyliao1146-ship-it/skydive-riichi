import Foundation

// Offline build utility. Only the original, upright variants are sampled.
@main struct MakeReferences {
    static func main()throws{
        let base=URL(fileURLWithPath:CommandLine.arguments[1])
        var bank=[Ink]()
        for set in ["standard","game"] {
            let dir=base.appendingPathComponent(set)
            let files=try FileManager.default.contentsOfDirectory(at:dir,includingPropertiesForKeys:nil)
            for f in files.sorted(by:{$0.lastPathComponent<$1.lastPathComponent}) where f.lastPathComponent.hasSuffix("_000.png") {
                let code=String(f.lastPathComponent.prefix(2))
                guard let image=Rivers.load(f),let raster=TableRaster(image) else {throw CocoaError(.fileReadCorruptFile)}
                let box=FaceRegion(x:0,y:0,w:raster.width,h:raster.height,light:set=="standard" ? 235:213,slope:0)
                if let glyph=raster.ink(box,label:code,inset:0.06), !glyph.blank {bank.append(glyph)}
                else {print("rejected",f.lastPathComponent)}
            }
        }
        guard bank.count==89,Set(bank.map({$0.label})).count==37 else {throw CocoaError(.fileReadCorruptFile)}
        // Additional game font examples in the supplied board screenshots.
        // Each crop is a tile face, excluding the bevel and neighboring pieces.
        for (stamp,rect,angle,slope,labels) in [
            ("22.12.47",[0,55,206,437],90,0.10,["7s","4p","6z","4m","6z"]),
            ("22.14.59",[0,55,197,437],90,0.10,["9p","1p","9s","9s","4p","6p"]),
            ("22.14.59",[182,0,554,120],180,0.0,["5z","6m","0s","2z","1z","5m"]),
            ("22.17.35",[0,55,196,437],90,0.10,["3s","5z","5s","6z"]),
            ("22.17.35",[460,0,276,120],180,0.0,["3z","2m","7m"]),
            ("22.16.22",[452,625,112,106],0,0.0,["5p"]),
            ("22.16.22",[119,342,131,74],90,0.10,["4s"]),
            ("22.16.22",[482,76,85,76],180,0.0,["3m"]),
            ("22.42.00",[0,0,218,396],270,-0.255,["7s","0s","6s","7z","7z","7z"])
        ] {
            let file=base.appendingPathComponent("Screenshot 2026-12-26 at "+stamp+".png")
            let box=CGRect(x:rect[0],y:rect[1],width:rect[2],height:rect[3])
            guard let raw=Rivers.load(file)?.cropping(to:box),let img=Rivers.upright(raw,angle:angle,index:0),
                  let raster=TableRaster(img) else {throw CocoaError(.fileReadCorruptFile)}
            let parts=raster.lightRegions(slope:slope,minArea:820).sorted{$0.x<$1.x}
            guard parts.count==labels.count else {print(stamp,parts);throw CocoaError(.fileReadCorruptFile)}
            for (face,code) in zip(parts,labels) where code != "5z" {
                let sideways=(stamp=="22.42.00" && (face.x==parts[0].x || face.x==parts[3].x)) ||
                    (code=="6p" && angle==90)
                for rot in (sideways ? [-1,1]:[0]) {
                    guard let glyph=raster.ink(face,rotation:rot,label:code),!glyph.blank else {
                        throw CocoaError(.fileReadCorruptFile)
                    }
                    if rot==0 || (code=="7z" && rot==1) || (code != "7z" && glyph.vector.prefix(84).reduce(0,+)<glyph.vector.suffix(84).reduce(0,+)) {
                        bank.append(glyph)
                    }
                }
            }
        }
        print("bank",bank.count,Set(bank.map{$0.label}).count)
        let encoder=JSONEncoder()
        encoder.outputFormatting=[.sortedKeys]
        try encoder.encode(bank).write(to:URL(fileURLWithPath:CommandLine.arguments[2]))
    }
}

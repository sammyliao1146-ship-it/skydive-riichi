import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

enum PanelGroup: Int, CaseIterable {
    case rivers, melds
    var title: String { self == .rivers ? "牌河" : "副露" }
    var offset: Int { rawValue * 3 }
    var identifier: String { self == .rivers ? "riverRecognition" : "meldRecognition" }
    var prefix: String { self == .rivers ? "" : "meld_" }
    func fileName(_ seat: Int) -> String {prefix + Rivers.ids[seat] + ".png"}
    func frames(in all:[CGImage]) -> [CGImage] {
        guard all.count == 6 else {return []}
        return Array(all[offset..<(offset+3)])
    }
}

enum Rivers {
    static let ids = ["left", "across", "right"]
    static let names = ["上家 · 左", "对家 · 上", "下家 · 右"]
    static let angles = [90, 180, 270]
    static let reference = CGSize(width: 2914, height: 1804)
    // Coordinates in the attached screenshot, leaving space for the third row.
    static let original = [
        CGRect(x: 776, y: 500, width: 404, height: 412),
        CGRect(x: 1190, y: 298, width: 528, height: 248),
        CGRect(x: 1720, y: 500, width: 416, height: 436)
    ]
    static let secondReference = CGSize(width:2974,height:1800)
    // The melds run along the three outer edges, starting at each player's right.
    static let outer = [
        CGRect(x:104,y:580,width:456,height:1024),
        CGRect(x:562,y:80,width:1112,height:148),
        CGRect(x:2326,y:110,width:414,height:826)
    ]
    static let central = [
        CGRect(x:808,y:520,width:408,height:414),
        CGRect(x:1232,y:318,width:524,height:248),
        CGRect(x:1760,y:520,width:422,height:440)
    ]
    static let allIDs = ids + ids.map { "meld_" + $0 }
    static func scale(_ rects: [CGRect], from a: CGSize, to b: CGSize) -> [CGRect] {
        let transform = CGAffineTransform(scaleX:b.width/a.width, y:b.height/a.height)
        return rects.map { $0.applying(transform).integral.intersection(CGRect(origin:.zero, size:b)) }
    }
    static func preset(_ size: CGSize) -> [CGRect] {
        let ratio=size.width/size.height
        let old=abs(ratio-reference.width/reference.height)<abs(ratio-secondReference.width/secondReference.height)
        if old {
            let adjusted=outer.map { $0.offsetBy(dx:-36,dy:-20) }
            return scale(original+adjusted, from:reference, to:size)
        }
        return scale(central+outer, from:secondReference, to:size)
    }
    static func extent(_ regions:[CGRect]) -> CGRect { regions.reduce(CGRect.null) { $0.union($1) }.integral }
    // Points use the selector's top-left coordinate system. The two long strips
    // follow the table edges to keep the local hand and player labels out.
    static func outline(_ i:Int, _ r:CGRect) -> [CGPoint] {
        let unit:[(CGFloat,CGFloat)]
        switch i {
        case 3: unit=[(0.5,0),(1,0),(0.45,1),(0.021,1)]
        case 5: unit=[(0,0),(0.41,0),(0.93,1),(0.43,1)]
        default: unit=[(0,0),(1,0),(1,1),(0,1)]
        }
        return unit.map{CGPoint(x:r.minX+$0.0*r.width,y:r.minY+$0.1*r.height)}
    }
    static func upright(_ src: CGImage, angle: Int, index:Int) -> CGImage? {
        let w = angle % 180 == 0 ? src.width : src.height
        let h = angle % 180 == 0 ? src.height : src.width
        let space = src.colorSpace?.model == .rgb ? src.colorSpace : nil
        guard let c = CGContext(data:nil, width:w, height:h, bitsPerComponent:8, bytesPerRow:0,
                                space:space ?? CGColorSpaceCreateDeviceRGB(),
                                bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue) else {return nil}
        c.interpolationQuality = .none
        c.setShouldAntialias(false)
        c.translateBy(x:CGFloat(w)/2,y:CGFloat(h)/2)
        c.rotate(by:CGFloat(angle)*CGFloat.pi/180)
        let target=CGRect(x:-CGFloat(src.width)/2,y:-CGFloat(src.height)/2,
                          width:CGFloat(src.width),height:CGFloat(src.height))
        if index==3 || index==5 {
            let polygon=outline(index,target).map{CGPoint(x:$0.x,y:-$0.y)}
            c.addLines(between:polygon)
            c.closePath()
            c.clip()
        }
        c.draw(src,in:target)
        return c.makeImage()
    }
    // A single capture gives all six views the same timestamp.
    static func split(_ frame: CGImage, source: CGRect, regions: [CGRect]) -> [CGImage]? {
        guard regions.count == allIDs.count, source.width > 0, source.height > 0 else { return nil }
        let local = regions.map { $0.offsetBy(dx:-source.minX,dy:-source.minY) }
        let boxes = scale(local, from:source.size, to:CGSize(width:frame.width,height:frame.height))
        var result:[CGImage] = []
        for i in boxes.indices {
            guard !boxes[i].isEmpty, let image=frame.cropping(to:boxes[i]),
                  let view=upright(image,angle:angles[i % 3],index:i) else {return nil}
            result.append(view)
        }
        return result
    }
    // Display only. Sample the neutral, light surface of the exposed tiles.
    // A thin edge on a face-down tile is insufficient. If uncertain, show the
    // full selection. This never affects the capture or the PNG stream.
    static func visibleMelds(_ image:CGImage, seat:Int) -> CGImage {
        let w=192
        let h=max(24,min(116,Int(CGFloat(image.height)*CGFloat(w)/CGFloat(image.width))))
        let bitmap=CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        guard let ctx=CGContext(data:nil,width:w,height:h,bitsPerComponent:8,bytesPerRow:w*4,
                                space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:bitmap),
              let data=ctx.data?.assumingMemoryBound(to:UInt8.self) else {return image}
        defer {withExtendedLifetime(ctx) {}}
        ctx.interpolationQuality = .low
        ctx.draw(image,in:CGRect(x:0,y:0,width:w,height:h))
        let threshold=max(5,Int(Double(h)*(seat==1 ? 0.21 : 0.105)))
        var left=w, right=0, top=h, bottom=0, count=0
        for x in 0..<w {
            var n=0,lo=h,hi=0
            for y in 0..<h {
                let off=(y*w+x)*4
                let r=Int(data[off]), g=Int(data[off+1]), b=Int(data[off+2])
                let low=min(r,g,b)
                if data[off+3]>230 && low>150 && max(r,g,b)-low<26 {
                    n+=1;lo=min(lo,y);hi=y
                }
            }
            if n>=threshold {
                count+=1
                left=min(left,x);right=x;top=min(top,lo);bottom=max(bottom,hi)
            }
        }
        // All three players' open groups start near the right after rotation.
        guard count>=16, right>w*3/4, left>w/12 else {return image}
        let start=max(0,left-12)
        let y0=max(0,top-max(4,h/9)),y1=min(h,bottom+max(5,h/9+1))
        let area=CGRect(x:start,y:y0,width:w-start,height:y1-y0)
        let crop=scale([area],from:CGSize(width:w,height:h),to:CGSize(width:image.width,height:image.height))[0]
        return image.cropping(to:crop) ?? image
    }
    static func load(_ url:URL) -> CGImage? {
        guard let source=CGImageSourceCreateWithURL(url as CFURL,nil) else {return nil}
        return CGImageSourceCreateImageAtIndex(source,0,nil)
    }
    static func save(_ frames:[CGImage], to directory:URL, group:PanelGroup?=nil) throws {
        guard frames.count == allIDs.count else {throw CocoaError(.fileWriteUnknown)}
        for i in frames.indices {
            if let group, i/3 != group.rawValue {continue}
            let bytes=NSMutableData()
            guard let target=CGImageDestinationCreateWithData(bytes,UTType.png.identifier as CFString,1,nil)
                else {throw CocoaError(.fileWriteUnknown)}
            CGImageDestinationAddImage(target,frames[i],nil)
            guard CGImageDestinationFinalize(target) else {throw CocoaError(.fileWriteUnknown)}
            try (bytes as Data).write(to:directory.appendingPathComponent(allIDs[i]+".png"),options:.atomic)
        }
    }
}

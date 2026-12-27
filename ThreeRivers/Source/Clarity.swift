import Foundation
import CoreGraphics
import Accelerate

// A preview never replaces the upright source used for export or comparison.
// Build the whole batch on the capture queue before publishing it to SwiftUI.
struct PreviewBatch {
    let originals:[CGImage]
    let faces:[[CGImage]]
    let melds:[CGImage]
    // Capturing the screen can produce frames when only the surroundings move.
    // Reuse a preview only after comparing all pixels from the same stream.
    private static func samePixels(_ a:CGImage,_ b:CGImage) -> Bool {
        if a === b {return true}
        guard a.width==b.width,a.height==b.height,a.bytesPerRow==b.bytesPerRow,
              a.bitmapInfo==b.bitmapInfo,a.colorSpace==b.colorSpace,
              let lhs=a.dataProvider?.data,let rhs=b.dataProvider?.data else{return false}
        return CFEqual(lhs,rhs)
    }
    init(_ images:[CGImage] = [], previous:PreviewBatch?=nil) {
        originals=images
        guard images.count==6 else {faces=[[],[],[]]; melds=[]; return}
        func unchanged(_ i:Int) -> PreviewBatch? {
            guard let prev=previous,prev.originals.count==6,Self.samePixels(prev.originals[i],images[i]) else{return nil}
            return prev
        }
        faces=(0..<3).map{ i in
            unchanged(i)?.faces[i] ?? Clarity.tiles(images[i],seat:i)
        }
        melds=(0..<3).map { i in
            if let prev=unchanged(i+3) {return prev.melds[i]}
            let original=images[i+3]
            let zoom=Rivers.visibleMelds(original,seat:i)
            return zoom === original ? original : Clarity.sharpen(zoom)
        }
    }
}

enum Clarity {
    static let target=CGSize(width:160,height:220)
    private static let space=CGColorSpace(name:CGColorSpace.sRGB)!
    private static func surface(_ w:Int,_ h:Int) -> CGContext? {
        CGContext(data:nil,width:w,height:h,bitsPerComponent:8,bytesPerRow:w*4,space:space,
                  bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue)
    }
    private static func raster(_ image:CGImage) -> CGContext? {
        guard let ctx=surface(image.width,image.height) else {return nil}
        ctx.interpolationQuality = .none
        ctx.draw(image,in:CGRect(x:0,y:0,width:image.width,height:image.height))
        return ctx
    }
    // High boost at native resolution, before interpolation. Kernel sums to 16,
    // so flat white tiles stay white. No classification or template substitution.
    private static func sharpen(_ source:CGContext) -> CGImage? {
        let w=source.width,h=source.height
        guard let dest=surface(w,h),let a=source.data,let b=dest.data else {return nil}
        defer {withExtendedLifetime(source){}}
        var input=vImage_Buffer(data:a,height:vImagePixelCount(h),width:vImagePixelCount(w),rowBytes:w*4)
        var output=vImage_Buffer(data:b,height:vImagePixelCount(h),width:vImagePixelCount(w),rowBytes:w*4)
        let kernel:[Int16]=[-1,-1,-1,-1,24,-1,-1,-1,-1]
        guard vImageConvolve_ARGB8888(&input,&output,nil,0,0,kernel,3,3,16,nil,vImage_Flags(kvImageEdgeExtend)) == kvImageNoError else {return nil}
        return dest.makeImage()
    }
    static func sharpen(_ image:CGImage) -> CGImage {
        guard let ctx=raster(image) else{return image}
        return sharpen(ctx) ?? image
    }
    private struct Face {
        let bounds:CGRect
        let paper:CGColor
    }
    // Light, mostly neutral connected surfaces. Use the brightness of each
    // individual face to exclude bevels even when some tiles are dimmed.
    private static func boxes(_ src:CGContext, seat:Int) -> [Face] {
        let w=src.width,h=src.height
        guard let data=src.data?.assumingMemoryBound(to:UInt8.self) else {return []}
        defer {withExtendedLifetime(src){}}
        let slope=shear(seat),width=CGFloat(w)
        let pitch=width*(seat==1 ? 0.155 : 0.146)
        let row=width*(seat==1 ? 0.132 : 0.265)
        let area=Int(pitch*row)
        // Zero border permits four-neighbour traversal without crossing a row.
        let stride=w+2
        var mask=[UInt8](repeating:0,count:stride*(h+2))
        for y in 0..<h {
            for x in 0..<w {
                let p=4*(y*w+x)
                let r=Int(data[p]),g=Int(data[p+1]),b=Int(data[p+2])
                let low=min(r,g,b)
                if low>=136 && max(r,g,b)-low<48 && data[p+3]>230 {
                    mask[(y+1)*stride+x+1]=1
                }
            }
        }
        var result=[Face]()
        var pixels=[Int]()
        pixels.reserveCapacity(area*2)
        let offsets=[-1,1,-stride,stride]
        for start in mask.indices where mask[start] != 0 {
            pixels.removeAll(keepingCapacity:true)
            pixels.append(start);mask[start]=0
            var i=0
            while i<pixels.count {
                if pixels.count>=area*2 {return []}
                let p=pixels[i]
                for delta in offsets where mask[p+delta] != 0 {
                    mask[p+delta]=0
                    pixels.append(p+delta)
                }
                i+=1
            }
            if pixels.count<area/7 {continue}
            var histogram=[Int](repeating:0,count:256)
            for p in pixels {
                let j=(p/stride-1)*w+p%stride-1
                histogram[Int(data[j*4+1])]+=1
            }
            var peak=255,n=0
            while peak>0 {
                n+=histogram[peak]
                if n>=pixels.count/5 {break}
                peak-=1
            }
            var x0=w,x1=0,y0=CGFloat(h+w),y1 = -CGFloat(w)
            var sample=0
            for p in pixels {
                let x=p%stride-1,y=p/stride-1
                if Int(data[(y*w+x)*4+1])<peak-15 {continue}
                if Int(data[(y*w+x)*4+1])==peak {sample=(y*w+x)*4}
                let v=CGFloat(y)-slope*CGFloat(x)
                x0=min(x0,x);x1=max(x1,x)
                y0=min(y0,v);y1=max(y1,v)
            }
            let rect=CGRect(x:CGFloat(x0),y:y0,width:CGFloat(x1-x0+1),height:y1-y0+1)
            let ratio=rect.width/rect.height
            let upright=seat==1 ? (0.91...1.55).contains(ratio) : (0.39...0.71).contains(ratio)
            // A possible sideways declaration, merged faces or a clipped tile:
            // leave the entire seat intact instead of omitting a discard.
            guard upright,rect.width>pitch*0.60,rect.width<pitch*1.35,
                  rect.height>row*0.65,rect.height<row*1.38,
                  CGFloat(pixels.count)>rect.width*rect.height*0.28,
                  x0>0,x1<w-1, y0+slope*rect.midX>0, y1+slope*rect.midX<CGFloat(h-1)
            else {return []}
            let paper=CGColor(srgbRed:CGFloat(data[sample])/255,green:CGFloat(data[sample+1])/255,
                              blue:CGFloat(data[sample+2])/255,alpha:1)
            result.append(Face(bounds:rect,paper:paper))
        }
        return ordered(result)
    }
    private static func shear(_ seat:Int) -> CGFloat {
        seat==1 ? 0 : (seat==0 ? 0.10 : -0.10)
    }
    private static func ordered(_ boxes:[Face]) -> [Face] {
        guard !boxes.isEmpty,boxes.count<=24 else{return []}
        let sorted=boxes.sorted{$0.bounds.midY<$1.bounds.midY}
        let w=boxes.map(\.bounds.width).sorted()[boxes.count/2]
        let h=boxes.map(\.bounds.height).sorted()[boxes.count/2]
        var rows=[[Face]]()
        for rect in sorted {
            if let last=rows.last?.first,rect.bounds.midY-last.bounds.midY<h*0.5 {
                rows[rows.count-1].append(rect)
            } else {
                if let last=rows.last?.first,rect.bounds.midY-last.bounds.midY>h*1.5 {return []}
                rows.append([rect])
            }
        }
        guard rows.count<=4,rows.dropLast().allSatisfy({$0.count==6}) else{return []}
        var ordered=[Face]()
        for line in rows {
            let row=line.sorted{$0.bounds.minX<$1.bounds.minX}
            if let origin=ordered.first,abs(row[0].bounds.minX-origin.bounds.minX)>w*0.5 {return []}
            for (a,b) in zip(row,row.dropFirst()) {
                let distance=b.bounds.midX-a.bounds.midX
                guard distance>w*0.68,distance<w*1.50 else{return []}
            }
            ordered.append(contentsOf:row)
        }
        guard let first=ordered.first,first.bounds.minX<w*1.1 else {return []}
        return ordered
    }

    static func tiles(_ image:CGImage,seat:Int) -> [CGImage] {
        let w=image.width,h=image.height
        guard w>=120,w<=1600,h>=40,h<=1600,let src=raster(image) else{return []}
        let regions=boxes(src,seat:seat)
        guard !regions.isEmpty,let sharp=sharpen(src) else{return []}
        let slope=shear(seat)
        var tiles=[CGImage]()
        for face in regions {
            let rect=face.bounds
            // Invert the top-left image shear in Core Graphics' bottom-left
            // coordinate space, then match the hand's near-upright proportions.
            let size=target
            guard let ctx=surface(Int(size.width),Int(size.height)) else{return []}
            ctx.interpolationQuality = .high
            // The far player's bottom edge is foreshortened. A narrow border
            // sampled from this same face keeps low strokes away from the gap.
            let bottom:CGFloat=seat==1 ? 13 : 5
            let inside=CGRect(x:0,y:bottom,width:size.width,height:size.height-bottom)
            ctx.setFillColor(face.paper)
            ctx.fill(CGRect(origin:.zero,size:size))
            ctx.addPath(CGPath(roundedRect:inside.insetBy(dx:2,dy:1),cornerWidth:16,cornerHeight:14,transform:nil))
            ctx.clip()
            ctx.translateBy(x:0,y:bottom)
            ctx.scaleBy(x:inside.width/rect.width,y:inside.height/rect.height)
            ctx.translateBy(x:-rect.minX,y:rect.maxY-CGFloat(h))
            ctx.concatenate(CGAffineTransform(a:1,b:slope,c:0,d:1,tx:0,ty:0))
            let padding=abs(slope)*rect.width/2+2
            let patch=rect.offsetBy(dx:0,dy:slope*rect.midX).insetBy(dx:-2,dy:-padding)
                .integral.intersection(CGRect(x:0,y:0,width:w,height:h))
            guard let part=sharp.cropping(to:patch) else{return []}
            ctx.draw(part,in:CGRect(x:patch.minX,y:CGFloat(h)-patch.maxY,width:patch.width,height:patch.height))
            guard let tile=ctx.makeImage() else{return []}
            tiles.append(tile)
        }
        return tiles
    }
}

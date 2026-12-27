import Foundation
import CoreGraphics
import Accelerate

// Work on the six upright regions only. The in-memory raster is discarded after
// recognition. The reference file contains normalized ink descriptors, not photos.
struct Ink: Codable {
    let label:String
    let vector:[Float]
    let red:Float
    let green:Float
    let width:Float
    let height:Float
    var blank:Bool {vector.isEmpty}

    func distance(to other:Ink)->Float {
        var dot:Float=0
        vDSP_dotpr(vector,1,other.vector,1,&dot,vDSP_Length(vector.count))
        return 1-dot + abs(red-other.red)*0.30 + abs(green-other.green)*0.34
            + abs(width-other.width)*0.14 + abs(height-other.height)*0.12
    }
}

struct FaceMatch {
    let code:String
    let rotated:Bool
    let score:Float
    let margin:Float
    var confident:Bool {score<0.26 && margin>0.024}
}
struct FaceRegion {
    let x:Int, y:Int, w:Int, h:Int
    let light:Int
    let slope:Double
    var midY:Double {Double(y)+Double(h)*0.5}
    var midX:Double {Double(x)+Double(w)*0.5}
}

final class TableRaster {
    let data:UnsafeMutablePointer<UInt8>
    let canvas:CGContext
    let width:Int, height:Int
    init?(_ image:CGImage) {
        let w=image.width,h=image.height
        guard w>=16,h>=16,w<=4096,h<=3072,
              let ctx=CGContext(data:nil,width:w,height:h,bitsPerComponent:8,bytesPerRow:4*w,
                 space:CGColorSpace(name:CGColorSpace.sRGB)!,
                 bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue),
              let bytes=ctx.data?.assumingMemoryBound(to:UInt8.self) else{return nil}
        ctx.interpolationQuality = .none
        ctx.draw(image,in:CGRect(x:0,y:0,width:w,height:h))
        width=w; height=h; canvas=ctx; data=bytes
    }

    func lightRegions(slope:Double, minArea:Int) -> [FaceRegion] {
        let w=width,h=height,stride=w+2
        var mask=[UInt8](repeating:0,count:stride*(h+2))
        for y in 0..<h {
            for x in 0..<w {
                let p=4*(y*w+x)
                let r=Int(data[p]),g=Int(data[p+1]),b=Int(data[p+2])
                let low=min(r,g,b)
                if low>=135 && max(r,g,b)-low<42 && data[p+3]>225 {
                    mask[(y+1)*stride+x+1]=1
                }
            }
        }
        let offsets=[-1,1,stride,-stride]
        var parts=[FaceRegion](), queue=[Int]()
        for start in mask.indices where mask[start] != 0 {
            queue.removeAll(keepingCapacity:true)
            queue.append(start);mask[start]=0
            var i=0
            while i<queue.count {
                let p=queue[i]
                for d in offsets where mask[p+d] != 0 {
                    mask[p+d]=0
                    queue.append(p+d)
                }
                i+=1
            }
            guard queue.count>=minArea else { continue }
            var hist=[Int](repeating:0,count:256)
            for p in queue {hist[Int(data[4*((p/stride-1)*w+p%stride-1)+1])]+=1}
            var peak=255,n=0
            while peak>0 {
                n+=hist[peak]
                if n>=queue.count/6 {break}
                peak-=1
            }
            var x0=w,x1=0,y0=h+w,y1 = -w
            for p in queue {
                let x=p%stride-1,y=p/stride-1
                if Int(data[4*(y*w+x)+1])<peak-15 {continue}
                let iy=y-Int((Double(x)*slope).rounded())
                x0=min(x0,x); x1=max(x1,x); y0=min(y0,iy); y1=max(y1,iy)
            }
            parts.append(FaceRegion(x:x0,y:y0,w:x1-x0+1,h:y1-y0+1,light:peak,slope:slope))
        }
        return parts
    }

    func ink(_ region:FaceRegion, rotation:Int=0, label:String="", inset:Double=0.085) -> Ink? {
        let w=region.w,h=region.h
        guard w>=12,h>=12 else {return nil}
        let dx=max(1,Int((Double(w)*inset).rounded())),dy=max(1,Int((Double(h)*inset).rounded()))
        let sideways=rotation != 0
        let cols=sideways ? h:w,rows=sideways ? w:h
        var x0=cols,y0=rows,x1=0,y1=0, mass:Float=0,red:Float=0,green:Float=0
        var glyph=[Float](repeating:0,count:w*h)
        var content=0
        for iy in dy..<(h-dy) {
            for ix in dx..<(w-dx) {
                let x=ix+region.x, y=iy+region.y+Int((region.slope*Double(x)).rounded())
                guard x>=0 && y>=0 && x<width && y<height else {return nil}
                let p=4*(y*width+x)
                guard data[p+3]>=200 else {continue}
                content+=1
                let r=Int(data[p]),g=Int(data[p+1]),b=Int(data[p+2])
                let low=min(r,g,b)
                let darkness=Float(region.light-low)/Float(region.light)
                guard darkness>0.19 else {continue}
                let a=rotation>0 ? iy : rotation<0 ? h-1-iy : ix
                let v=rotation>0 ? w-1-ix : rotation<0 ? ix : iy
                let amount=min(1,(darkness-0.19)*1.68)
                glyph[v*cols+a]=amount
                mass+=amount
                if r-g>25 && r-b>18 {red+=amount}
                if g-r>12 && g-b>5 {green+=amount}
                if darkness>0.40 {
                    x0=min(x0,a);y0=min(y0,v);x1=max(x1,a);y1=max(y1,v)
                }
            }
        }
        guard content >= (w-2*dx)*(h-2*dy)*8/10 else {return nil}
        if mass<Float(w*h)*0.002 {
            return Ink(label:label,vector:[],red:0,green:0,width:0,height:0)
        }
        guard x1>x0+2, y1>y0+2,mass>Float(w*h)*0.023 else {return nil}
        let bw=x1-x0+1,bh=y1-y0+1
        // Bilinear votes into a fixed glyph grid compensate for table perspective.
        let nx=14,ny=18
        var features=[Float](repeating:0,count:nx*ny)
        for y in y0...y1 {
            let fy=(Float(y-y0)+0.5)*Float(ny-1)/Float(bh), yy=Int(fy),ty=fy-Float(yy)
            for x in x0...x1 {
                let weight=glyph[y*cols+x]
                if weight<=0 {continue}
                let fx=(Float(x-x0)+0.5)*Float(nx-1)/Float(bw),xx=Int(fx),tx=fx-Float(xx)
                let index=yy*nx+xx
                features[index]+=weight*(1-tx)*(1-ty); features[index+1]+=weight*tx*(1-ty)
                features[index+nx]+=weight*(1-tx)*ty; features[index+nx+1]+=weight*tx*ty
            }
        }
        let norm=sqrt(features.reduce(Float(0)){$0+$1*$1})
        guard norm>0 else{return nil}
        return Ink(label:label,vector:features.map{$0/norm},red:red/mass,green:green/mass,
                   width:Float(bw)/Float(cols),height:Float(bh)/Float(rows))
    }
}

struct FaceReader {
    let samples:[Ink]
    init(data:Data) throws {
        samples=try JSONDecoder().decode([Ink].self,from:data)
        guard samples.count>=37, samples.allSatisfy({$0.vector.count==252 && $0.label.count==2})
        else {throw CocoaError(.fileReadCorruptFile)}
    }
    func match(_ raster:TableRaster,region:FaceRegion,rotated:Bool)->FaceMatch? {
        var scores=[String:Float]()
        for rotation in (rotated ? [-1,1] : [0]) {
            guard let ink=raster.ink(region,rotation:rotation) else {continue}
            if ink.blank {return FaceMatch(code:"5z",rotated:rotated,score:0,margin:1)}
            let clearCenter = ink.green>0.90 && (6..<12).allSatisfy { row in
                (5...8).allSatisfy { ink.vector[row*14+$0]<0.035 }
            }
            for sample in samples {
                if ink.red>0.90 && sample.red<0.80 {continue}
                var d=ink.distance(to:sample)
                if clearCenter && sample.label=="3s" {d+=0.10}
                if !clearCenter && sample.label=="4s" {d+=0.055}
                if d<scores[sample.label,default:10] {scores[sample.label]=d}
            }
        }
        let sorted=scores.sorted{$0.value<$1.value}
        guard sorted.count>=2 else {return nil}
        return FaceMatch(code:sorted[0].key,rotated:rotated,score:sorted[0].value,margin:sorted[1].value-sorted[0].value)
    }
}

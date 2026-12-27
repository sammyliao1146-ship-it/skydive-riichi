import Foundation
import CoreGraphics
import CoreVideo
@main struct Check {
    static func main() throws {
        let args=CommandLine.arguments
        let full=Rivers.load(URL(fileURLWithPath:args[1]))!
        let dest=URL(fileURLWithPath:args[2])
        let screen=CGSize(width:full.width,height:full.height)
        precondition(screen == Rivers.reference || screen == Rivers.secondReference)
        let areas=Rivers.preset(screen)
        precondition(areas.count==6 && areas.allSatisfy { !$0.isEmpty && CGRect(origin:.zero,size:screen).contains($0) })
        if screen == Rivers.reference {precondition(Array(areas.prefix(3))==Rivers.original)}
        let crop=Rivers.extent(areas)
        let frame=full.cropping(to:crop)!
        let images=Rivers.split(frame,source:crop,regions:areas)!
        try Rivers.save(images,to:dest)
        let batch=PreviewBatch(images)
        let expectedFaces = screen == Rivers.reference ? [10,10,9] : [6,4,5]
        precondition(batch.faces.map(\.count)==expectedFaces)
        print("Upright crops",expectedFaces)
        let repeated=PreviewBatch(images,previous:batch)
        for i in 0..<3 {precondition(repeated.faces[i][0] === batch.faces[i][0])}
        for i in 0..<3 {
            let raw=images[i+3]
            let zoom=Rivers.visibleMelds(raw,seat:i)
            let expected = screen == Rivers.reference ? i==1 : i != 1
            print("Focus",i,raw.width,zoom.width,zoom.height)
            precondition((zoom.width < raw.width)==expected)
        }
        let receiver=Receiver(Rivers.preset(CGSize(width:screen.width/2,height:screen.height/2))) {_,_ in}
        var store:CVPixelBuffer?
        let options=[kCVPixelBufferCGImageCompatibilityKey:true,kCVPixelBufferCGBitmapContextCompatibilityKey:true] as CFDictionary
        precondition(CVPixelBufferCreate(nil,frame.width,frame.height,kCVPixelFormatType_32BGRA,options,&store)==kCVReturnSuccess)
        let buffer=store!
        CVPixelBufferLockBaseAddress(buffer,[])
        let c=CGContext(data:CVPixelBufferGetBaseAddress(buffer),width:frame.width,height:frame.height,bitsPerComponent:8,
                        bytesPerRow:CVPixelBufferGetBytesPerRow(buffer),space:frame.colorSpace!,
                        bitmapInfo:CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
        c.draw(frame,in:CGRect(x:0,y:0,width:frame.width,height:frame.height))
        c.flush()
        CVPixelBufferUnlockBaseAddress(buffer,[])
        let synthetic=receiver.decode(buffer)!
        precondition(synthetic.count==6)
        let decoded=PreviewBatch(synthetic)
        precondition(decoded.faces.map(\.count)==expectedFaces)
        let testDir=FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at:testDir,withIntermediateDirectories:false)
        try Rivers.save(synthetic,to:testDir)
        print("BGRA",testDir.path)
        for group in PanelGroup.allCases {
            let target=dest.deletingLastPathComponent().appendingPathComponent("test-"+group.title)
            try FileManager.default.createDirectory(at:target,withIntermediateDirectories:true)
            try Rivers.save(images,to:target,group:group)
            let stored=try FileManager.default.contentsOfDirectory(atPath:target.path)
            precondition(Set(stored)==Set((0..<3).map {group.fileName($0)}))
        }
        for factor:CGFloat in [1,2] {
            let display=CGSize(width:screen.width/factor,height:screen.height/factor)
            let regions=Rivers.preset(display)
            let source=Rivers.extent(regions)
            let output=Rivers.split(frame,source:source,regions:regions)!
            for i in images.indices {
                precondition(output[i].width==images[i].width && output[i].height==images[i].height)
                precondition(CFEqual(images[i].dataProvider!.data!,output[i].dataProvider!.data!))
                print("scale",factor,Rivers.allIDs[i],output[i].width,output[i].height)
            }
        }
    }
}

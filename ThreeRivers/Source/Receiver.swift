import ScreenCaptureKit
import VideoToolbox
import CoreMedia
import Foundation

final class Receiver: NSObject, SCStreamOutput, SCStreamDelegate {
    let source:CGRect
    let regions:[CGRect]
    let callback: (PreviewBatch?,String?)->Void
    let queue=DispatchQueue(label:"local.rivers.frames",qos:.userInitiated)
    private let ready=DispatchSemaphore(value:1)
    private var previous:PreviewBatch? // accessed only on queue
    init(_ parts:[CGRect], callback:@escaping (PreviewBatch?,String?)->Void) {
        source=Rivers.extent(parts);regions=parts;self.callback=callback
    }
    func decode(_ pixel:CVPixelBuffer) -> [CGImage]? {
        var frame: CGImage?
        guard VTCreateCGImageFromCVPixelBuffer(pixel,options:nil,imageOut:&frame) == noErr,
              let frame else {return nil}
        return Rivers.split(frame,source:source,regions:regions)
    }
    func stream(_ stream:SCStream,didStopWithError error:Error) {
        DispatchQueue.main.async {self.callback(nil,error.localizedDescription)}
    }
    func stream(_ stream:SCStream,didOutputSampleBuffer sample:CMSampleBuffer,of type:SCStreamOutputType){
        guard type == .screen, sample.isValid,
              let metadata=CMSampleBufferGetSampleAttachmentsArray(sample,createIfNecessary:false) as? [[SCStreamFrameInfo:Any]],
              let raw=metadata.first?[.status] as? Int,
              let status=SCFrameStatus(rawValue:raw) else {return}
        if status == .idle || status == .started {return}
        guard status == .complete else {
            DispatchQueue.main.async {self.callback(nil,nil)}
            return
        }
        guard let pixel=sample.imageBuffer else{return}
        guard ready.wait(timeout:.now()+0.12) == .success else {return}
        if let images=decode(pixel) {
            let batch=autoreleasepool { PreviewBatch(images,previous:previous) }
            previous=batch
            DispatchQueue.main.async {defer{self.ready.signal()};self.callback(batch,nil)}
        } else {
            ready.signal()
            DispatchQueue.main.async {self.callback(nil,"无法解码画面，请重新框选。")}
        }
    }
}

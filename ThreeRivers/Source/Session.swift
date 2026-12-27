import AppKit
import SwiftUI
import ScreenCaptureKit

@MainActor final class Session: ObservableObject {
    enum Phase {case example, stopped, starting, live}
    @Published private(set) var group: PanelGroup = .rivers
    @Published var focusMelds=true
    @Published var enhancedRivers=true
    @Published private var batch=PreviewBatch()
    var frames:[CGImage] {
        get {batch.originals}
        set {batch=PreviewBatch(newValue)}
    }
    func visibleTiles(_ index:Int) -> [CGImage] {
        group == .rivers && enhancedRivers ? batch.faces[index] : []
    }
    func displayImage(_ index:Int) -> CGImage {
        group == .melds && focusMelds ? batch.melds[index] : frames[group.offset+index]
    }
    @Published private(set) var enlarged:Int?
    let table=LocalTable()
    @Published var calculatorVisible=true
    private let banks:[[RiverNotes]] = PanelGroup.allCases.map { page in
        Seat.allCases.map { RiverNotes(group:page,seat:$0) }
    }
    var results:[RiverNotes] {banks[group.rawValue]}
    var focusedResult:RiverNotes? {
        results.first { row in
            guard let input=row.editor,let w=input.window else {return false}
            return w.firstResponder === input
        }
    }
    private func finishEditing(){
        results.forEach{$0.cancelSelection()}
        if let field=focusedResult?.editor {
            field.unmarkText()
            field.window?.makeFirstResponder(nil)
        }
    }
    func magnify(_ seat:Int) {
        finishEditing()
        enlarged = enlarged == seat ? nil : seat
    }
    func focus(_ seat:Seat? = nil) {
        guard editor == nil else{return}
        let index=seat?.rawValue ?? focusedResult?.seat.rawValue ?? enlarged ?? 0
        let field=results[index]
        results.forEach{$0.cancelSelection()}
        if let single=enlarged, single != index {
            finishEditing()
            enlarged=nil
        }
        field.selectResults()
    }
    func readResult(_ url:URL) throws {
        guard !table.automatic, !table.busy else {throw CocoaError(.fileReadNoPermission)}
        let entries=try ResultImport.load(url)
        if let selected=focusedResult, entries[selected.seat] != nil {
            selected.editor?.unmarkText()
        }
        for (seat, text) in entries {
            results[seat.rawValue].replace(with:text)
        }
    }
    var pageText:String {
        results.map { $0.seat.title + "　" + ($0.text.isEmpty ? "?" : $0.text.replacingOccurrences(of:"\n",with:" ")) }.joined(separator:"\n")
    }
    var currentImages: [CGImage] {group.frames(in:frames)}
    func show(_ next:PanelGroup) {
        guard next != group,editor == nil else {return}
        finishEditing()
        enlarged=nil
        group=next
    }
    @Published var phase:Phase = .example
    @Published var message=""
    @Published var pinned=true
    @Published var vertical=false
    @Published var folder:URL?
    @Published var writing=false
    weak var window:NSWindow?
    var editor:EditWindow?
    var active:Bool {phase == .starting || phase == .live}
    private var stream:SCStream?
    private var receiver:Receiver?
    private var token=UUID()
    private var saved:[CGDirectDisplayID:(CGSize,[CGRect])]=[:]
    private var outputTimer: Timer?
    private var hasNewFrame = false
    private var choosingFolder = false
    private let files=DispatchQueue(label:"local.rivers.png",qos:.utility)
    private var outputBusy=false
    private var lastScreen:CGDirectDisplayID?
    private var lastSize:CGSize?
    private let visionQueue=DispatchQueue(label:"local.rivers.vision",qos:.userInitiated)
    private let vision=try? BoardVision(url:Bundle.main.url(forResource:"glyphs",withExtension:"json"))
    private var recognizing=false
    private var sampledAt:TimeInterval=0
    private var visionEpoch=UUID()
    private var consensus=StableBoard()

    // Do not queue an ever-growing backlog or rescan the last preview on a timer.
    func sample(_ frames:[CGImage]) {
        guard phase == .live, editor == nil, table.canWatch else {
            consensus=StableBoard()
            return
        }
        guard let vision else {table.watching("识别资源缺失，请切换手动");return}
        let time=ProcessInfo.processInfo.systemUptime
        guard !recognizing,time-sampledAt>=0.078 else {return}
        sampledAt=time;recognizing=true
        let epoch=table.generation, revision=table.revision
        if visionEpoch != epoch {consensus=StableBoard();visionEpoch=epoch}
        visionQueue.async { [weak self] in
            let observation=Result {try vision.read(frames)}
            DispatchQueue.main.async { [weak self] in
                guard let self else {return}
                self.recognizing=false
                guard self.phase == .live,self.editor==nil,self.table.canWatch,
                      self.table.generation==epoch,self.table.revision==revision,
                      ProcessInfo.processInfo.systemUptime-time<0.65 else {
                    self.consensus=StableBoard();return
                }
                switch observation {
                case .success(let sight):
                    if let stable=self.consensus.push(sight,at:time) {self.table.observe(stable)}
                    else {self.table.unverifiedFrame()}
                case .failure(let error):
                    self.consensus=StableBoard()
                    self.table.unverifiedFrame()
                    self.table.watching(error.localizedDescription)
                }
            }
        }
    }
    init(){
        for row in banks.flatMap({$0}) {
            let seat=row.seat, page=row.group
            row.changed={ [weak table] value in table?.edit(seat,page,value) }
        }
        table.resetNotes={ [weak self] in
            guard let self else {return}
            self.finishEditing()
            self.banks.flatMap{$0}.forEach{$0.resetRound()}
        }
        table.showNotes={ [weak self] snapshot in
            guard let self else {return}
            for row in self.banks.flatMap({$0}) {
                let key=row.group == .rivers ? "river":"melds"
                row.setSnapshot(snapshot[row.seat.key]?[key] ?? "")
            }
        }
        frames=Rivers.allIDs.compactMap { id in
            Bundle.main.url(forResource:id,withExtension:"png").flatMap {Rivers.load($0)}
        }
        if frames.count != 6 {phase = .stopped;frames=[]}
    }
    func pin(){
        pinned.toggle()
        window?.level = pinned ? .floating : .normal
    }
    func layout(){
        vertical.toggle()
        fitWindow()
    }
    func toggleCalculator(){
        calculatorVisible.toggle()
        fitWindow(keepWidth:true)
    }
    func fitWindow(keepWidth:Bool=false){
        guard let w=window,let screen=w.screen else{return}
        let area=screen.visibleFrame
        let minHeight:CGFloat = vertical ? (calculatorVisible ? 847:665) : (calculatorVisible ? 656:372)
        let minWidth:CGFloat = vertical ? (calculatorVisible ? 326:290) : (calculatorVisible ? 716:626)
        w.contentMinSize=CGSize(width:minWidth,height:min(area.height-48,minHeight))
        var new = vertical ? CGSize(width:calculatorVisible ? 352:304,height:min(calculatorVisible ? 994:888,area.height-48))
                        : CGSize(width:min(calculatorVisible ? 906:815,area.width-30),height:min(calculatorVisible ? 762:492,area.height-48))
        if keepWidth {new.width=max(minWidth,w.frame.width)}
        var rect=w.frameRect(forContentRect:CGRect(origin:.zero,size:new))
        rect.origin.x=max(area.minX,min(w.frame.origin.x,area.maxX-rect.width))
        rect.origin.y=max(area.minY,min(w.frame.maxY,area.maxY)-rect.height)
        w.setFrame(rect,display:true,animate:true)
    }
    func select(){
        guard editor == nil,let w=window,let screen=w.screen ?? NSScreen.main,
            let num=screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber else{return}
        let id=num.uint32Value, size=screen.frame.size
        let initial=saved[id].flatMap { $0.0 == size ? $0.1 : nil } ?? Rivers.preset(size)
        let view=Selector(size:size,initial:initial)
        let modal=EditWindow(contentRect:screen.frame,styleMask:[.borderless],backing:.buffered,defer:false)
        modal.setFrame(screen.frame,display:true)
        modal.isReleasedWhenClosed=false
        modal.isOpaque=false
        modal.backgroundColor = .clear
        modal.level = .screenSaver
        modal.hasShadow=false
        modal.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
        modal.contentView=view
        editor=modal
        view.done={ [weak self] boxes in
            guard let self, self.editor != nil else{return}
            self.window?.makeKeyAndOrderFront(nil)
            self.editor?.orderOut(nil)
            self.editor=nil
            if let boxes {
                self.saved[id]=(size,boxes)
                self.start(id:id,size:size,boxes:boxes)
            }
        }
        modal.makeKeyAndOrderFront(nil)
        w.orderOut(nil)
        modal.makeFirstResponder(view)
    }
    func stop(_ text:String=""){
        token=UUID()
        consensus=StableBoard()
        table.invalidate("等待框选六区")
        let previous=stream
        stream=nil;receiver=nil;frames=[];enlarged=nil
        lastScreen=nil;lastSize=nil
        phase = .stopped;message=text;endWriting()
        previous?.stopCapture(completionHandler:{_ in})
    }
    func screenChanged(){
        if let modal=editor {modal.orderOut(nil);editor=nil;window?.makeKeyAndOrderFront(nil)}
        guard let id=lastScreen else{return}
        let display=NSScreen.screens.first{($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value==id}
        if display == nil || display?.frame.size != lastSize {
            stop("屏幕尺寸已改变，请重新框选。")
        }
    }
    func start(id:CGDirectDisplayID,size:CGSize,boxes:[CGRect]){
        stop()
        phase = .starting
        lastScreen=id;lastSize=size
        let session=token
        Task { [self] in
            do {
                let content=try await SCShareableContent.excludingDesktopWindows(true,onScreenWindowsOnly:false)
                guard token==session else{return}
                guard let display=content.displays.first(where:{$0.displayID==id}) else {
                    stop("无法找到所选显示器，请重新框选。");return
                }
                let pid=ProcessInfo.processInfo.processIdentifier
                let own=content.applications.filter{$0.processID==pid}
                let filter:SCContentFilter
                if own.isEmpty {
                    let windows=content.windows.filter{$0.owningApplication?.processID==pid || $0.windowID==CGWindowID(window?.windowNumber ?? 0)}
                    guard !windows.isEmpty else{stop("无法排除预览窗口，请重新框选。");return}
                    filter=SCContentFilter(display:display,excludingWindows:windows)
                } else {
                    filter=SCContentFilter(display:display,excludingApplications:own,exceptingWindows:[])
                }
                let output=Receiver(boxes){ [weak self] images,problem in
                    guard let self,self.token==session else{return}
                    if let problem {self.stop(problem);return}
                    guard let images else {
                        self.frames=[];self.phase = .starting
                        self.table.invalidate("等待实时画面")
                        return
                    }
                    self.batch=images
                    if self.phase != .live {self.phase = .live}
                    self.hasNewFrame=true
                    self.sample(images.originals)
                }
                let cfg=SCStreamConfiguration()
                let factor=CGFloat(filter.pointPixelScale)
                cfg.sourceRect=output.source
                cfg.width=max(2,Int((output.source.width*factor).rounded()))
                cfg.height=max(2,Int((output.source.height*factor).rounded()))
                cfg.pixelFormat=kCVPixelFormatType_32BGRA
                cfg.minimumFrameInterval=CMTime(value:1,timescale:20)
                cfg.queueDepth=3;cfg.capturesAudio=false;cfg.showsCursor=false
                let current=SCStream(filter:filter,configuration:cfg,delegate:output)
                try current.addStreamOutput(output,type:.screen,sampleHandlerQueue:output.queue)
                receiver=output;stream=current
                try await current.startCapture()
                if token != session {try? await current.stopCapture()}
            } catch {
                guard token==session else{return}
                stop("未能开始预览。")
                let alert=NSAlert()
                alert.messageText="无法读取桌面区域"
                alert.informativeText="请检查“系统设置 → 隐私与安全性 → 屏幕与系统录音”中的雀魂助手权限。首次授权后请退出并重新打开应用。\n\n"+error.localizedDescription
                alert.addButton(withTitle:"好")
                alert.addButton(withTitle:"打开权限设置")
                if alert.runModal() == .alertSecondButtonReturn,
                   let url=URL(string:"x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") {
                    NSWorkspace.shared.open(url)
                }
            }
        }
    }
    func export(continuous:Bool){
        if continuous && writing {endWriting();message="已停止输出";return}
        guard phase == .live,frames.count==6 else{return}
        let captured=frames, session=token, selected=group
        let dialog=NSOpenPanel()
        dialog.canChooseDirectories=true;dialog.canChooseFiles=false
        dialog.allowsMultipleSelection=false;dialog.canCreateDirectories=true
        dialog.level = .floating
        dialog.prompt="选择文件夹"
        dialog.message=continuous ? "新建子文件夹，持续更新三张牌河和三张副露图。切换显示时两组都继续写入。" : "将按下按钮时的三张\(selected.title)图片保存到新建的子文件夹。"
        choosingFolder=true
        defer {choosingFolder=false}
        guard dialog.runModal() == .OK, let parent=dialog.url,token==session else{return}
        let formatter=DateFormatter();formatter.dateFormat="yyyyMMdd-HHmmss-SSS"
        let suffix=String(UUID().uuidString.prefix(4))
        let dir=parent.appendingPathComponent((continuous ? "实时牌河与副露-" : selected.title+"截图-")+formatter.string(from:Date())+"-"+suffix)
        do {
            try FileManager.default.createDirectory(at:dir,withIntermediateDirectories:false)
            try Rivers.save(captured,to:dir,group:continuous ? nil : selected)
            if continuous {beginWriting(dir)}
            else if !writing {NSWorkspace.shared.open(dir)}
            message=continuous ? "正在更新牌河和副露共六张 PNG" : "已保存三张\(selected.title) PNG"
        } catch {message="保存失败，请更换文件夹。"}
    }
    func endWriting() {
        writing=false
        outputTimer?.invalidate()
        outputTimer=nil
    }
    func beginWriting(_ dir:URL) {
        endWriting()
        folder=dir;writing=true;hasNewFrame=true
        outputTimer=Timer.scheduledTimer(withTimeInterval:0.25,repeats:true){ [weak self] _ in
            DispatchQueue.main.async {self?.publish()}
        }
    }
    private func publish(){
        guard writing, !choosingFolder, phase == .live, let dir=folder, !outputBusy,
              hasNewFrame, frames.count==6 else {return}
        let images=frames
        hasNewFrame=false;outputBusy=true
        files.async {
            var failed=false
            do {try Rivers.save(images,to:dir)} catch {failed=true}
            let error=failed
            DispatchQueue.main.async {
                self.outputBusy=false
                if error && self.folder==dir && self.writing {self.endWriting();self.message="写入失败，已停止输出。"}
            }
        }
    }
}

import AppKit

final class EditWindow: NSWindow {
    override var canBecomeKey: Bool { true }
}

final class Selector: NSView {
    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }
    var boxes:[CGRect]
    var done: (([CGRect]?) -> Void)?
    private let colors:[NSColor] = [.systemMint,.systemYellow,.systemOrange]
    private var drag:(index:Int, point:CGPoint, initial:CGRect, corner:Int)?
    private var banner: CGRect { CGRect(x:bounds.midX - min(370,bounds.width/2-10),y:(bounds.height*0.607).rounded(),
                                        width:min(740,bounds.width-20),height:52) }
    init(size:CGSize,initial:[CGRect]) {
        boxes=initial
        super.init(frame:CGRect(origin:.zero,size:size))
        let row=NSStackView()
        row.orientation = .horizontal
        row.spacing=10
        let hint=NSTextField(labelWithString:"实线为牌河，虚线为副露。拖动色框或角点调整")
        hint.font = .systemFont(ofSize:14,weight:.medium)
        row.addArrangedSubview(hint)
        for (name,action) in [("重置",#selector(reset)),("取消  Esc",#selector(cancel)),("开始预览  ↵",#selector(accept))] {
            let b=NSButton(title:name,target:self,action:action)
            b.bezelStyle = .rounded
            if action == #selector(accept) { b.keyEquivalent="\r" }
            row.addArrangedSubview(b)
        }
        addSubview(row)
        row.translatesAutoresizingMaskIntoConstraints=false
        NSLayoutConstraint.activate([row.centerXAnchor.constraint(equalTo:centerXAnchor),
            row.topAnchor.constraint(equalTo:topAnchor,constant:banner.minY+11),
            row.heightAnchor.constraint(equalToConstant:30),row.widthAnchor.constraint(lessThanOrEqualToConstant:banner.width-16)])
        appearance=NSAppearance(named:.darkAqua)
    }
    required init?(coder:NSCoder) { fatalError() }
    @objc func accept() {done?(boxes)}
    @objc func cancel() {done?(nil)}
    @objc func reset() {boxes=Rivers.preset(bounds.size);needsDisplay=true}
    override func cancelOperation(_ sender:Any?) {cancel()}
    override func keyDown(with event:NSEvent){
        switch event.keyCode {
        case 53:cancel()
        case 36,76:accept()
        case 15:reset()
        default:super.keyDown(with:event)
        }
    }
    override func acceptsFirstMouse(for event:NSEvent?) -> Bool {true}
    private func corners(_ b:CGRect)->[CGPoint]{
        [CGPoint(x:b.minX,y:b.minY),CGPoint(x:b.maxX,y:b.minY),
         CGPoint(x:b.minX,y:b.maxY),CGPoint(x:b.maxX,y:b.maxY)]
    }
    override func mouseDown(with event:NSEvent){
        let p=convert(event.locationInWindow,from:nil)
        var nearest:CGFloat=11
        for i in boxes.indices {
            for (n,q) in corners(boxes[i]).enumerated(){
                let distance=hypot(q.x-p.x,q.y-p.y)
                if distance<nearest {
                    nearest=distance
                    drag=(i,p,boxes[i],n)
                }
            }
        }
        if drag != nil {return}
        if let i=boxes.firstIndex(where:{$0.contains(p)}) {drag=(i,p,boxes[i],-1)}
    }
    override func mouseDragged(with event:NSEvent) {
        guard let d=drag else{return}
        let p=convert(event.locationInWindow,from:nil)
        let a=d.initial, dx=(p.x-d.point.x).rounded(),dy=(p.y-d.point.y).rounded()
        if d.corner<0 {
            let x=min(max(a.minX+dx,0),bounds.maxX-a.width)
            let y=min(max(a.minY+dy,0),bounds.maxY-a.height)
            boxes[d.index]=CGRect(origin:CGPoint(x:x,y:y),size:a.size)
        } else {
            let l=d.corner%2==0, t=d.corner<2
            let x1=l ? max(0,min(a.minX+dx,a.maxX-36)) : a.minX
            let x2=l ? a.maxX : min(bounds.maxX,max(a.maxX+dx,a.minX+36))
            let y1=t ? max(0,min(a.minY+dy,a.maxY-36)) : a.minY
            let y2=t ? a.maxY : min(bounds.maxY,max(a.maxY+dy,a.minY+36))
            boxes[d.index]=CGRect(x:x1,y:y1,width:x2-x1,height:y2-y1)
        }
        needsDisplay=true
    }
    override func mouseUp(with event:NSEvent){drag=nil}
    private func outline(_ index:Int)->NSBezierPath {
        let path=NSBezierPath()
        let points=Rivers.outline(index,boxes[index])
        path.move(to:points[0])
        for pt in points.dropFirst(){path.line(to:pt)}
        path.close()
        return path
    }
    override func draw(_ r:NSRect){
        NSColor.black.withAlphaComponent(0.42).setFill()
        bounds.fill(using:.copy)
        if let context=NSGraphicsContext.current?.cgContext {
            context.saveGState()
            context.setBlendMode(.copy)
            NSColor.black.withAlphaComponent(0.01).setFill()
            for i in boxes.indices {outline(i).fill()}
            context.restoreGState()
        }
        for i in boxes.indices {
            let seat=i%3, group:PanelGroup=i<3 ? .rivers : .melds
            let b=boxes[i],color=colors[seat]
            let line=outline(i)
            if i>=3 {line.setLineDash([6,4], count:2, phase:0)}
            if i==3 || i==5 {
                color.withAlphaComponent(0.50).setStroke()
                let boundary=NSBezierPath(rect:b)
                boundary.lineWidth=1
                boundary.stroke()
            }
            color.setStroke();line.lineWidth=2;line.stroke()
            color.setFill()
            for p in corners(b){NSBezierPath(ovalIn:CGRect(x:p.x-4,y:p.y-4,width:8,height:8)).fill()}
            let text=NSAttributedString(string:"\(Rivers.names[seat].prefix(2))\(group.title)   ↺ \(Rivers.angles[seat])°",
                attributes:[.font:NSFont.systemFont(ofSize:13,weight:.semibold),.foregroundColor:NSColor.black])
            let s=text.size()
            let label=CGRect(x:min(max(0,b.midX-s.width/2-9),bounds.width-s.width-18),
                             y:b.minY>31 ? b.minY-28 : b.maxY+6,width:s.width+18,height:23)
            NSBezierPath(roundedRect:label,xRadius:6,yRadius:6).fill()
            text.draw(at:CGPoint(x:label.minX+9,y:label.midY-s.height/2))
        }
        NSColor(white:0.1,alpha:0.96).setFill()
        NSBezierPath(roundedRect:banner,xRadius:15,yRadius:15).fill()
    }
}

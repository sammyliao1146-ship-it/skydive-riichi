import SwiftUI
import AppKit

@main struct UITest {
    @MainActor static func main() throws {
        setbuf(stdout,nil)
        let args=CommandLine.arguments
        let input=URL(fileURLWithPath:args[1]),out=URL(fileURLWithPath:args[2])
        let app=NSApplication.shared
        app.setActivationPolicy(.accessory)
        app.finishLaunching()
        let session=Session()
        let images=Rivers.allIDs.compactMap{Rivers.load(input.appendingPathComponent($0+".png"))}
        precondition(images.count==6)
        session.frames=images;session.phase = .example
        let w=NSWindow(contentRect:NSRect(x:0,y:0,width:872,height:615),styleMask:[.titled,.resizable],backing:.buffered,defer:false)
        session.window=w
        let host=NSHostingView(rootView:RiverView(session:session))
        host.sizingOptions=[]
        w.contentView=host
        w.appearance=NSAppearance(named:.darkAqua)
        func snapshot(_ view:NSView,_ name:String) throws {
            view.layoutSubtreeIfNeeded()
            guard let bitmap=view.bitmapImageRepForCachingDisplay(in:view.bounds) else {fatalError("no bitmap")}
            view.cacheDisplay(in:view.bounds,to:bitmap)
            try bitmap.representation(using:.png,properties:[:])!.write(to:out.appendingPathComponent(name+".png"))
        }
        w.setContentSize(.init(width:906,height:762))
        func waitForLayout() {
            RunLoop.current.run(until:Date(timeIntervalSinceNow:0.12))
        }
        func reactionValue(_ view:NSView,_ key:String="riichi.reaction")->String? {
            if view.accessibilityIdentifier()==key,view.isAccessibilityElement() {
                precondition(view.accessibilityLabel()==(key=="riichi.draw" ? "摸牌建议":"鸣牌建议"))
                return view.accessibilityValue() as? String
            }
            for child in view.subviews {
                if let value=reactionValue(child,key) {return value}
            }
            return nil
        }
        waitForLayout()
        for space in [CGSize(width:185,height:82),CGSize(width:249,height:224),
                      CGSize(width:270,height:96),CGSize(width:771,height:223)] {
            for n in 1...24 {
                let layout=RiverGrid(count:n,space:space,expanded:space.width>500)
                for j in 0..<n {
                    let center=layout.center(j)
                    precondition(center.x-layout.tile.width/2>=0 && center.y-layout.tile.height/2>=0)
                    precondition(center.x+layout.tile.width/2<=space.width && center.y+layout.tile.height/2<=space.height)
                }
            }
        }
        let checks=[("watch",[5,5,4]),("board",[10,10,9]),("riichi",[9,10,0])]
        var previous=PreviewBatch(images)
        for (name,expected) in checks {
            let dir=out.appendingPathComponent(name)
            if !FileManager.default.fileExists(atPath:dir.path) {continue}
            let extra=Rivers.allIDs.compactMap{Rivers.load(dir.appendingPathComponent($0+".png"))}
            precondition(extra.count==6)
            let next=PreviewBatch(extra,previous:previous)
            precondition(next.faces.map(\.count)==expected)
            previous=next
            session.frames=extra
            waitForLayout()
            print(name,expected)
            for seat in 0..<3 {precondition(session.visibleTiles(seat).count==expected[seat])}
            try snapshot(host,name+"-enhanced")
            session.enhancedRivers=false
            waitForLayout()
            for seat in 0..<3 {precondition(session.visibleTiles(seat).isEmpty && session.displayImage(seat) === extra[seat])}
            try snapshot(host,name+"-original")
            session.enhancedRivers=true
        }
        session.frames=images
        waitForLayout()
        precondition((0..<3).map{session.visibleTiles($0).count}==[6,4,5])
        try snapshot(host,"empty")
        precondition(session.currentImages[0] === images[0] && session.group == .rivers)
        let rivers=session.results
        let table=session.table
        func ready() {
            let limit=Date().addingTimeInterval(8)
            while table.busy && Date()<limit { RunLoop.current.run(until:Date(timeIntervalSinceNow:0.015)) }
            precondition(!table.busy)
            waitForLayout()
        }
        func calculate(_ version:Int?,error:Bool=false) {
            table.calculate()
            ready()
            print("本局",table.revision as Any,table.answer,table.note,table.riverCounts)
            precondition(table.revision==version && table.problem==error,table.answer)
        }
        precondition(TileText.codes("北、西、三万、九筒、赤五索、白")=="4z 3z 3m 9p 0s 5z")
        let openRivers=["9万 1万 四万","2p 6p","7s 8s"]
        let nextRivers=["4m","6m","2z"]
        for (i,row) in rivers.enumerated() {row.replace(with:openRivers[i])}
        session.show(.melds)
        waitForLayout()
        let other=session.results
        for row in other {row.replace(with:"无")}
        precondition(table.count==6)
        table.form=TurnFields(position:"12356m456p78s1123z",discard:"9p1s",dora:"4p",remaining:"60",seat:"2z",wind:"1z")
        table.details=true
        other[1].replace(with:"?")
        calculate(nil,error:true)
        precondition(!table.form.position.isEmpty)
        other[1].replace(with:"无")
        calculate(0)
        precondition(table.current["left.river"]=="9m1m4m" && table.count==0)
        precondition(table.note.contains("jade-throne-2019-v2") && table.answer.contains("3z") && table.answer.contains("15 张"))
        precondition(table.form==TurnFields() && table.riverCounts.hasSuffix("2 · 3 · 2 · 2"))
        try snapshot(host,"round-open")
        table.details=false
        session.show(.rivers)
        waitForLayout()
        for (i,row) in rivers.enumerated() {row.replace(with:nextRivers[i])}
        precondition(table.changed)
        table.form=TurnFields(position:"七索",discard:"西",remaining:"56")
        table.calculate()
        table.calculate()
        ready()
        precondition(table.revision==1 && table.answer.contains("2z") && table.answer.contains("17 张"))
        precondition(table.riverCounts.hasSuffix("3 · 4 · 3 · 3") && !table.changed)
        try snapshot(host,"round-append")
        calculate(1)
        precondition(table.answer.contains("当前暗手") && table.riverCounts.hasSuffix("3 · 4 · 3 · 3"))
        rivers[0].replace(with:"444m")
        calculate(1,error:true)
        precondition(table.current["left.river"]=="9m1m4m4m")
        rivers[0].replace(with:"")
        other[0].replace(with:"777z@对家")
        calculate(1,error:true)
        other[0].replace(with:"")
        table.inspect()
        ready()
        precondition(!table.problem && table.revision==1)
        table.finish()
        ready()
        precondition(table.count==0 && !table.active && (rivers+other).allSatisfy{$0.text.isEmpty})
        let waiting="56p345m456s66m239s"
        table.form.position=waiting
        calculate(0)
        guard let plan=table.plan else {fatalError(table.answer)}
        precondition(plan.calls.contains(["上家打七筒","吃 · 用五筒、六筒，切九索"]))
        precondition(plan.draws.contains{$0[1]=="手切九索"} && plan.draws.contains{$0[1]=="摸切"})
        precondition(!table.answer.contains("等待摸牌") && table.answer.contains("摸切"))
        precondition(table.adviceCurrent && table.current["me.river"]=="" && table.reaction==nil)
        try snapshot(host,"turn-plan")
        let detail=NSHostingView(rootView:TurnPlanView(plan:plan).background(Color(red:0.082,green:0.157,blue:0.168)))
        detail.appearance=NSAppearance(named:.darkAqua)
        detail.frame=NSRect(x:0,y:0,width:450,height:490)
        waitForLayout()
        try snapshot(detail,"plan-details")
        table.form.position="四筒"
        precondition(!table.adviceCurrent)
        calculate(1)
        precondition(table.plan==nil && table.answer.contains("摸到四筒，手切九索"))
        precondition(reactionValue(host,"riichi.draw")==table.drawJSON && !table.drawJSON.isEmpty)
        let move=try DirectLink.parse(table.drawJSON)
        precondition(move["action"] as? String=="tedashi" && move["discard"] as? String=="9s")
        try snapshot(host,"hand-cut")
        table.finish()
        ready()
        precondition(table.plan==nil && table.drawJSON.isEmpty)
        table.form.position=waiting+"＋北"
        calculate(0)
        precondition(table.answer.contains("摸到北，摸切北"))
        let same=try DirectLink.parse(table.drawJSON)
        precondition(same["action"] as? String=="tsumogiri" && same["discard"] as? String=="4z")
        try snapshot(host,"draw-cut")
        table.form.discard="北"
        calculate(1)
        precondition(table.plan?.revision==1 && table.drawJSON.isEmpty)
        rivers[2].replace(with:"七筒")
        calculate(2)
        precondition(table.answer.contains("下家打七筒，过") && table.reaction?.action=="pass")
        let planLimit=Date().addingTimeInterval(5)
        while table.plan==nil && Date()<planLimit {waitForLayout()}
        precondition(table.plan?.revision==2 && table.answer.contains("下家打七筒，过"))
        table.finish()
        ready()
        print("Turn plan, read-only details, hand cut, draw cut and live pass priority passed")
        other[0].replace(with:"777z")
        table.form.position="12356m456p78s1123z"
        calculate(0)
        precondition(table.accepted["left"]?["melds"]=="777z")
        table.finish()
        ready()
        table.form.position=#"{"hand":"12356m456p78s1123z","seat":"2z","round_wind":"1z"}"#
        calculate(0)
        table.form.position=#"{"my_river":"3z","draw":"7s","opponents":{"left":{"river":"4m"},"opposite":{"river":"6m"},"right":{"river":"2z"}}}"#
        calculate(1)
        precondition(table.riverCounts.hasSuffix("1 · 1 · 1 · 1"))
        table.finish()
        ready()
        print("Local human, six boxes, retry, double click, rollback and reset passed")
        let vision=try BoardVision(url:Bundle.main.url(forResource:"glyphs",withExtension:"json"))
        let readAt=ProcessInfo.processInfo.systemUptime
        let seen=try vision.read(images)
        print("First six-region read (ms)",(ProcessInfo.processInfo.systemUptime-readAt)*1000)
        precondition(seen.boxes["left"]==["river":"1s2z5z1s5s7p","melds":"9s7s8s"])
        precondition(seen.boxes["opposite"]==["river":"3z2z2p4z","melds":"无"])
        precondition(seen.boxes["right"]==["river":"3s6m1s8m3m","melds":"7s0s6s | 7z7z7z"])
        var gate=StableBoard()
        precondition(gate.push(seen,at:1)==nil && gate.push(seen,at:1.1)==nil)
        precondition(gate.push(nil,at:1.2)==nil && gate.push(seen,at:1.3)==nil)
        precondition(gate.push(seen,at:1.4)==nil && gate.push(seen,at:1.5)==seen)
        precondition(gate.push(seen,at:2.5)==nil)
        table.switchMode(true)
        session.sample(images)
        waitForLayout()
        precondition(table.count==0 && !table.active)
        session.phase = .live
        func replay(_ count:Int=5) {
            for _ in 0..<count {session.sample(images);waitForLayout()}
            ready()
            print("Sample",table.revision as Any,table.liveStatus,table.answer)
        }
        let opening=#"{"hand":"56p345m456s66m239s","boxes":{"left":{"river":"1s2z5z1s5s","melds":"978s"},"opposite":{"river":"3z2z2p4z","melds":"无"},"right":{"river":"3s6m1s8m3m","melds":"706s | 777z"}}}"#
        table.switchMode(false)
        table.form.position=opening
        calculate(0)
        precondition(table.reaction==nil)
        table.switchMode(true)
        replay()
        guard let chi=table.reaction else {fatalError(table.answer)}
        precondition(chi.action=="chi" && chi.source=="left" && chi.tile=="7p" && table.canResolve)
        precondition(table.answer.contains("五筒、六筒") && table.answer.contains("九索"))
        precondition(table.current["me.melds"]=="" && table.current["me.river"]=="")
        let machine=try DirectLink.parse(chi.json)
        precondition(machine["consume"] as? [String]==["5p","6p"] && machine["discard"] as? String=="9s")
        try snapshot(host,"chi")
        precondition(reactionValue(host)==chi.json,"unreadable riichi.reaction")
        table.unverifiedFrame()
        waitForLayout()
        precondition(reactionValue(host)=="")
        precondition(!table.canResolve)
        table.resolve(chi,record:true)
        precondition(!table.busy)
        replay()
        precondition(table.canResolve && table.reaction?.id==chi.id && table.revision==1)
        var after=seen
        after.boxes["left"]?["river"]="1s2z5z1s5s"
        table.observe(after)
        waitForLayout()
        precondition(reactionValue(host)=="")
        precondition(table.sourceGone && !table.busy && table.reaction?.id==chi.id)
        table.resolve(chi,record:true)
        table.resolve(chi,record:true)
        ready()
        precondition(table.revision==2 && table.current["me.melds"]=="5p6p7p",table.answer)
        precondition(table.current["me.river"]=="9s" && table.current["left.river"]=="1s2z5z1s5s")
        precondition(table.current["hand"]=="3m4m5m4s5s6s6m6m2s3s")
        table.observe(seen)
        precondition(!table.busy && table.revision==2)
        table.observe(after)
        ready()
        precondition(!table.problem && table.revision==2 && table.reaction==nil)
        table.finish()
        ready()
        table.form.position=opening.replacingOccurrences(of:"56p",with:"77p")
        calculate(0)
        table.switchMode(true)
        replay()
        guard let pon=table.reaction else {fatalError(table.answer)}
        precondition(pon.action=="pon" && table.answer.contains("七筒、七筒"))
        try snapshot(host,"pon")
        precondition(reactionValue(host)==pon.json)
        table.resolve(chi,record:true)
        precondition(!table.busy)
        table.resolve(pon,record:false)
        ready()
        precondition(table.revision==1 && table.reaction==nil && table.current["me.melds"]=="")
        precondition((reactionValue(host) ?? "").isEmpty)
        print("AppKit riichi.reaction payload and invalidation passed")
        table.finish()
        ready()
        table.form.position="555z123456m78p22s"
        calculate(0)
        rivers[2].replace(with:"白")
        calculate(1)
        precondition(table.reaction?.action=="need_remaining_tiles")
        table.form.remaining="30"
        calculate(2)
        guard let kan=table.reaction else {fatalError(table.answer)}
        precondition(kan.action=="daiminkan" && table.answer.contains("大明杠白"))
        table.resolve(kan,record:true)
        ready()
        precondition(table.revision==3 && table.current["me.melds"]=="5z5z5z5z")
        precondition(table.current["me.river"]=="" && table.current["right.river"]=="")
        table.finish()
        ready()
        table.form.position="123m456p78s1155z9p"
        calculate(0)
        rivers[0].replace(with:"9m")
        rivers[1].replace(with:"白")
        calculate(1)
        guard let ambiguous=table.reaction else {fatalError(table.answer)}
        precondition(ambiguous.action=="verify_source" && ambiguous.confirmLabel==nil)
        table.lastDiscard("opposite",for:ambiguous)
        ready()
        precondition(table.reaction?.action=="pon" && table.revision==1)
        table.finish()
        ready()
        print("Live 7p, hand-dependent chi/pon, dismissal, claim, kan and source verification passed")
        table.switchMode(true)
        replay()
        precondition(table.boxes==seen.boxes && !table.active,table.liveStatus)
        table.form.position="12356m456p78s1123z"
        calculate(0)
        precondition(table.current["right.melds"]=="7z7z7z | 7s0s6s")
        replay()
        precondition(table.revision==0 && !table.problem)
        table.finish()
        ready()
        precondition(!table.automatic && table.count==0)
        for (i,seat) in Seat.allCases.enumerated() {
            let row=seen.boxes[seat.key]!
            rivers[i].replace(with:i==0 ? "1s2z5z1s5s" : row["river"]!)
            other[i].replace(with:row["melds"]!)
        }
        table.form.position="12356m456p78s1123z"
        calculate(0)
        table.switchMode(true)
        table.form.discard="西"
        replay()
        precondition(table.revision==1 && !table.problem,table.answer)
        precondition(table.form.discard=="西" && table.current["me.river"]=="")
        precondition(table.riverCounts.hasSuffix("0 · 6 · 4 · 5"))
        replay()
        precondition(table.revision==1 && !table.busy)
        table.form.discard=""
        var notice=seen
        notice.boxes["opposite"]?["river"]="3z2z2p4z4z"
        notice.ready=["opposite"]
        table.observe(notice)
        ready()
        precondition(table.revision==2 && table.threats==["opposite"] && !table.risky.isEmpty)
        precondition(table.current["opposite.river"]=="3z2z2p4z4z")
        try snapshot(host,"live")
        table.observe(notice)
        precondition(!table.busy && table.revision==2)
        table.observe(seen)
        ready()
        precondition(table.problem && table.revision==2)
        table.observe(seen)
        precondition(!table.busy)
        table.amend("hand","123m")
        table.saveEdits()
        ready()
        precondition(!table.automatic && table.problem && table.dirty && table.revision==2)
        table.undoEdits()
        ready()
        table.amend("opposite.river","西 南 2p 北")
        table.amend("opposite.ready","0")
        table.amend("hand","12356m456p78s1124z")
        table.saveEdits()
        ready()
        precondition(!table.dirty && !table.problem && table.revision==3,table.answer)
        precondition(table.current["hand"]?.hasSuffix("4z")==true && table.threats.isEmpty)
        precondition(table.current["opposite.river"]=="3z2z2p4z")
        table.switchMode(true)
        table.observe(notice)
        ready()
        precondition(table.revision==3 && table.threats.isEmpty && !table.problem)
        replay()
        precondition(table.revision==3 && !table.problem)
        table.switchMode(false)
        waitForLayout()
        precondition(table.count==0)
        rivers[0].replace(with:"7p")
        precondition(table.boxes["left"]?["river"]=="7p")
        calculate(4)
        precondition(table.current["left.river"]=="1s2z5z1s5s7p7p")
        table.switchMode(true)
        session.sample(images)
        session.stop()
        ready()
        precondition(!table.problem && table.revision==4)
        table.finish()
        ready()
        if ProcessInfo.processInfo.environment["BENCHMARK_WATCH"]=="1" {
            var times=[Double]()
            session.phase = .live
            session.frames=images
            for i in 0..<20 {
                let t=ProcessInfo.processInfo
                let request=i%2==0 ? opening:opening.replacingOccurrences(of:"56p",with:"77p")
                table.form.position=request
                table.calculate()
                ready()
                precondition(table.revision==0 && !table.problem,table.answer)
                table.switchMode(true)
                let start=t.systemUptime
                var next=start
                while table.revision==0 && t.systemUptime-start<2 {
                    if t.systemUptime>=next {
                        session.sample(images)
                        next+=0.05
                    }
                    RunLoop.current.run(until:Date(timeIntervalSinceNow:0.003))
                }
                times.append(1000*(t.systemUptime-start))
                precondition(!table.problem && table.revision==1 && table.riverCounts.hasSuffix("0 · 6 · 4 · 5"))
                precondition(table.reaction?.action==(i%2==0 ? "chi":"pon"))
                table.finish()
                ready()
            }
            print("20 offline frame-to-call trials, P90 ms",times.sorted()[17],"max",times.max()!)
            precondition(times.sorted()[17]<1000)
        }
        session.frames=images;session.phase = .example
        print("Stable frame replay, automatic/manual, risk, edit, no duplicate, cancellation passed")
        let typed=["1s 2z 5z 1s 5s 7p","3z 2z 2p 4z","3s 6m 1s 8m 3m"]
        let meldText=["789s","无","067s | 777z"]
        let expectedIDs=[["riverRecognition.left","riverRecognition.opposite","riverRecognition.right"],
                         ["meldRecognition.left","meldRecognition.opposite","meldRecognition.right"]]
        func enter(_ values:[String]) {
            for seat in Seat.allCases {
                let i=seat.rawValue, row=session.results[i], field=row.editor!
                precondition(field.isEditable && field.isSelectable && field.window===w)
                precondition(field.accessibilityRole()?.rawValue=="AXTextArea")
                precondition(field.accessibilityIdentifier()==expectedIDs[session.group.rawValue][i])
                precondition(field.accessibilityLabel()==seat.title+session.group.title+"识别结果")
                print(row.identifier,row.label)
                let old=session.results.map{$0.text}
                session.focus(seat)
                precondition(w.firstResponder === field)
                field.insertText(values[i],replacementRange:field.selectedRange())
                waitForLayout()
                precondition(row.text==values[i] && field.string==values[i])
                for j in 0..<3 where i != j {precondition(old[j]==session.results[j].text)}
            }
        }
        func verify(_ values:[String]) {
            precondition(session.results.map{$0.text}==values)
            for (i,row) in session.results.enumerated(){
                precondition(row.editor?.string==values[i] && row.editor?.window === w)
            }
        }
        enter(typed)
        verify(typed)
        table.form.position="12356m456p78s1123z"
        calculate(0)
        try snapshot(host,"combined")
        table.finish()
        ready()
        table.close()
        enter(typed)
        verify(typed)
        try snapshot(host,"demo")
        let center=rivers[1].editor!
        session.focus(.opposite)
        center.setSelectedRange(NSRange(location:1,length:2))
        for _ in 0..<8 {session.enhancedRivers.toggle();session.frames=images;waitForLayout();verify(typed)}
        precondition(center.selectedRange()==NSRange(location:1,length:2))
        session.focus()
        precondition(center.selectedRange().length==typed[1].utf16.count)
        rivers[1].clear()
        waitForLayout()
        verify([typed[0],"",typed[2]])
        center.undoManager?.undo()
        waitForLayout()
        verify(typed)
        center.undoManager?.redo()
        waitForLayout()
        verify([typed[0],"",typed[2]])
        let file=out.appendingPathComponent("result.txt")
        func load(_ value:String) throws {
            try value.write(to:file,atomically:true,encoding:.utf8)
            try session.readResult(file)
            waitForLayout()
        }
        try load("对家：" + typed[1])
        verify(typed)
        try load("right  2p ? 3m\r\nleft=1s 1s 0s")
        verify(["1s 1s 0s",typed[1],"2p ? 3m"])
        try load(typed.joined(separator:"\n"))
        verify(typed)
        try load(session.pageText)
        verify(typed)
        for invalid in ["上家 1z\n上家 9s","1z 3s","上家 1m\n对家 2m\n无标签","\n","下家：","左  1m\n中  2p"] {
            do {try load(invalid);fatalError("unrecognized or duplicate seat accepted")} catch {}
            verify(typed)
        }
        try Data([255,254,128]).write(to:file)
        do {try session.readResult(file);fatalError("invalid file accepted")} catch {}
        verify(typed)
        session.magnify(1)
        waitForLayout()
        precondition(session.enlarged==1 && session.results[1].editor?.window===w)
        try snapshot(host,"enlarged-river")
        session.focus(.right)
        waitForLayout()
        verify(typed)
        precondition(session.enlarged==nil && w.firstResponder === session.results[2].editor)
        session.show(.melds)
        waitForLayout()
        let melds=session.results
        precondition(session.currentImages[2] === images[5])
        verify(["","",""])
        precondition((0..<3).allSatisfy{session.visibleTiles($0).isEmpty})
        enter(meldText)
        try snapshot(host,"melds")
        precondition(session.displayImage(0).width<images[3].width)
        precondition(session.displayImage(1).width==images[4].width)
        precondition(session.displayImage(2).width<images[5].width)
        session.focusMelds=false
        waitForLayout()
        precondition(session.displayImage(0) === images[3])
        try snapshot(host,"full-melds")
        session.focusMelds=true
        session.magnify(2)
        waitForLayout()
        try snapshot(host,"enlarged")
        for i in 0..<16 {
            let meld = i%2==1
            session.show(meld ? .melds : .rivers)
            session.frames=images
            waitForLayout()
            precondition(session.currentImages[0] === images[meld ? 3 : 0])
            verify(meld ? meldText : typed)
            precondition(session.phase == .example && session.enlarged==nil)
        }
        try load("opposite 555z")
        verify([meldText[0],"555z",meldText[2]])
        try load("对家 无")
        verify(meldText)
        melds[0].clear()
        waitForLayout()
        verify(["",meldText[1],meldText[2]])
        melds[0].editor!.undoManager?.undo()
        waitForLayout()
        verify(meldText)
        session.show(.rivers)
        session.phase = .live
        session.vertical=true
        w.setContentSize(.init(width:352,height:853))
        waitForLayout()
        verify(typed)
        let color=center.textStorage?.attribute(.foregroundColor,at:0,effectiveRange:nil) as? NSColor
        precondition((color?.usingColorSpace(.genericGray)?.whiteComponent ?? 0) > 0.8,"low contrast")
        try snapshot(host,"narrow")
        session.show(.melds)
        waitForLayout()
        verify(meldText)
        try snapshot(host,"vertical-melds")
        session.writing=true
        session.calculatorVisible=false
        w.setContentSize(.init(width:290,height:635))
        waitForLayout()
        try snapshot(host,"minimum")
        session.writing=false
        session.vertical=false
        w.setContentSize(.init(width:626,height:342))
        waitForLayout()
        try snapshot(host,"small-wide")
        let picker=Selector(size:CGSize(width:1487,height:900),initial:Rivers.preset(.init(width:1487,height:900)))
        w.contentView=picker
        w.setContentSize(.init(width:1487,height:900))
        var accepted=false
        picker.done={ r in accepted=r==Rivers.preset(.init(width:1487,height:900)) }
        precondition(picker.boxes.count==6)
        picker.boxes[3].origin.x += 15
        precondition(picker.boxes[0]==Rivers.preset(picker.bounds.size)[0])
        picker.reset();picker.accept()
        precondition(accepted)
        try snapshot(picker,"calibrate")
        let directory=out.appendingPathComponent("latest")
        try FileManager.default.createDirectory(at:directory,withIntermediateDirectories:true)
        session.beginWriting(directory)
        session.show(.rivers)
        precondition(session.writing && session.phase == .live)
        waitForLayout()
        session.show(.melds)
        precondition(session.writing && session.phase == .live)
        RunLoop.current.run(until:Date(timeIntervalSinceNow:0.8))
        for (i,key) in Rivers.allIDs.enumerated(){
            let saved=Rivers.load(directory.appendingPathComponent(key+".png"))!
            precondition(saved.width==images[i].width && saved.height==images[i].height)
            precondition(CFEqual(saved.dataProvider!.data!,images[i].dataProvider!.data!))
        }
        session.stop()
        precondition(!session.writing && session.frames.isEmpty && melds.map{$0.text}==meldText && rivers.map{$0.text}==typed)
        print("Six views, 16 switches, separate editors, zoom, selector and six PNGs passed")
    }
}

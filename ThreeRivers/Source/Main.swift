import SwiftUI
import AppKit

// Choose the largest face size that fits the whole river, with no scrolling.
// The per-seat reading order remains left to right, then top to bottom.
struct RiverGrid {
    static let aspect=Clarity.target.height/Clarity.target.width
    let columns:Int
    let step:CGSize
    let tile:CGSize
    let origin:CGPoint
    init(count:Int,space:CGSize,expanded:Bool) {
        let gap:CGFloat=space.height<125 ? 2 : 3
        var cols=1, best:CGFloat=0
        let limit:CGFloat=expanded ? 175 : 108
        for n in 1...max(count,1) {
            let rows=(count+n-1)/n
            let byWidth=(space.width+gap)/CGFloat(n)-gap
            let byHeight=((space.height+gap)/CGFloat(max(rows,1))-gap)/Self.aspect
            let size=min(limit,byWidth,byHeight)
            // Preserve the table's natural six-column rows for near ties.
            if size>best || (n==6 && size>=best*0.94) {cols=n;best=size}
        }
        columns=cols
        tile=CGSize(width:floor(best*2)/2,height:floor(best*Self.aspect*2)/2)
        step=CGSize(width:tile.width+gap,height:tile.height+gap)
        let lines=CGFloat((count+cols-1)/cols)
        origin=CGPoint(x:floor((space.width+gap-CGFloat(cols)*step.width)/2),
                       y:floor((space.height+gap-lines*step.height)/2))
    }
    func center(_ index:Int) -> CGPoint {
        CGPoint(x:origin.x+CGFloat(index % columns)*step.width+tile.width/2,
                y:origin.y+CGFloat(index / columns)*step.height+tile.height/2)
    }
}

private struct TileStrip:View {
    let tiles:[CGImage]
    let size:CGSize
    let expanded:Bool
    var body:some View {
        let layout=RiverGrid(count:tiles.count,space:size,expanded:expanded)
        ZStack(alignment:.topLeading) {
            ForEach(tiles.indices,id:\.self) { index in
                Image(decorative:tiles[index],scale:1)
                    .resizable().interpolation(.high)
                    .frame(width:layout.tile.width,height:layout.tile.height)
                    .clipShape(RoundedRectangle(cornerRadius:layout.tile.width*0.075,style:.continuous))
                    .position(layout.center(index))
            }
        }
        .frame(width:size.width,height:size.height)
    }
}

struct RiverView: View {
    @ObservedObject var session:Session
    let colors:[Color] = [.mint,.yellow,.orange]
    var status:String {
        switch session.phase {
        case .example: return "截图示例"
        case .stopped: return "已停止"
        case .starting: return "连接中"
        case .live: return session.writing ? "写入中" : "实时"
        }
    }
    func pane(_ i:Int) -> some View {
        let tiles=session.visibleTiles(i)
        return VStack(spacing:4) {
            HStack(spacing:5) {
                Circle().fill(colors[i]).frame(width:7,height:7)
                Text(Rivers.names[i]).font(.system(size:12,weight:.semibold))
                if session.group == .rivers && session.enhancedRivers && session.frames.count==6 {
                    Text(tiles.isEmpty ? "全区" : "\(tiles.count) 张")
                        .font(.system(size:11,weight:.medium).monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button {session.magnify(i)} label: {
                    Image(systemName:session.enlarged == nil ? "arrow.up.left.and.arrow.down.right" : "arrow.down.right.and.arrow.up.left")
                        .font(.system(size:10))
                }
                .buttonStyle(.borderless)
                .accessibilityLabel((session.enlarged == nil ? "放大" : "收起")+Rivers.names[i])
                .help(session.enlarged == nil ? "放大这家，也可连点画面两次" : "返回三家")
                Text("↺ \(Rivers.angles[i])°").foregroundStyle(.secondary).font(.system(size:11,weight:.medium).monospacedDigit())
            }.padding(.horizontal,9).padding(.top,7)
            GeometryReader { g in
                if session.frames.count==6 {
                    Group {
                        if tiles.isEmpty {
                            Image(decorative:session.displayImage(i),scale:1)
                                .resizable().interpolation(.high).scaledToFit()
                                .frame(width:g.size.width,height:g.size.height,alignment:session.group == .melds ? .center : .top)
                        } else {
                            TileStrip(tiles:tiles,size:g.size,expanded:session.enlarged != nil)
                        }
                    }
                    .contentShape(Rectangle()).onTapGesture(count:2){session.magnify(i)}
                } else {
                    ZStack {
                        if session.phase == .starting {ProgressView().controlSize(.small)}
                        else {Image(systemName:"viewfinder").font(.title).foregroundStyle(.tertiary)}
                    }.frame(maxWidth:.infinity,maxHeight:.infinity)
                }
            }.padding(5)
            ResultsPanel(notes:session.results[i],table:session.table, tint:colors[i], compact:session.vertical && session.enlarged==nil)
                .id(session.results[i].identifier)
        }
        .background(Color.white.opacity(0.065),in:RoundedRectangle(cornerRadius:10))
    }
    var body:some View {
        VStack(spacing:8) {
            HStack(spacing:5) {
                HStack(spacing:2) {
                    ForEach(PanelGroup.allCases,id:\.self){ page in
                        Button { session.show(page) } label: {
                            Text(page.title).font(.system(size:12,weight:.semibold)).fixedSize()
                                .padding(.horizontal,6).frame(height:23)
                                .foregroundStyle(session.group==page ? Color.black : Color.white.opacity(0.8))
                                .background(session.group==page ? Color.mint : Color.clear,in:RoundedRectangle(cornerRadius:6))
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier(page == .rivers ? "showRivers":"showMelds")
                        .accessibilityValue(session.group == page ? "已选中" : "未选中")
                        .help(page.title + (page == .rivers ? "  ⌘1" : "  ⌘2"))
                    }
                }
                .padding(2).background(Color.white.opacity(0.095),in:RoundedRectangle(cornerRadius:8))
                Spacer(minLength:0)
                Circle().fill(session.phase == .live ? Color.mint : Color.orange).frame(width:7,height:7)
                Text(status).font(.system(size:11,weight:.medium)).lineLimit(1).minimumScaleFactor(0.8)
                Spacer(minLength:0)
                if session.group == .rivers {
                    if session.vertical {
                        Button(session.enhancedRivers ? "看原图" : "清晰") {session.enhancedRivers.toggle()}
                            .font(.system(size:12,weight:.medium)).fixedSize()
                            .foregroundStyle(session.enhancedRivers ? Color.mint : Color.primary)
                            .help("在放大牌面和完整选区之间切换")
                    } else {
                        HStack(spacing:2) {
                            ForEach([true,false],id:\.self){ clear in
                                Button {session.enhancedRivers=clear} label: {
                                    Text(clear ? "清晰" : "原图").font(.system(size:12,weight:.semibold))
                                        .padding(.horizontal,6).frame(height:23)
                                        .foregroundStyle(session.enhancedRivers==clear ? Color.black : Color.white.opacity(0.8))
                                        .background(session.enhancedRivers==clear ? Color.mint : Color.clear,in:RoundedRectangle(cornerRadius:6))
                                        .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier(clear ? "enhancedRivers" : "fullRivers")
                                .accessibilityValue(session.enhancedRivers==clear ? "已选中" : "未选中")
                                .help(clear ? "按弃牌顺序放大并自动换行，遇到不规则牌面会显示全区" : "核对原始位置和横置牌，导出始终使用原图")
                            }
                        }.padding(2).background(Color.white.opacity(0.095),in:RoundedRectangle(cornerRadius:8))
                    }
                } else {
                    Button(session.focusMelds ? "看全区" : "聚焦") {session.focusMelds.toggle()}
                        .font(.system(size:12,weight:.medium)).fixedSize()
                        .foregroundStyle(session.focusMelds ? Color.mint : Color.primary)
                        .help("聚焦会放大亮色牌面附近的区域，导出始终使用完整选区")
                }
                Button(session.vertical ? "横排" : "竖排"){session.layout()}.font(.system(size:12,weight:.medium))
                    .help("切换横排和竖排")
                Button {session.pin()} label:{Image(systemName:session.pinned ? "pin.fill":"pin")}
                    .foregroundStyle(session.pinned ? Color.mint : Color.primary)
                    .help(session.pinned ? "取消置顶":"保持置顶")
            }.buttonStyle(.borderless).padding(.horizontal,4)
            let layout = session.vertical ? AnyLayout(VStackLayout(spacing:7)) : AnyLayout(HStackLayout(spacing:7))
            layout { ForEach(session.enlarged.map { [$0] } ?? [0,1,2],id:\.self) { i in pane(i) } }
            RecordingMode(table:session.table,vertical:session.vertical)
            if session.calculatorVisible {
                DecisionPanel(table:session.table,vertical:session.vertical)
            }
            if session.phase == .example {
                Text(session.vertical ? "示例图不记牌，框选六区开始预览" : "示例图不记牌。框选六区后按回车开始实时预览，选「自动」可识别并追加。")
                    .foregroundStyle(.secondary).font(.system(size:12)).lineLimit(1)
            } else if !session.message.isEmpty {
                Text(session.message).foregroundStyle(.secondary).font(.system(size:12)).lineLimit(1).help(session.message)
            }
            HStack(spacing:6){
                Button(session.active ? "重新框选":"框选六区"){session.select()}
                    .buttonStyle(.borderedProminent).tint(Color(red:0.07,green:0.55,blue:0.50))
                    .keyboardShortcut("r",modifiers:.command)
                if session.active {
                    Button("停止"){session.stop()}.keyboardShortcut(".",modifiers:.command)
                }
                Spacer(minLength:0)
                Button {session.toggleCalculator()} label:{
                    if session.vertical {
                        Image(systemName:session.calculatorVisible ? "square.grid.3x3.fill" : "square.grid.3x3")
                    } else {
                        Label(session.calculatorVisible ? "收起直算" : "雀魂直算",systemImage:"square.grid.3x3")
                    }
                }.accessibilityLabel(session.calculatorVisible ? "收起直算" : "雀魂直算")
                    .accessibilityIdentifier("riichi.toggle").keyboardShortcut("0",modifiers:.command)
                    .help("显示或收起本机计算  ⌘0")
                if session.phase == .live {
                    Button {session.export(continuous:false)} label:{
                        Label("保存三张",systemImage:"camera").labelStyle(.iconOnly)
                    }.help("保存当前三张"+session.group.title+"截图  ⌘S").keyboardShortcut("s",modifiers:.command)
                    Menu {
                        Button(session.writing ? "停止更新 PNG" : "持续更新六张 PNG…"){session.export(continuous:true)}
                        if let folder=session.folder {Button("打开输出文件夹"){NSWorkspace.shared.open(folder)}}
                    } label:{Image(systemName:session.writing ? "folder.fill":"ellipsis.circle")}
                    .fixedSize().help("持续输出到文件夹")
                }
            }
        }.padding(10).background(Color(red:0.055,green:0.088,blue:0.105))
            .preferredColorScheme(.dark)
            .frame(minWidth:290,minHeight:315)
    }
}

@MainActor final class Delegate:NSObject,NSApplicationDelegate,NSWindowDelegate {
    let session=Session()
    var window:NSWindow!
    @objc func focusResults(){session.focus()}
    @objc func focusSeat(_ item:NSMenuItem) {
        guard let seat=Seat(rawValue:item.tag) else {return}
        session.focus(seat)
    }
    @objc func copyPage(){
        let pb=NSPasteboard.general
        pb.clearContents()
        pb.setString(session.pageText,forType:.string)
    }
    @objc func copySkill(_ sender:NSMenuItem) {
        guard let url=Bundle.main.url(forResource:sender.tag==1 ? "Play" : "SKILL",withExtension:"md"),
              let instructions=try? String(contentsOf:url,encoding:.utf8) else {
            NSSound.beep()
            return
        }
        let pb=NSPasteboard.general
        pb.clearContents()
        pb.setString(instructions,forType:.string)
    }
    @objc func showRivers(){session.show(.rivers)}
    @objc func showMelds(){session.show(.melds)}
    @objc func focusTurn() {
        guard session.editor == nil else {return}
        if !session.calculatorVisible {session.toggleCalculator()}
        DispatchQueue.main.async {NotificationCenter.default.post(name:.focusTurn,object:nil)}
    }
    func applicationDidFinishLaunching(_ notification:Notification) {
        let menu=NSMenu(), root=NSMenuItem()
        menu.addItem(root);root.submenu=NSMenu()
        root.submenu?.addItem(withTitle:"关闭窗口",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        root.submenu?.addItem(withTitle:"退出雀魂助手",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit=NSMenu(title:"编辑")
        let editItem=NSMenuItem()
        menu.addItem(editItem)
        editItem.submenu=edit
        edit.addItem(withTitle:"撤销",action:NSSelectorFromString("undo:"),keyEquivalent:"z")
        edit.addItem(withTitle:"重做",action:NSSelectorFromString("redo:"),keyEquivalent:"Z")
        edit.addItem(.separator())
        edit.addItem(withTitle:"剪切",action:#selector(NSText.cut(_:)),keyEquivalent:"x")
        edit.addItem(withTitle:"复制",action:#selector(NSText.copy(_:)),keyEquivalent:"c")
        edit.addItem(withTitle:"粘贴",action:#selector(NSText.paste(_:)),keyEquivalent:"v")
        edit.addItem(withTitle:"全选",action:#selector(NSText.selectAll(_:)),keyEquivalent:"a")
        edit.addItem(.separator())
        let focus=edit.addItem(withTitle:"编辑当前识别结果",action:#selector(focusResults),keyEquivalent:"l")
        focus.target=self
        for seat in Seat.allCases {
            let item=edit.addItem(withTitle:"编辑"+seat.title+"识别结果",action:#selector(focusSeat(_:)),keyEquivalent:String(seat.rawValue+3))
            item.tag=seat.rawValue
            item.target=self
        }
        let copy=edit.addItem(withTitle:"复制三家结果",action:#selector(copyPage),keyEquivalent:"c")
        copy.keyEquivalentModifierMask=[.command,.shift];copy.target=self
        let views=NSMenu(title:"显示")
        let viewItem=NSMenuItem()
        menu.addItem(viewItem)
        viewItem.submenu=views
        views.addItem(withTitle:"三家牌河",action:#selector(showRivers),keyEquivalent:"1").target=self
        views.addItem(withTitle:"三家副露",action:#selector(showMelds),keyEquivalent:"2").target=self
        views.addItem(withTitle:"编辑本巡局面",action:#selector(focusTurn),keyEquivalent:"6").target=self
        let skydive=NSMenu(title:"Skydive")
        let skillItem=NSMenuItem()
        menu.addItem(skillItem)
        skillItem.submenu=skydive
        skydive.addItem(withTitle:"复制三家识别技能",action:#selector(copySkill(_:)),keyEquivalent:"").target=self
        let play=skydive.addItem(withTitle:"复制本机直算技能",action:#selector(copySkill(_:)),keyEquivalent:"")
        play.target=self
        play.tag=1
        NSApp.mainMenu=menu
        let w=NSWindow(contentRect:NSRect(x:0,y:0,width:815,height:470),styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        window=w;session.window=w
        w.isReleasedWhenClosed=false;w.delegate=self
        w.title="雀魂助手"; w.appearance=NSAppearance(named:.darkAqua)
        w.isMovableByWindowBackground=true
        w.level = .floating; w.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
        let host=NSHostingView(rootView:RiverView(session:session))
        host.sizingOptions=[]
        w.contentView=host
        let maxHeight=(NSScreen.main?.visibleFrame.height ?? 896)-48
        w.contentMinSize=NSSize(width:716,height:min(656,maxHeight))
        w.setContentSize(NSSize(width:906,height:min(762,maxHeight)))
        w.center()
        w.makeKeyAndOrderFront(nil)
        _ = try? session.table.prepare()
        NSApp.activate()
    }
    func application(_ sender:NSApplication, openFiles filenames:[String]) {
        do {
            guard filenames.count == 1 else {throw CocoaError(.fileReadUnknown)}
            try session.readResult(URL(fileURLWithPath:filenames[0]))
            sender.reply(toOpenOrPrint:.success)
        } catch {
            let alert=NSAlert()
            alert.messageText="识别结果未更新"
            alert.informativeText="使用 UTF-8 的 .txt 文件（最多 64 KB）。按“上家 1m 2p”格式每家写一行，或按上家、对家、下家顺序写满三行。未标座位的单行不会写入。"
            alert.runModal()
            sender.reply(toOpenOrPrint:.failure)
        }
    }
    func applicationDidChangeScreenParameters(_ notification:Notification){session.screenChanged()}
    func windowWillClose(_ notification:Notification){NSApp.terminate(nil)}
    func applicationWillTerminate(_ notification:Notification){session.table.close();session.stop()}
}
#if !UITEST
@main struct Entry {
    @MainActor static func main(){
        if CommandLine.arguments.dropFirst().first=="--check-local" {
            DirectLink.checkLocal()
            return
        }
        let app=NSApplication.shared
        app.setActivationPolicy(.regular)
        let delegate=Delegate()
        app.delegate=delegate
        withExtendedLifetime(delegate){app.run()}
    }
}

#endif

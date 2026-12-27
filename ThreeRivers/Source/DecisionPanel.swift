import SwiftUI

private struct TileEntry:View {
    let title:String
    let prompt:String
    let key:String
    @Binding var value:String
    var body:some View {
        TextField(prompt,text:$value)
            .font(.system(size:13,weight:.medium,design:.monospaced))
            .textFieldStyle(.plain).autocorrectionDisabled()
            .lineLimit(1)
            .padding(.horizontal,8).frame(height:29)
            .background(Color.black.opacity(0.23),in:RoundedRectangle(cornerRadius:6))
            .overlay(RoundedRectangle(cornerRadius:6).stroke(Color.white.opacity(0.14)))
            .accessibilityIdentifier("riichi."+key).accessibilityLabel(title)
            .help(title+"  ·  "+prompt)
    }
}

struct DecisionPanel:View {
    @ObservedObject var table:LocalTable
    let vertical:Bool
    @FocusState private var focus:Bool
    private let accent=Color(red:0.39,green:0.93,blue:0.79)
    private let winds=["东","南","西","北"]

    func wind(_ label:String,_ key:String,_ value:Binding<String>) -> some View {
        Menu {
            Button("未知"){value.wrappedValue=""}
            ForEach(0..<4,id:\.self) { i in Button(winds[i]){value.wrappedValue="\(i+1)z"} }
        } label:{
            Text(value.wrappedValue.isEmpty ? label : label+String(winds[(Int(value.wrappedValue.prefix(1)) ?? 1)-1]))
                .font(.system(size:12))
        }.fixedSize().accessibilityIdentifier("riichi."+key).help("选择"+label+"，未知时留空")
    }

    private var entry:some View {
        VStack(spacing:7) {
            HStack(spacing:6) {
                Image(systemName:"square.grid.3x3.fill").foregroundStyle(accent)
                Text("雀魂直算").font(.system(size:14,weight:.semibold))
                Text("human").font(.system(size:11,weight:.semibold,design:.rounded))
                    .padding(.vertical,2).padding(.horizontal,6)
                    .foregroundStyle(accent).background(accent.opacity(0.12),in:Capsule())
                Spacer(minLength:1)
                Text("\(table.count)/6 框").monospacedDigit().foregroundStyle(.secondary)
                    .help(table.active ? "手动只填新增，自动读取六区变化" : "空白略过，无牌填「无」")
                Button {table.details.toggle()} label:{
                    Image(systemName:table.details ? "chevron.up.circle.fill" : "slider.horizontal.3")
                }.buttonStyle(.plain).accessibilityLabel(table.details ? "收起局况" : "展开局况")
                    .accessibilityIdentifier("riichi.settings").help("场风、自风和本人副露")
            }.font(.system(size:12)).frame(height:20)
            HStack(spacing:6) {
                TileEntry(title:"本巡局面",prompt:table.active ? "刚摸到的牌 / 增量 JSON" : "手牌 或 13 张 + 摸牌",key:"position",value:$table.form.position)
                    .focused($focus)
                    .help(table.active ? "填新摸的一张，例如 7s。鸣牌后填完整暗手。" : "例如 12356m456p78s112z+7s。只填整手时不推断摸牌。⌘6 聚焦")
                TileEntry(title:table.active ? "本巡实切" : "本人牌河",prompt:table.active ? "实切" : "本人牌河",key:"discard",value:$table.form.discard)
                    .frame(minWidth:76,maxWidth:vertical ? 81 : 106)
            }
            if table.details {
                HStack(spacing:5) {
                    if !table.active {
                        wind("场风","wind",$table.form.wind)
                        wind("自风","seat",$table.form.seat)
                    }
                    TileEntry(title:"本人副露",prompt:table.active ? "新增副露，需附手牌" : "副露用 | 分组",key:"melds",value:$table.form.myMelds)
                }
            }
            HStack(spacing:6) {
                TileEntry(title:table.active ? "新增宝牌指示" : "宝牌指示",prompt:table.active ? "新指示" : "宝牌指示",key:"dora",value:$table.form.dora)
                TileEntry(title:"余牌",prompt:"余牌",key:"remaining",value:$table.form.remaining)
                    .frame(minWidth:46,maxWidth:vertical ? 55 : 72)
                Button {
                    table.calculate()
                } label: {
                    Text(table.busy ? "计算中…" : table.active ? "追加计算" : "本地计算").fontWeight(.semibold)
                        .frame(minWidth:vertical ? 64 : 84,minHeight:21)
                }
                .tint(Color(red:0.045,green:0.48,blue:0.41)).buttonStyle(.borderedProminent)
                .keyboardShortcut(.return,modifiers:.command)
                .accessibilityIdentifier("riichi.calculate").help("读入两页六框并计算  ⌘↩")
            }
        }
        .disabled(table.busy || table.confirming || table.dirty)
        .onReceive(NotificationCenter.default.publisher(for:.focusTurn)) {_ in focus=true}
    }

    private var advice:some View {
        VStack(alignment:.leading,spacing:6) {
            HStack(spacing:8) {
                if table.confirming {
                    Text("清空本局和六框？").foregroundStyle(.orange)
                    Spacer(minLength:0)
                    Button("取消"){table.confirming=false}
                    Button("确认结束"){table.finish()}.foregroundStyle(.orange)
                        .accessibilityIdentifier("riichi.confirmEnd")
                } else {
                    if !table.drawJSON.isEmpty && !table.changed {
                        AdviceLabel(title:"摸牌判断",payload:table.adviceCurrent ? table.drawJSON : "",
                                    warning:false,identifier:"riichi.draw",name:"摸牌建议").fixedSize()
                    } else {
                        Text(table.changed && !table.problem ? "上次建议" : table.reaction != nil ? "鸣牌判断" :
                             table.plan == nil ? "本巡建议" : "来牌预案").fontWeight(.medium)
                    }
                    if let rev=table.revision {
                        Text("版本 \(rev)").monospacedDigit().foregroundStyle(.secondary)
                            .accessibilityIdentifier("riichi.revision")
                    }
                    Spacer(minLength:0)
                    if let plan=table.plan,table.adviceCurrent {
                        Button("出牌全表"){table.showPlan.toggle()}
                            .foregroundStyle(accent).fontWeight(.semibold)
                            .accessibilityIdentifier("riichi.plan")
                            .popover(isPresented:$table.showPlan) {
                                TurnPlanView(plan:plan)
                            }
                    }
                    Button("核对"){table.inspect()}.foregroundStyle(accent)
                        .accessibilityIdentifier("riichi.check").help(table.riverCounts)
                    Button("结束本局"){table.confirming=true}
                        .accessibilityIdentifier("riichi.end").help("结束后清空当前手牌和六框")
                }
            }.font(.system(size:12)).buttonStyle(.borderless)
                .disabled(!table.active || table.busy || table.dirty).frame(height:20)
            let message=table.busy ? "正在本机计算…" : table.frameUnclear ? "画面变化，先核对是否仍可鸣牌。" :
                table.answer.isEmpty ? "填入本人手牌，自动带入两页已填内容。" : table.answer
            Text(message)
                .font(.system(size:table.answer.isEmpty ? 14 : 16,weight:.medium))
                .foregroundStyle(table.problem || table.frameUnclear ? Color.orange : table.answer.isEmpty ? Color.secondary :
                                    table.reaction?.confirmLabel != nil ? accent : Color.white)
                .lineLimit(3).minimumScaleFactor(0.77)
                .frame(maxWidth:.infinity,minHeight:vertical ? 34 : 41,alignment:.leading)
                .textSelection(.enabled).help(message)
                .accessibilityLabel(table.changed && !table.problem ? "上次建议" : "本巡建议").accessibilityValue(message)
                .accessibilityIdentifier("riichi.recommendation")
            Text(table.changed && !table.problem && !table.busy ? "局面有改动，待计算" : table.note.isEmpty ? "空框略过  ·  无牌填「无」  ·  ⌘↩ 计算" : table.note)
                .font(.system(size:11,weight:.medium).monospacedDigit())
                .foregroundStyle(table.changed && !table.problem ? Color.orange : accent)
                .lineLimit(1).minimumScaleFactor(0.8)
                .accessibilityIdentifier("riichi.model")
                .help(table.riverCounts)
        }
    }

    private var content:some View {
        let layout=vertical ? AnyLayout(VStackLayout(spacing:9)) : AnyLayout(HStackLayout(spacing:14))
        return VStack(spacing:7) {
            layout {
                entry.frame(maxWidth:.infinity)
                if vertical {Divider()} else {
                    Rectangle().fill(Color.white.opacity(0.12)).frame(width:1,height:88)
                }
                advice.frame(maxWidth:.infinity)
            }
            if table.active {
                Divider()
                if let event=table.reaction,!table.busy {
                    ReactionBar(table:table,event:event,vertical:vertical)
                }
                RiskBar(table:table)
                CurrentBoard(table:table,vertical:vertical)
            }
        }
    }

    var body:some View {
        Group {
            if vertical && table.active {
                ScrollView {content}.frame(height:354)
            } else {content}
        }
        .padding(.horizontal,12).padding(.vertical,10)
        .background(Color(red:0.082,green:0.157,blue:0.168),in:RoundedRectangle(cornerRadius:11))
        .overlay(RoundedRectangle(cornerRadius:11).stroke(accent.opacity(0.22)))
    }
}

struct TurnPlanView:View {
    let plan:TurnPlan
    private func section(_ title:String,_ icon:String,_ rows:[[String]],_ tint:Color)->some View {
        VStack(alignment:.leading,spacing:7) {
            Label(title,systemImage:icon).foregroundStyle(tint).font(.system(size:14,weight:.semibold))
            ForEach(rows.indices,id:\.self) { index in
                let row=rows[index]
                HStack(alignment:.firstTextBaseline,spacing:12) {
                    Text(row[0]).fixedSize(horizontal:false,vertical:true)
                    Spacer(minLength:2)
                    Text(row[1]).fontWeight(.medium)
                        .foregroundStyle(row[1]=="过" || row[1]=="摸切" ? Color.secondary : tint)
                        .fixedSize(horizontal:true,vertical:true)
                }
                .padding(.vertical,4).padding(.horizontal,8)
                .background(.primary.opacity(index.isMultiple(of:2) ? 0.055 : 0),in:RoundedRectangle(cornerRadius:5))
            }
        }
    }
    var body:some View {
        VStack(alignment:.leading,spacing:11) {
            HStack {
                Text("出牌全表").font(.headline)
                Spacer()
                Text("仅预览 · 版本 \(plan.revision)").foregroundStyle(.secondary)
            }
            Divider()
            ScrollView {
                VStack(alignment:.leading,spacing:9) {
                    if !plan.rinshan {
                        section("对手打出","person.2",plan.calls,.mint)
                        Text(plan.calls.isEmpty ? "三家出牌均过。" : "未列出的出牌家和牌均过。")
                            .font(.caption).foregroundStyle(.secondary)
                        Divider()
                    }
                    section(plan.rinshan ? "摸岭上牌" : "自己摸到","hand.draw",plan.draws,.orange)
                }.frame(maxWidth:.infinity,alignment:.leading)
            }
            Divider()
            Text("摸切指打刚摸的牌，手切指留下摸牌并打出指定手牌。含赤包括赤五。\n预案按当前可见牌试算。实际来牌后以本巡建议为准。")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
        }
        .font(.system(size:13)).padding(16).frame(width:450,height:490)
        .accessibilityIdentifier("riichi.planDetails")
    }
}

// Give Skydive a stable AppKit element independent of SwiftUI's grouping
// of text and controls. Its visible title stays short at either window size.
private struct AdviceLabel:NSViewRepresentable {
    let title:String
    let payload:String
    let warning:Bool
    var identifier="riichi.reaction"
    var name="鸣牌建议"

    final class Label:NSTextField {
        var payload=""
        override func accessibilityValue()->String? {payload}
    }
    func makeNSView(context:Context)->Label {
        let label=Label(labelWithString:title)
        label.font = .systemFont(ofSize:12,weight:.medium)
        label.lineBreakMode = .byTruncatingTail
        label.setContentCompressionResistancePriority(.defaultLow,for:.horizontal)
        label.setAccessibilityElement(true)
        label.setAccessibilityIdentifier(identifier)
        label.setAccessibilityLabel(name)
        return label
    }
    func updateNSView(_ label:Label,context:Context) {
        label.stringValue=title
        label.textColor=warning ? .systemOrange : .systemMint
        if label.payload != payload {
            label.payload=payload
            NSAccessibility.post(element:label,notification:.valueChanged)
        }
    }
}

private struct ReactionBar:View {
    @ObservedObject var table:LocalTable
    let event:Reaction
    let vertical:Bool
    var title:String {
        if table.sourceGone {return "弃牌已移走 · 核对后记入"}
        if table.frameUnclear {return "正在核对画面"}
        if event.action=="verify_source" {return "最后出牌家"}
        if event.action=="check_win_first" {return "和牌优先"}
        if event.action=="need_remaining_tiles" {return "待补余牌"}
        if event.action=="pass" {return event.source==nil ? "不杠" : "过"}
        return vertical ? "仅记账" : "鸣牌建议 · 实际操作后再记账"
    }
    var body:some View {
        HStack(spacing:7) {
            AdviceLabel(title:title,payload:table.canResolve && !table.sourceGone ? event.json : "",
                          warning:event.action=="check_win_first")
            Spacer(minLength:0)
            if let label=event.confirmLabel {
                Button("跳过"){table.resolve(event,record:false)}
                    .accessibilityIdentifier("riichi.dismissCall")
                    .help("收起建议，不改手牌和牌河，不操作游戏")
                Button(label){table.resolve(event,record:true)}
                    .buttonStyle(.borderedProminent).tint(Color(red:0.045,green:0.48,blue:0.41))
                    .accessibilityIdentifier("riichi.confirmCall")
                    .help("仅在游戏动作与建议一致时记录到本局。不会点击游戏。")
            } else if event.action=="verify_source" {
                ForEach(Seat.allCases,id:\.rawValue) { seat in
                    if event.sources.contains(seat.key) {
                        Button(seat.title){table.lastDiscard(seat.key,for:event)}
                            .accessibilityIdentifier("riichi.last."+seat.key)
                            .help("只试算这家刚打的最后一张")
                    }
                }
            } else if event.action=="need_remaining_tiles" {
                Text("只填余牌后点「追加计算」").foregroundStyle(.secondary)
            } else if event.action=="check_win_first" {
                Text("先核对游戏和牌按钮").foregroundStyle(.secondary)
            } else {
                Text("手牌和副露未变").foregroundStyle(.secondary)
            }
        }
        .disabled(!table.canResolve)
        .font(.system(size:12)).buttonStyle(.borderless).controlSize(.small)
        .padding(.horizontal,8).frame(minHeight:26)
        .background(Color.mint.opacity(0.07),in:RoundedRectangle(cornerRadius:6))
    }
}

extension Notification.Name {
    static let focusTurn=Notification.Name("local.threerivers.focusTurn")
}

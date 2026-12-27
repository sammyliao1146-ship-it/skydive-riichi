import SwiftUI

struct RecordingMode: View {
    @ObservedObject var table:LocalTable
    let vertical:Bool

    var body:some View {
        HStack(spacing:9) {
            Picker("记牌模式",selection:Binding(get:{table.automatic},set:table.switchMode)) {
                Text("手动").tag(false)
                Text("自动").tag(true)
            }
            .pickerStyle(.segmented).labelsHidden().frame(width:119)
            .disabled(table.busy || table.confirming || table.pendingManual || table.dirty)
            .accessibilityIdentifier("riichi.mode")
            let message=table.dirty ? "修正待保存 · 自动已暂停" :
                table.pendingManual ? "先提交或清空六框再切换" :
                table.active && table.mustDiscard && table.reaction==nil && !table.problem ?
                (vertical ? "先记本人实切，再等鸣牌" : "请先追加本人实切，等效 13 张时自动判断吃碰杠") :
                table.automatic ? table.liveStatus :
                table.active ? (vertical ? "六框只填新增" : "六框只填本巡新增，历史记录在下方修改") : "开局填写完整局面"
            Text(message)
                .font(.system(size:12,weight:.medium))
                .foregroundStyle(table.dirty || message.contains("核对") ? Color.orange :
                                 table.automatic ? Color.mint : Color.secondary)
                .lineLimit(vertical ? 2:1).help(message).accessibilityIdentifier("riichi.sync")
            Spacer(minLength:0)
            if table.active && !vertical {
                Text(table.riverCounts).font(.system(size:11).monospacedDigit()).foregroundStyle(.secondary)
                    .help("四家累计弃牌数，包含被鸣走的牌")
            }
        }.frame(minHeight:23)
    }
}

struct RiskBar:View {
    @ObservedObject var table:LocalTable
    var body:some View {
        let marked = !table.risky.isEmpty
        let color=marked ? Color.orange : Color.secondary
        HStack(spacing:6) {
            Image(systemName:marked ? "exclamationmark.triangle.fill" : "shield")
            Text("炮牌提示").fontWeight(.semibold)
            Text(table.dirty ? "保存修正后重算" : table.caution)
                .lineLimit(2).minimumScaleFactor(0.88).help(table.caution)
                .accessibilityIdentifier("riichi.caution")
            Spacer(minLength:0)
            Button("逐张查看"){table.showRisks=true}
                .disabled(table.dirty || table.risks.isEmpty)
                .buttonStyle(.borderless).accessibilityIdentifier("riichi.risks")
                .popover(isPresented:$table.showRisks) {
                    VStack(alignment:.leading,spacing:8) {
                        Text("放铳风险").font(.headline)
                        let targets=["left","opposite","right"].enumerated().compactMap {
                            table.threats.contains($0.element) ? BoardVision.labels[$0.offset] : nil
                        }
                        if !targets.isEmpty {Text("重点防守　"+targets.joined(separator:"、")).foregroundStyle(.orange)}
                        ForEach(table.risks.keys.sorted(),id:\.self) { tile in
                            HStack(spacing:10) {
                                Text(tile).monospaced().bold()
                                Text(table.risks[tile] ?? "")
                            }.foregroundStyle(table.risky.contains(tile) ? Color.orange : Color.primary)
                        }
                        Divider()
                        Text("根据公开牌估计。现物只对相应一家有效，筋和壁也可能放铳。")
                            .foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                    }.font(.system(size:12)).padding(14).frame(width:428)
                }
        }.font(.system(size:12)).foregroundStyle(color)
    }
}

struct CurrentBoard:View {
    @ObservedObject var table:LocalTable
    let vertical:Bool
    private let keys = ["me","left","opposite","right"]
    private let names = ["本人","上家","对家","下家"]
    private let colors:[Color]=[.white,.mint,.yellow,.orange]

    private func field(_ key:String,_ title:String,_ prompt:String) -> some View {
        let value=Binding(get:{table.current[key] ?? ""},set:{table.amend(key,$0)})
        return TextField(prompt,text:value)
            .textFieldStyle(.plain).font(.system(size:13,weight:.medium,design:.monospaced))
            .autocorrectionDisabled().padding(.horizontal,6).frame(height:23)
            .background(Color.black.opacity(0.22),in:RoundedRectangle(cornerRadius:5))
            .overlay(RoundedRectangle(cornerRadius:5).stroke(
                table.current[key] != table.saved[key] ? Color.orange:Color.white.opacity(0.11)))
            .accessibilityLabel("当前"+title).accessibilityIdentifier("riichi.current."+key)
            .help(title+"　"+(table.current[key] ?? "")+"　修改后点「保存修正」")
    }
    var body:some View {
        VStack(alignment:.leading,spacing:4) {
            HStack(spacing:8) {
                Text("当前局面").fontWeight(.semibold)
                if !vertical {
                    Text("牌河仅显示未被鸣走的牌").foregroundStyle(.secondary)
                }
                Spacer(minLength:0)
                Button("还原"){table.undoEdits()}.disabled(!table.dirty)
                    .accessibilityIdentifier("riichi.revert")
                Button("保存修正"){table.saveEdits()}.disabled(!table.dirty)
                    .accessibilityIdentifier("riichi.correct")
            }.buttonStyle(.borderless).frame(height:19)
            HStack(spacing:5) {
                Text("手牌").frame(width:28)
                field("hand","本人暗手","不含副露")
                Text("指示").foregroundStyle(.secondary)
                field("dora","宝牌指示","无").frame(width:vertical ? 48:105)
            }
            ForEach(0..<4,id:\.self) { i in
                let key=keys[i]
                HStack(spacing:5) {
                    Text(names[i]).foregroundStyle(colors[i]).frame(width:28)
                    field(key+".river",names[i]+"牌河","牌河")
                    field(key+".melds",names[i]+"副露","副露").frame(maxWidth:vertical ? 81:215)
                    Toggle("立直",isOn:Binding(get:{table.current[key+".ready"]=="1"},
                                             set:{table.amend(key+".ready",$0 ? "1":"0")}))
                        .toggleStyle(.checkbox).fixedSize().controlSize(.small)
                        .accessibilityLabel(names[i]+"立直")
                        .accessibilityIdentifier("riichi.current."+key+".ready")
                }
            }
        }.font(.system(size:12)).disabled(table.busy || table.confirming)
    }
}

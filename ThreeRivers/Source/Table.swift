import AppKit
import SwiftUI

typealias TableBoxes = [String:[String:String]]

// Accept the same short Chinese tile names in the board and hand fields.
// JSON stays machine-readable, and uncertain tiles still reach validation.
enum TileText {
    private static let map:[Character:String] = [
        "一":"1","二":"2","三":"3","四":"4","五":"5","六":"6","七":"7","八":"8","九":"9",
        "万":"m","萬":"m","筒":"p","饼":"p","餅":"p","条":"s","條":"s","索":"s",
        "东":"1z","東":"1z","南":"2z","西":"3z","北":"4z","白":"5z","发":"6z","發":"6z","中":"7z",
        "、":" ","，":" ",",":" ","｜":"|"
    ]
    static func codes(_ input:String) -> String {
        var text=input.trimmingCharacters(in:.whitespacesAndNewlines)
        for red in ["赤五","赤5","红五","红5","紅五","紅5"] {
            text=text.replacingOccurrences(of:red,with:"0")
        }
        return text.map{map[$0] ?? String($0)}.joined()
    }
}

struct TurnFields: Equatable {
    var position = ""
    var discard = ""
    var dora = ""
    var remaining = ""
    var myMelds = ""
    var seat = ""
    var wind = ""

    func request(active:Bool, boxes:TableBoxes) throws -> [String:Any] {
        let raw=position.trimmingCharacters(in:.whitespacesAndNewlines)
        var item=[String:Any]()
        if raw.hasPrefix("{") {
            item = try DirectLink.parse(raw)
        } else if !raw.isEmpty {
            let codes=TileText.codes(raw).replacingOccurrences(of:"＋",with:"+")
            let parts=codes.components(separatedBy:"+")
            if !active && parts.count==2 {
                item["hand"]=parts[0]
                item["draw"]=parts[1]
            } else {
                item[active && codes.filter(\.isNumber).count==1 ? "draw" : "hand"]=codes
            }
            if active && item["hand"] != nil {item["op"]="append"}
        }
        let op = item["op"] as? String ?? (active ? "append" : "start")
        if op=="end" {throw DirectLink.failure("请用「结束本局」确认清空牌局。")}
        func add(_ key:String, _ value:String, _ title:String) throws {
            let clean = value.trimmingCharacters(in:.whitespacesAndNewlines)
            guard !clean.isEmpty else {return}
            guard item[key]==nil else {throw DirectLink.failure(title+"重复填写，请保留一处。")}
            item[key] = clean
        }
        try add("my_river",TileText.codes(discard),"本人弃牌")
        try add("dora_indicators",TileText.codes(dora),"宝牌指示")
        if !remaining.trimmingCharacters(in:.whitespaces).isEmpty {
            guard item["remaining_tiles"]==nil,
                  let count=Int(remaining.trimmingCharacters(in:.whitespaces)), (0...70).contains(count)
                else {throw DirectLink.failure("余牌只填一次，范围为 0 到 70。")}
            item["remaining_tiles"]=count
        }
        if op=="start" || op=="append" {
            if !active {
                guard item["hand"] != nil else {throw DirectLink.failure("请填本人暗手，已摸牌时包含刚摸的一张。")}
                try add("seat",seat,"自风")
                try add("round_wind",wind,"场风")
            }
            let melds=TileText.codes(myMelds)
            if !melds.isEmpty && melds != "无" {
                guard item["my_melds"]==nil else {throw DirectLink.failure("本人副露重复填写。")}
                item["my_melds"]=melds.components(separatedBy:"|").map{$0.filter{!$0.isWhitespace}}
            }
            // A structured update with source indices is self-contained. Never
            // mix that event with the six snapshots and count a discard twice.
            if item["opponents"]==nil && item["boxes"]==nil && !boxes.isEmpty {
                item["boxes"]=boxes
            }
            if active && item.isEmpty {return ["op":"get"]}
        }
        return item
    }
}

struct TurnPlan {
    let revision:Int
    let calls:[[String]]
    let draws:[[String]]
    let rinshan:Bool
    init?(_ value:Any?,revision:Int?) {
        guard let fields=value as? [String:Any],fields["hypothetical"] as? Bool==true,
              let rev=fields["revision"] as? Int,rev==revision,
              let calls=fields["call_rows"] as? [[String]],
              let draws=fields["draw_rows"] as? [[String]],!draws.isEmpty,
              (calls+draws).allSatisfy({$0.count==2}) else {return nil}
        self.calls=calls
        self.draws=draws
        self.revision=rev
        rinshan=fields["rinshan"] as? Bool==true
    }
}

struct Reaction {
    let id:String
    let action:String
    let revision:Int
    let source:String?
    let tile:String?
    let sources:[String]
    let confirmLabel:String?
    let json:String

    init?(_ value:Any?) {
        guard let item=value as? [String:Any],let id=item["id"] as? String,
              let kind=item["action"] as? String, let rev=item["revision"] as? Int,
              let payload=try? JSONSerialization.data(withJSONObject:item,options:.sortedKeys) else {return nil}
        self.id=id; action=kind; revision=rev
        source=item["from_seat"] as? String
        tile=item["tile"] as? String
        sources=item["sources"] as? [String] ?? []
        json=String(decoding:payload,as:UTF8.self)
        if item["pending"] as? Bool == true {
            let verb=["chi":"吃","pon":"碰","daiminkan":"大明杠","ankan":"暗杠","kakan":"加杠"][kind] ?? "鸣牌"
            confirmLabel="已"+verb+((item["discard"] as? String).map{"并切"+$0} ?? "")
        } else {confirmLabel=nil}
    }
}

@MainActor final class LocalTable:ObservableObject {
    @Published var form = TurnFields()
    @Published private(set) var boxes=TableBoxes()
    @Published private(set) var revision:Int?
    @Published private(set) var busy=false
    @Published private(set) var problem=false
    @Published private(set) var answer=""
    @Published private(set) var note=""
    @Published private(set) var riverCounts=""
    @Published var confirming=false
    @Published var details=false
    @Published var showRisks=false
    @Published var showPlan=false
    @Published private(set) var plan:TurnPlan?
    @Published private(set) var drawJSON=""
    @Published private(set) var accepted=TableBoxes()
    @Published private(set) var automatic=false
    @Published private(set) var liveStatus="等待框选六区"
    @Published private(set) var current=[String:String]()
    @Published private(set) var saved=[String:String]()
    @Published private(set) var caution=""
    @Published private(set) var risks=[String:String]()
    @Published private(set) var risky=[String]()
    @Published private(set) var threats=[String]()
    @Published private(set) var reaction:Reaction?
    @Published private(set) var sourceGone=false
    @Published private(set) var frameUnclear=false
    private(set) var generation=UUID()
    private var sight:BoardSight?
    private var attempted:BoardSight?
    private var attemptedRevision:Int?
    // A stable OCR error can survive many frames. Honor the user's correction
    // for that exact prefix and only append genuinely new positions after it.
    private var lastSynced:BoardSight?
    private var correctedRivers=[String:(before:String,after:String)]()
    private var clearedRiichi=Set<String>()
    var showNotes:((TableBoxes)->Void)?
    var resetNotes:(()->Void)?
    private let worker=DispatchQueue(label:"local.threerivers.human",qos:.userInitiated)
    private var link:DirectLink?
    private var closed=false
    var active:Bool {revision != nil}
    var count:Int {boxes.values.reduce(0) {$0+$1.count}}
    var dirty:Bool {current != saved}
    var changed:Bool {active && (dirty || (!automatic && !boxes.isEmpty) || form != TurnFields())}
    var canWatch:Bool {automatic && !closed && !busy && !confirming && !dirty}
    var pendingManual:Bool {!automatic && !boxes.isEmpty}
    var canResolve:Bool {
        active && reaction?.revision==revision && !busy && !dirty && !confirming &&
        !pendingManual && form==TurnFields() && !frameUnclear && !problem
    }
    var adviceCurrent:Bool {
        active && !busy && !changed && !problem && !confirming && !frameUnclear && !sourceGone
    }
    var mustDiscard:Bool {
        guard let hand=current["hand"],let melds=current["me.melds"] else {return false}
        return hand.count/2+3*melds.split(separator:"|").count==14
    }

    func resolve(_ decision:Reaction, record:Bool) {
        guard canResolve, reaction?.id==decision.id, !record || decision.confirmLabel != nil else {return}
        submit(["op":record ? "confirm":"dismiss","revision":decision.revision,
                "decision_id":decision.id],consume:false)
    }
    func lastDiscard(_ seat:String,for decision:Reaction) {
        guard canResolve, reaction?.id==decision.id,decision.sources.contains(seat) else {return}
        submit(["op":"call","from_seat":seat,"revision":decision.revision],consume:false)
    }
    func unverifiedFrame() {
        if automatic && reaction != nil && !frameUnclear {frameUnclear=true}
    }
    private func clearReaction() {
        if reaction != nil {answer="鸣牌提示已结束，请核对当前局面。"}
        reaction=nil; sourceGone=false; frameUnclear=false
    }

    private func display(_ values:TableBoxes) {
        showNotes?(values)
        boxes=values
    }
    func invalidate(_ status:String) {
        generation=UUID()
        clearReaction()
        sight=nil;attempted=nil;attemptedRevision=nil
        liveStatus=status
        if automatic && !active {display([:])}
    }
    func switchMode(_ auto:Bool) {
        guard auto != automatic,!busy,!confirming,!closed else {return}
        if auto && (dirty || pendingManual) {return}
        automatic=auto
        if !auto && active {display([:])}
        invalidate("等待六区稳定画面")
    }
    func watching(_ message:String) {
        if automatic && liveStatus != message {liveStatus=message}
    }
    private func rememberChanges(_ board:[String:String]) {
        guard let lastSynced else {return}
        for name in BoardVision.names {
            let key=name+".river"
            if let old=saved[key], let new=board[key], old != new {
                let prefix=correctedRivers[name]?.before ?? old
                if !prefix.isEmpty, new.count<=prefix.count,
                    lastSynced.boxes[name]?["river"]==old {
                    correctedRivers[name]=(prefix,new)
                } else {correctedRivers[name]=nil}
            }
            let flag=name+".ready"
            if saved[flag]=="1" && board[flag]=="0" && lastSynced.ready.contains(name) {
                clearedRiichi.insert(name)
            }
        }
    }
    func observe(_ raw:BoardSight) {
        guard canWatch else {return}
        var next=raw
        if !active {
            if next != sight {display(next.boxes)}
            sight=next
            watching("六区已识别，填手牌后开局")
            return
        }
        guard let rev=revision else {return}
        for (name,change) in correctedRivers {
            if let actual=raw.boxes[name]?["river"],actual.hasPrefix(change.before) {
                let corrected=change.after+String(actual.dropFirst(change.before.count))
                next.boxes[name]?["river"]=corrected.isEmpty ? "无":corrected
            } else if raw.boxes[name]?["river"]==saved[name+".river"] ||
                        (raw.boxes[name]?["river"]=="无" && saved[name+".river"]=="") {
                correctedRivers[name]=nil
            }
        }
        clearedRiichi.formIntersection(raw.ready)
        next.ready.removeAll{clearedRiichi.contains($0)}
        if frameUnclear {frameUnclear=false}
        // The source tile leaves the visible river when I call. Its disappearance
        // alone is not proof that I called, nor a reason to erase history.
        if let reaction,reaction.confirmLabel != nil,let src=reaction.source,let tile=reaction.tile,
           var after=sight,let river=after.boxes[src]?["river"],river.hasSuffix(tile) {
            let rest=String(river.dropLast(tile.count))
            after.boxes[src]?["river"]=rest.isEmpty ? "无":rest
            if !next.ready.contains(src) {after.ready.removeAll{$0==src}}
            if next==after {
                if !sourceGone {sourceGone=true}
                watching("弃牌已移走，请核对实际鸣牌")
                return
            }
        }
        if sourceGone {sourceGone=false}
        if attempted==next && attemptedRevision==rev {
            watching(sight==next ? "已同步 · 等待变化" : "未追加，请核对或改用手动")
            return
        }
        attempted=next;attemptedRevision=rev
        watching("已识别变化，正在核对")
        submit(["op":"append","revision":rev,"watch":next.watch,"boxes":next.boxes],
               consume:false,automaticSight:next)
    }
    func amend(_ key:String,_ value:String) {
        guard !busy,!confirming,active,current[key] != nil,current[key] != value else {return}
        if automatic {switchMode(false)}
        if reaction != nil {clearReaction()}
        showPlan=false
        current[key]=value
    }
    func undoEdits() {
        current=saved
        if problem {inspect()}
    }
    func saveEdits() {
        guard dirty,let revision,!busy,!confirming else {return}
        submit(["op":"correct","revision":revision,"current":current.mapValues(TileText.codes)],consume:false)
    }

    func edit(_ seat:Seat,_ group:PanelGroup,_ value:String) {
        let name=seat.key
        let key=group == .rivers ? "river" : "melds"
        let text=TileText.codes(value)
        var row=boxes[name] ?? [:]
        row[key]=text.isEmpty ? nil : text
        boxes[name]=row.isEmpty ? nil : row
    }

    func prepare() throws -> DirectLink {
        if let link {return link}
        let next=DirectLink()
        try next.start()
        link=next
        return next
    }

    func close() {
        closed=true
        generation=UUID()
        link?.close()
    }

    func calculate() {
        guard !busy && !closed && !confirming && !dirty else {return}
        do {
            let input=automatic && active ? [:] : boxes
            var request=try form.request(active:active,boxes:input)
            var recognized:BoardSight?
            if let revision, request["revision"]==nil {
                request["revision"]=revision
            }
            let fromPanel=request["boxes"] != nil && !form.position.contains("\"boxes\"")
            if fromPanel && !automatic && active {request["increment"]=true}
            if fromPanel && automatic && !active,let sight {
                request["watch"]=sight.watch
                recognized=sight
            }
            submit(request,consume:true,automaticSight:recognized)
        } catch {
            problem=true
            answer=error.localizedDescription
            note="请核对输入，当前版本未变"
        }
    }
    func inspect(){submit(["op":"get"],consume:false)}
    func finish(){confirming=false; submit(["op":"end"],consume:false)}

    private func previewAfterPass(_ event:Reaction,using channel:DirectLink) {
        // Real observations have already been presented. A read-only preview
        // may finish later but must never replace the current recommendation.
        worker.async { [weak self] in
            guard let reply=try? channel.send(["op":"plan","revision":event.revision]),
                  let plan=TurnPlan(reply["plan"],revision:event.revision) else {return}
            DispatchQueue.main.async { [weak self] in
                guard let self,!self.closed,!self.busy,self.revision==event.revision,
                      self.reaction?.id==event.id else {return}
                self.plan=plan
            }
        }
    }

    private func submit(_ request:[String:Any], consume:Bool, automaticSight:BoardSight?=nil) {
        guard !busy && !closed else {return}
        let channel:DirectLink
        do {channel=try prepare()} catch {
            problem=true
            answer=error.localizedDescription
            note="仅本机计算，未转发"
            return
        }
        let fields=form, captured=boxes
        let epoch=generation
        showPlan=false;plan=nil;drawJSON=""
        busy=true
        problem=false
        answer=""
        note=""
        worker.async { [weak self] in
            let reply:[String:Any]
            do {reply=try channel.send(request)}
            catch {reply=["ok":false,"summary":error.localizedDescription]}
            DispatchQueue.main.async { [weak self] in
                guard let self, !self.closed else {return}
                self.busy=false
                self.problem=(reply["ok"] as? Bool) != true
                if let rev=reply["revision"] as? Int {self.revision=rev}
                self.reaction=nil;self.sourceGone=false;self.frameUnclear=false
                self.answer=reply["summary"] as? String ?? "未获得本机结果。"
                if self.generation==epoch,let event=Reaction(reply["reaction"]),event.revision==self.revision {
                    self.reaction=event
                } else if self.generation != epoch && reply["reaction"] != nil {
                    self.answer="画面已切换，请核对当前版。"
                }
                if self.problem {
                    self.note="核对输入后再算，勿重复提交"
                    if automaticSight != nil {self.watching("未追加，请核对或改用手动")}
                    return
                }
                let tool=reply["tool"] as? String ?? ""
                self.plan=TurnPlan(reply["plan"],revision:self.revision)
                if let rev=self.revision,var draw=reply["draw_advice"] as? [String:Any] {
                    draw["revision"]=rev
                    if let json=try? JSONSerialization.data(withJSONObject:draw,options:.sortedKeys) {
                        self.drawJSON=String(decoding:json,as:UTF8.self)
                    }
                }
                if let event=self.reaction,event.action=="pass",event.source != nil {
                    self.previewAfterPass(event,using:channel)
                }
                if tool=="end_round" {
                    self.revision=nil
                    self.showRisks=false
                    self.riverCounts=""
                    self.accepted=[:]
                    self.current=[:]; self.saved=[:]
                    self.lastSynced=nil; self.correctedRivers=[:]; self.clearedRiichi=[]
                    self.caution=""; self.risks=[:]; self.risky=[]; self.threats=[]
                    self.automatic=false
                    self.invalidate("本局已结束")
                    if self.form==fields {self.form=TurnFields()}
                    if self.boxes==captured {self.resetNotes?()}
                    else {self.answer="本局已结束，保留了计算期间编辑的牌框。"}
                    self.note=""
                    return
                }
                if consume && self.form==fields {self.form=TurnFields()}
                if let board=reply["current"] as? [String:String] {
                    if tool=="correct_round" {self.rememberChanges(board)}
                    self.current=board;self.saved=board
                    self.caution=reply["caution"] as? String ?? ""
                    self.risks=reply["risk_rows"] as? [String:String] ?? [:]
                    self.risky=reply["risky"] as? [String] ?? []
                    self.threats=reply["threats"] as? [String] ?? []
                    if let next=automaticSight,epoch==self.generation && self.automatic {
                        self.sight=next
                        self.lastSynced=next
                        self.attempted=next;self.attemptedRevision=self.revision
                        self.display(next.boxes)
                        self.watching(tool=="append_round" ? "已追加并重算" : "已同步 · 等待变化")
                    } else if self.automatic && self.sight==self.attempted &&
                                request["opponents"]==nil && request["boxes"]==nil {
                        // A user confirmation or wall-count update must not
                        // re-add a just-claimed tile from the preceding frame.
                        self.attemptedRevision=self.revision
                    } else if !self.automatic && consume && self.boxes==captured &&
                                request["boxes"] as? TableBoxes == captured {
                        self.accepted=captured
                        self.display([:])
                    }
                }
                if let lengths=reply["river_lengths"] as? [String:Int] {
                    let counts = ["me","left","opposite","right"].map{ String(lengths[$0] ?? 0) }
                    self.riverCounts="我 / 上 / 对 / 下  " + counts.joined(separator:" · ")
                }
                let source=(reply["hand_status"] as? String) ?? (reply["model"] as? String) ?? tool
                let ms=(reply["ms"] as? NSNumber)?.doubleValue ?? 0
                self.note=source+String(format:"   ·   %.1f ms",ms)
                if request["opponents"] != nil {self.note+="   ·   JSON 增量"}
            }
        }
    }
}

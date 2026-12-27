"""Local-only four-player stdio MCP client for Skydive. No chat or network adapter."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
import tempfile
import time
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HOME = Path.home()/".local/share/skydive-riichi"
if not Path(__file__).with_name("river_delta.py").is_file():
    sys.path.insert(0,str(Path(__file__).resolve().parent/"ThreeRivers/skydive-play-riichi/scripts"))
METHODS = {"start":"start_round", "append":"append_round", "get":"get_round",
           "correct":"correct_round",
           "end":"end_round", "call":"consider_call", "kan":"consider_kan", "score":"score_hand"}
NAMES = dict(zip("123456789","一二三四五六七八九"))
NAMES["0"] = "赤五"
WINDS = dict(zip("1234567","东南西北白发中"))
SEAT_NAMES = {"left":"上家","opposite":"对家","right":"下家"}
VERBS = dict(chi="吃",pon="碰",ankan="暗杠",kakan="加杠",daiminkan="大明杠")
ROUTES = dict(tanyao="断幺九",yakuhai="役牌",toitoi="对对和",honitsu="混一色",
              chinitsu="清一色",chanta="混全带幺九",junchan="纯全带幺九",ittsu="一气通贯",
              sanshoku_doujun="三色同顺",sanshoku_doukou="三色同刻",honroutou="混老头",sankantsu="三杠子")


def tile(t):
    return WINDS[t[0]] if t[1]=="z" else NAMES[t[0]]+dict(m="万",p="筒",s="索")[t[1]]


def faces(tiles):
    """Use full names for short sets and grouped suits for long lists."""
    if len(tiles)<=4:
        return "、".join(map(tile,tiles))
    parts=[]
    for suit,label in zip("mps","万筒索"):
        ranks=sorted(int(t[0]) for t in tiles if t[1]==suit and t[0]!="0")
        aka="0"+suit in tiles
        if ranks:
            runs=[]
            for rank in ranks:
                if not runs or rank!=runs[-1][-1]+1:
                    runs.append([])
                runs[-1].append(rank)
            body="、".join(f"{seq[0]}–{seq[-1]}" if len(seq)>2 else "、".join(map(str,seq)) for seq in runs)
            parts.append(body+label+("含赤" if aka and 5 in ranks else ""))
        if aka and 5 not in ranks:
            parts.append("赤五"+label)
    honors="".join(tile(t) for t in tiles if t[1]=="z")
    if honors:
        parts.append(honors)
    return "  ".join(parts)


def describe_plan(plan):
    # Combine seats only when the move, consumed tiles and cut agree.
    groups={}
    for e in plan["calls"]:
        key=(e["tile"],e["action"],tuple(e.get("consume",[])),e.get("discard"))
        groups.setdefault(key,[]).append(e["from_seat"])
    lines,summary,declined=[],{},{}
    for (face,action,take,cut),seats in groups.items():
        who="任一家" if len(seats)==3 else "、".join(SEAT_NAMES[k] for k in seats)
        if action=="pass":
            declined.setdefault(who,[]).append(face)
            continue
        move={"check_win_first":"核对荣和","need_remaining_tiles":"补余牌再判杠"}.get(action,VERBS.get(action))
        detail="用"+"、".join(map(tile,take)) if take and cut else ""
        if cut:
            detail+="，切"+tile(cut)
        lines.append([who+"打"+tile(face),move+(" · "+detail if detail else "")])
        summary.setdefault((who,move,cut),[]).append(face)
    for who,items in declined.items():
        lines.append([who+"打"+faces(items),"过"])
    highlights=[who+"打"+faces(items)+" → "+move+("，切"+tile(cut) if cut else "")
                for (who,move,cut),items in summary.items()]
    if not plan["draws"]:
        calls="牌山已空，先核对最后的和牌机会。"
    elif plan["rinshan"]:
        calls="杠已成立，先确认岭上牌。"
    elif not highlights:
        calls="三家出牌均过，当前不建议吃碰杠。"
    else:
        calls="  ".join(highlights)
        if len(calls)>28 and len(highlights)>1:
            calls=highlights[0]+"，其他见全表"

    by_action={}
    for draw,option in plan["draws"].items():
        kind=option["action"]
        if kind=="tedashi":
            label="手切"+tile(option["discard"])
        elif kind in ("ankan","kakan"):
            label=VERBS[kind]+tile(option["tile"])
        else:
            label={"check_win_first":"核对自摸","need_remaining_tiles":"补余牌再判杠",
                   "tsumogiri":"摸切"}[kind]
        by_action.setdefault(label,[]).append(draw)
    ordered=sorted(by_action.items(),key=lambda item:(
        item[0]=="摸切",item[0].startswith("手切"),-len(item[1])))
    draws=[["摸"+faces(items),label] for label,items in ordered]
    draw_summary=""
    if draws:
        first,label=draws[0]
        if label=="摸切":
            draw_summary="摸到任何未见牌都摸切。"
        elif len(draws)==2 and draws[1][1]=="摸切" and label.startswith("手切") and len(first)>len(draws[1][0]):
            draw_summary=draws[1][0]+" → 摸切，其余"+label
        else:
            draw_summary=first+" → "+label
            if len(draws)==2 and draws[1][1]=="摸切":
                draw_summary+="，其余摸切"
            elif len(draws)>1:
                draw_summary+="，其他见全表"
    return dict(plan,call_rows=lines,draw_rows=draws,call_summary=calls,draw_summary=draw_summary)


def choice(data):
    """Return the guarded action. Never substitute the model's raw first choice."""
    if data.get("ended"):
        return "本局已结束。可以输入下一局手牌。"
    if "action" in data:
        return reaction_text(data)
    if "analysis" not in data:
        if data.get("status")=="scored":
            return f'{data["han"]} 番 {data["fu"]} 符，合计 {data["points"]["total"]} 点。'
        return "计分结果 "+str(data.get("status","请核对和牌条件"))
    a = data["analysis"]
    status = a["status"]
    advice=data.get("draw_advice",{})
    drawn=advice.get("drawn_tile")
    prefix="摸到"+tile(drawn)+"，" if drawn else ""
    if advice.get("action") in ("ankan","kakan"):
        return prefix+VERBS[advice["action"]]+tile(advice["tile"])+"。先确认游戏选项。"
    if advice.get("action")=="need_remaining_tiles":
        return prefix+"补本巡余牌后再判断杠牌。"
    if status == "complete_shape":
        return prefix+"牌形已完成。先核对"+("自摸和役。" if drawn else "和牌权、役和振听。")
    if status == "riichi_locked":
        if drawn:
            return prefix+"已立直，摸切"+tile(drawn)+"。先核对和牌及合法暗杠。"
        return "已立直。先看和牌或可否暗杠，其余按规则摸切。"
    if status == "await_draw":
        dist = a["shanten"]
        waits = a.get("yaku_paths",{}).get("waits",a.get("improving",{}))
        if dist==0:
            return "听牌。"+("等"+"、".join(map(tile,waits))+"。" if waits else "核对有役等待。")
        return f'{dist} 向听，{a["ukeire"]} 张进张未见。'
    cut = a["recommended_discard"]
    c = next(x for x in a["candidates"] if x["discard"]==cut)
    reason = a.get("decision",{}).get("reason")
    detail = ""
    if reason == "fold":
        safe = [dict(left="上家",opposite="对家",right="下家")[s] for s in a.get("genbutsu_for",[])]
        detail = "优先防守。" if not safe else "优先防守，对"+"、".join(safe)+"是现物。"
    elif c["shanten"]==0:
        path = a.get("yaku_paths",{})
        waits = path.get("waits",c["improving"])
        n = path.get("route_ukeire",c["ukeire"])
        detail = ("听"+"、".join(map(tile,waits))+f"，{n} 张未见。") if waits else "先核对有役等待。"
        if a.get("own_discard_waits") or path.get("own_discard_wait"):
            detail += "注意自弃振听。"
    else:
        detail = f'{c["shanten"]} 向听，{c["ukeire"]} 张进张未见。'
    method={"tedashi":"手切","tsumogiri":"摸切"}.get(advice.get("action"),"切")
    return prefix+f"{method}{tile(cut)}（{cut}）。"+detail


def reaction_text(data):
    action = data["action"]
    who = SEAT_NAMES.get(data.get("from_seat"))
    prefix = f'{who}打{tile(data["tile"])}，' if who else (
        "摸到"+tile(data["drawn_tile"])+"，" if data.get("drawn_tile") else "")
    if action == "verify_source":
        found="、".join(SEAT_NAMES[s]+"打"+tile(t) for s,t in data.get("tiles",{}).items())
        return (found or "本次有多张新弃牌")+"。请选择最后出牌家。"
    if action == "check_win_first":
        return prefix+("先核对荣和、役和振听。" if who else "牌形已完成，先核对能否自摸和牌。")
    if data.get("reason") == "need_remaining_tiles":
        return prefix+"请填本巡余牌数并追加，再判断"+("大明杠。" if who else "暗杠或加杠。")
    if action == "pass":
        detail = {"riichi_locked":"已经立直", "last_tile":"已到最后一张",
                  "need_confirmed_draw":"请补刚摸的牌，再判断是否杠",
                  "opponent_riichi":"对手已立直", "open_pressure":"对手副露压力较大",
                  "protect_last_lead":"末局优先保住领先", "preserve_shape":"保留当前牌形",
                  "kan_limit_or_abort":"注意四杠限制", "riichi_wait_or_partition_change":"立直后牌形或等待会改变",
                  "dead_wait":"等待牌已见尽", "no_open_yaku_route":"缺少做役路线",
                  "keep_closed":"保留门清"}.get(data.get("reason"))
        if not detail:
            detail = "当前策略建议保留牌形" if data.get("options") else "没有可用的鸣牌组合"
        if who and data.get("options"):
            return prefix+"过，不建议"+"或".join(VERBS[k] for k in data["options"])+"。"+detail+"。"
        return prefix+("过，" if who else "不杠，")+detail+"。"
    verb = VERBS[action]
    if action in ("chi","pon"):
        use = "、".join(map(tile,data["consume"]))
        waits = "、".join(map(tile,data.get("yaku_waits",{})))
        route = ROUTES.get(data.get("yaku_route"),"")
        progress = "听"+waits if waits else f'{data["shanten"]} 向听'
        warn = "，注意振听" if data.get("own_discard_wait") else ""
        return f'{prefix}{verb}，用{use}，切{tile(data["discard"])}。{route}{progress}{warn}。'
    return prefix+verb+tile(data["tile"])+"。杠成立后再报实际岭上牌。"


def caution(analysis, seats, reaction=None):
    """Show relative risk for each actual tile, never estimated deal-in odds."""
    names = {"left":"上家", "opposite":"对家", "right":"下家"}
    labels = dict(genbutsu="现物", visible_honor="字牌已见三张以上", suji="筋",
                  wall="壁", partial_wall="部分壁", partial_suji="部分筋",
                  early_outside="早巡外侧", unknown="无安全依据")
    threats = analysis.get("threats",[])
    cut = analysis.get("recommended_discard")
    if reaction and reaction["action"] in VERBS:
        cut = reaction.get("discard")
    dangers = analysis.get("risk_by_tile",{})
    rows = {}
    risky = []
    for t, marks in dangers.items():
        signals = []
        for who, name in names.items():
            signal = marks[who]
            label = "＋".join(labels.get(k,k) for k in signal.split("+"))
            if who in threats and signal=="unknown":
                label = "高风险"
                if t not in risky:
                    risky.append(t)
            signals.append(name+" "+label)
        rows[t] = " · ".join(signals)
    main = (tile(cut)+"  "+rows[cut]) if cut in rows else ""
    if threats:
        focus = "、".join(names[k]+("立直" if seats[k]["riichi"] else "副露") for k in threats)
        main = focus + ("　" + main if main else "")
    if risky:
        main += ("　" if main else "") + "警戒 "+" ".join(risky)
    return dict(caution=main or "暂无明显威胁，请按各家牌河核对", risk_rows=rows,
                risky=risky, threats=threats)


@asynccontextmanager
async def connect(folder):
    python = HOME/"venv/bin/python"
    server = HOME/"server.py"
    if not python.is_file() or not server.is_file() or not (HOME/"human_discard.json").is_file():
        raise RuntimeError("本机 skydive-riichi 或 human 模型未安装")
    params = StdioServerParameters(command=str(python),args=["-B",str(server)],
                                    env={"RIICHI_STATE_DIR":str(folder),"RIICHI_CLIENT_SNAPSHOT":"1"})
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        async with asyncio.timeout(8):
            await client.initialize()
            schema = {t.name:t.inputSchema for t in (await client.list_tools()).tools}
        for name in ("start_round","append_round"):
            field = schema.get(name,{}).get("properties",{}).get("strategy",{})
            if '"human"' not in json.dumps(field):
                raise RuntimeError("本机服务未提供 human，已停止")
        yield Local(client)


class Local:
    def __init__(self, client):
        self.client = client
        self.key = None
        self.rev = None
        self.pending = None
        self.previous = None
        self.snapshot = None
        self.reaction = None
        self.plan = None

    async def preview(self):
        if self.plan is None:
            result=await self.call("get_round",dict(round_id=self.key,preview=True))
            plan=result.get("plan",{})
            if not plan.get("hypothetical") or plan.get("revision")!=self.rev:
                raise ValueError("没有当前版本的预案，请核对本机服务")
            self.plan=describe_plan(plan)
        return self.plan

    async def call(self, method, args):
        async with asyncio.timeout(5):
            result = await self.client.call_tool(method,args)
        if result.isError or not result.structuredContent:
            message = getattr(result.content[0],"text","") if result.content else ""
            raise ValueError(message.split("Error executing tool")[-1].strip()[:250] or "本地计算失败")
        return result.structuredContent

    async def handle(self, request):
        if not isinstance(request,dict):
            raise ValueError("需要一个局面 JSON 对象")
        args = request.copy()
        op = args.pop("op", "append" if self.key else "start")
        if args.pop("strategy","human") != "human":
            raise ValueError("此入口固定为四麻 human，不切换其他策略")
        if args.get("players",4) != 4 or "round_id" in args:
            raise ValueError("仅支持当前四麻牌局，无需输入 round_id")
        if "?" in json.dumps(args,ensure_ascii=False) or "？" in json.dumps(args,ensure_ascii=False):
            raise ValueError("有未确认的牌，请核对后再计算")
        revision = args.pop("revision",None)
        if revision is not None and revision != self.rev:
            raise ValueError("版本不同，先核对当前牌局")
        if op=="start" and self.key:
            raise ValueError("已有牌局，请先结束本局")
        if op not in ("start","score") and not self.key:
            raise ValueError("请先用 hand 输入本人手牌开局")
        if op=="plan":
            if args or revision is None:
                raise ValueError("只读预案需要当前版本，不追加任何牌")
            plan=await self.preview()
            return dict(ok=True,tool="get_round",revision=self.rev,plan=plan,
                        summary=(plan["call_summary"]+"\n"+plan["draw_summary"]).strip())
        confirmed = None
        if op in ("confirm","dismiss"):
            decision_id = args.pop("decision_id",None)
            if not self.reaction or (decision_id is not None and decision_id!=self.reaction["id"]):
                raise ValueError("鸣牌建议已失效，请核对最新局面")
            if self.reaction["automatic"] and (decision_id is None or revision is None):
                raise ValueError("自动建议需按当前版本和建议编号确认")
        if op=="dismiss":
            if args:
                raise ValueError("跳过时不用附带其他牌")
            self.pending = self.reaction = None
            op = "get"
        if op=="confirm":
            if not self.pending or set(args)-{"dora_indicators","remaining_tiles","scores"}:
                raise ValueError("无有效待确认动作或参数冲突，请核对实际操作")
            confirmed = self.reaction["action"]
            args = {**self.pending,**args}
            op = "append"
        if op not in METHODS:
            raise ValueError("仅支持 start、append、correct、get、plan、call、kan、confirm、dismiss、score、end")
        if op=="append" and "hand" in args and "op" not in request:
            raise ValueError("已有本局。更新完整手牌请明确指定 op 为 append")
        if op in ("get","end") and args:
            raise ValueError("核对和结束无需附带其他字段")
        saved = None
        if op=="correct":
            from river_delta import correction
            if revision is None or set(args)!={"current"}:
                raise ValueError("请用当前版本修正完整可见局面")
            args = {"board":correction(args["current"])}
        watch = args.pop("watch", None)
        increment = args.pop("increment",False)
        if (watch is not None or increment) and ("boxes" not in args or
                (increment and (watch is not None or op!="append" or revision is None))):
            raise ValueError("请分开提交自动快照和手动新增")
        if "boxes" in args:
            if op not in ("start","append") or "opponents" in args:
                raise ValueError("boxes 快照和 opponents 增量只选一种")
            from river_delta import convert, convert_live, manual_delta
            boxes = dict(mode=op,boxes=args.pop("boxes"))
            if op=="append":
                # The app owns this private session. Reuse the last acknowledged
                # snapshot; append_round still checks its revision transactionally.
                saved = self.snapshot or await self.call("get_round",dict(round_id=self.key))
                if saved["revision"]!=self.rev:
                    raise ValueError("版本变化，请先核对")
                boxes["seats"] = saved["state"]["seats"]
            if increment:
                fresh = manual_delta(boxes["boxes"],boxes["seats"])
            elif watch is not None:
                fresh = convert_live(boxes,watch)["opponents"]
            else:
                fresh = convert(boxes)["opponents"]
            if fresh:
                args["opponents"]=fresh
            if op=="append" and not args:
                op="get"
        if op=="append" and request==self.previous and revision is None:
            raise ValueError(f"相同更新已记录。若确为下一巡，请同时指定 revision 为 {self.rev}")
        if op in ("append","start"):
            args["strategy"]="human"
        if op not in ("start","score"):
            args["round_id"]=self.key
            if op!="get":
                args["revision"]=self.rev
        if op in ("call","kan"):
            self.pending = self.reaction = None
        if op=="call" and "river_index" not in args:
            current = await self.call("get_round",dict(round_id=self.key))
            src=args.get("from_seat")
            if src not in ("left","opposite","right") or not current["river_lengths"][src]:
                raise ValueError("请核对刚出牌的座位和牌河")
            args["river_index"]=current["river_lengths"][src]-1
        prior = self.reaction
        data = saved if op=="get" and saved else await self.call(METHODS[op],args)
        decision = None
        if op in ("start","append","get","correct"):
            if op!="get" or self.rev!=data["revision"]:
                self.pending = self.reaction = self.plan = None
            self.key, self.rev = data["round_id"],data["revision"]
            self.snapshot = data if "state" in data else None
            if op!="get":
                self.previous = request if op=="append" else None
            if op in ("start","append") and not data.get("replayed"):
                decision = data.get("reaction")
                # A user-selected seat after a multi-discard update is known
                # only to this client. Re-evaluate that exact index once.
                if (not decision and prior and not prior["automatic"] and prior.get("from_seat")
                        and prior.get("reason")=="need_remaining_tiles"
                        and set(args)=={"round_id","revision","strategy","remaining_tiles"}
                        and args["remaining_tiles"] is not None):
                    try:
                        decision = await self.call("consider_call",dict(round_id=self.key,revision=self.rev,
                            from_seat=prior["from_seat"],river_index=prior["river_index"]))
                    except ValueError:
                        # The wall update has succeeded. Do not replay it.
                        decision = dict(action="verify_source",revision=self.rev,sources=[prior["from_seat"]])
        elif op in ("call","kan"):
            decision = data
        elif op=="end":
            self.key = self.rev = self.pending = self.previous = self.snapshot = None
            self.reaction = self.plan = None
        if decision:
            self.pending = decision.get("append_on_confirmation")
            self.reaction = {k:v for k,v in decision.items() if k not in ("round_id","append_on_confirmation")}
            self.reaction.update(id=uuid4().hex,automatic=op in ("start","append"),
                                 message=reaction_text(decision),pending=bool(self.pending))
        a = data.get("analysis",{})
        model = a.get("human_model",{})
        if a.get("status")=="compare_discards" and not model:
            raise ValueError("本手未使用 human，请核对是否刚吃碰待切或服务版本不符")
        reply = dict(ok=True,tool=METHODS[op],revision=self.rev,model=model.get("id"),
                     summary=choice(data),river_lengths=data.get("river_lengths"))
        if "state" in data:
            from river_delta import current_board
            reply["current"]=current_board(data["state"])
            reply.update(caution(a,data["state"]["seats"],self.reaction))
            reply["claimed"]=a.get("claimed_discards",0)
        if model:
            reply.update(discard=a["recommended_discard"],baseline=model["baseline"],reason=model["reason"])
        if advice:=data.get("draw_advice"):
            reply["draw_advice"]=advice
            if "discard" in advice:
                reply["discard"]=advice["discard"]
            else:
                reply.pop("discard",None)
        # First return a real opponent event. The window can request a new
        # read-only table after displaying the pass, without delaying a call.
        if a.get("status")=="await_draw" and not decision:
            try:
                reply["plan"]=await self.preview()
                reply["hand_status"]=reply["summary"]
                reply["summary"]=(self.plan["call_summary"]+"\n"+self.plan["draw_summary"]).strip()
            except (ValueError,TimeoutError) as exc:
                # The primary change is already committed. Never report a failed
                # append or ask for a second copy of the same tiles.
                reply["summary"]+=" 预案暂不可用，已保留本局。"
                reply["plan_error"]=str(exc)
        if confirmed in ("daiminkan","ankan","kakan"):
            reply["summary"]=VERBS[confirmed]+"已记入。请追加实际岭上牌和新增指示牌。"
        if decision:
            reply.update(action=decision["action"],pending=bool(self.pending),reaction=self.reaction)
            reply["summary"]=self.reaction["message"]
            if "discard" in decision:
                reply["discard"]=decision["discard"]
            elif decision["action"] in VERBS or decision["action"]=="need_remaining_tiles":
                reply.pop("discard",None)
            elif decision["action"]=="pass" and "analysis" in data and "from_seat" not in decision:
                reply["summary"]="不杠。"+choice(data)
        if op=="get":
            me=data["state"]["seats"]["me"]
            reply["hand"]="".join(me["hand"])
            if "plan" not in reply:
                reply["summary"]+=" 当前暗手 "+reply["hand"]
        return reply


async def main():
    # The lifetime of one process is one private set of local rounds.
    with tempfile.TemporaryDirectory(prefix="riichi-direct-") as folder:
        async with connect(folder) as local:
            while line := await asyncio.to_thread(sys.stdin.buffer.readline):
                start=time.perf_counter()
                try:
                    if len(line)>65536:
                        raise ValueError("单次输入过长")
                    result=await local.handle(json.loads(line))
                except (ValueError,TypeError,KeyError,IndexError,AttributeError) as e:
                    result=dict(ok=False,revision=local.rev,summary=str(e)[:260])
                result["ms"]=round(1000*(time.perf_counter()-start),3)
                print(json.dumps(result,ensure_ascii=False,separators=(",",":")),flush=True)


if __name__=="__main__":
    try:
        asyncio.run(main())
    except Exception:
        print(json.dumps(dict(ok=False,summary="本地 MCP 连接异常，已停止。请重新核对局面。"),
                         ensure_ascii=False),flush=True)
        raise SystemExit(1)

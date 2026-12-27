"""Short-lived, versioned round snapshots shared by the user's local stdio clients."""

import json
import os
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from calculator import FACES, INDEX, counts, groups, parse, validate
from mahjong.shanten import Shanten
from kan_policy import kan_options
from meld_advice import offers
from yaku_paths import choose_call, context, describe_routes
from round_strategy import evaluate

Seat = Literal["me", "left", "opposite", "right"]
Mode = Literal["auto", "human", "human_rl", "efficiency", "defense"]
HUMAN_MODES = ("human", "human_rl")
Tiles = Annotated[StrictStr, Field(max_length=256)]
Remaining = Annotated[StrictInt, Field(ge=0, le=70)]
Scores = Annotated[list[StrictInt], Field(min_length=3, max_length=4)]
Revision = Annotated[StrictInt, Field(ge=0)]
RoundId = Annotated[StrictStr, Field(pattern="^[a-f0-9]{32}$")]
TTL = 6 * 3600
POLICY = "focus"


class Call(BaseModel):
    """A claimed discard stays in the source river history but is counted only once."""
    model_config = ConfigDict(extra="forbid")
    tiles: Tiles
    from_seat: Seat
    river_index: Annotated[StrictInt, Field(ge=0, le=135)]


Melds = Annotated[list[Tiles | Call], Field(max_length=4)]


class SeatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    river: Tiles = Field(default="", description="按时间顺序。更新时只传新增弃牌。")
    melds: Melds = Field(default_factory=list, description="新增面子，可关联被鸣走的弃牌。")
    hand: Tiles | None = Field(default=None, description="仅限已公开的手牌快照，未知不填。")
    riichi: StrictBool | None = None
    kakan: Tiles | None = Field(default=None, description="加杠的第四张牌。")
    nuki: Tiles = Field(default="", description="三麻新增拔北。")


class Opponents(BaseModel):
    model_config = ConfigDict(extra="forbid")
    left: SeatInput | None = None
    opposite: SeatInput | None = None
    right: SeatInput | None = None


class VisibleSeat(BaseModel):
    """The complete visible row. A called tile appears only in its meld."""
    model_config = ConfigDict(extra="forbid")
    river: Tiles
    melds: Annotated[list[Tiles], Field(max_length=4)]
    riichi: StrictBool


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hand: Tiles
    dora_indicators: Tiles
    me: VisibleSeat
    left: VisibleSeat
    opposite: VisibleSeat
    right: VisibleSeat


def seats(players):
    return ["me", "left", "opposite", "right"] if players == 4 else ["me", "left", "right"]


def single(raw):
    tiles = parse(raw)
    if len(tiles) != 1:
        raise ValueError("摸牌或加杠只输入一张")
    return tiles[0]


def apply_seat(seat, delta, draw, initial):
    discards = parse(delta.river)
    if seat["riichi"] and delta.riichi is False:
        raise ValueError("本局不能撤销立直")
    if delta.riichi is not None:
        seat["riichi"] = delta.riichi
    if delta.hand is not None:
        if draw is not None:
            raise ValueError("hand 已是操作后的完整手牌，请勿同时输入 draw")
        seat["hand"] = parse(delta.hand)
    elif seat["name"] == "me":
        if delta.melds or delta.kakan:
            raise ValueError("自己鸣牌时请同时传操作后的剩余手牌 hand")
        # 14 tiles: discard then draw. 13 tiles: draw then discard.
        hand = seat["hand"]
        before = len(hand) + 3 * len(seat["melds"])
        drawn = single(draw) if draw is not None else None
        if len(discards) > 1 or (before == 14 and drawn and not discards):
            raise ValueError("跨多个本人动作请直接传最终手牌 hand 和新增 my_river")
        if drawn and before == 13:
            hand.append(drawn)
        for tile in discards:
            if tile not in hand:
                raise ValueError("本人弃牌不在手牌中，检查 draw 或传最终手牌 hand")
            hand.remove(tile)
        if drawn and before == 14:
            hand.append(drawn)
    elif discards or delta.melds or delta.kakan or delta.nuki:
        # Previously revealed tiles may have moved. Never assume an unseen draw.
        seat["hand"] = []
    seat["river"].extend(discards)
    seat["nuki"].extend(parse(delta.nuki))
    for item in delta.melds:
        seat["melds"].append({"tiles": item} if isinstance(item, str) else item.model_dump())
    if delta.kakan is not None:
        if initial:
            raise ValueError("开局快照直接输入完整杠")
        tile = single(delta.kakan)
        for meld in seat["melds"]:
            faces = parse(meld["tiles"].removeprefix("ankan:"))
            if len(faces) == 3 and all(INDEX[t] == INDEX[tile] for t in faces):
                meld["tiles"] += tile
                break
        else:
            raise ValueError("加杠须已有同牌的碰")


def inspect(state):
    """Return actual known copies, omitting only discards linked to declared melds."""
    board, players = state["seats"], state["players"]
    order = seats(players)
    used = set()
    public = list(state["dora_indicators"])
    if len(public) > 5:
        raise ValueError("宝牌指示牌最多五张")
    if state["scores"] is not None and len(state["scores"]) != players:
        raise ValueError("scores 按自己、上家、对家、下家顺序输入，三麻去掉对家")
    if players == 3 and state["seat"] == "4z":
        raise ValueError("三麻自风不能为北")
    if state["remaining_tiles"] is not None and state["remaining_tiles"] > (55 if players == 3 else 70):
        raise ValueError("剩余牌数超过本模式牌山上限")
    kan_count = 0
    for who, seat in board.items():
        if len(seat["river"]) > 136:
            raise ValueError("牌河过长，请确认未重复发送历史")
        if seat["nuki"] and (players != 3 or set(seat["nuki"]) != {"4z"}):
            raise ValueError("拔北只适用于三麻北风")
        public.extend(seat["nuki"])
        fixed = groups([m["tiles"] for m in seat["melds"]], players)
        if len(seat["hand"]) + 3 * len(fixed) > 14:
            raise ValueError(f"{who} 的手牌与面子过多")
        for meld, (kind, tiles, opened) in zip(seat["melds"], fixed):
            if kind == "kan":
                kan_count += 1
                if kan_count>4:
                    raise ValueError("一局最多四杠")
            if opened and seat["riichi"]:
                raise ValueError("有明副露不能立直")
            public.extend(tiles)
            if "from_seat" not in meld:
                continue
            source, idx = meld["from_seat"], meld["river_index"]
            if not opened or source == who or source not in board:
                raise ValueError("鸣牌来源无效")
            if kind == "chi" and source != order[(order.index(who) + 1) % players]:
                raise ValueError("只能吃上家的弃牌")
            river = board[source]["river"]
            if idx >= len(river) or river[idx] not in tiles or (source, idx) in used:
                raise ValueError("鸣牌引用的弃牌不存在、不匹配或已经被鸣走")
            used.add((source, idx))
    for who, seat in board.items():
        public.extend(t for i, t in enumerate(seat["river"]) if (who, i) not in used)
    known = public + [t for seat in board.values() for t in seat["hand"]]
    counts = validate(known, players)
    return counts, used


def change(state, me, opponents=None, draw=None, dora_indicators="", remaining_tiles=None,
           scores=None, strategy=None, initial=False):
    board = state["seats"]
    patches = {"me": me}
    if opponents:
        patches.update({k: v for k, v in opponents if v is not None})
    if not patches.keys() <= board.keys():
        raise ValueError("三麻只有 left 和 right 两家对手")
    # The order of actions across seats in one patch is unknown. Only use declarations
    # established in an earlier snapshot. These labels never add to the visible count.
    ready = [k for k,s in board.items() if k != "me" and s["riichi"]]
    lengths = {k:len(s["river"]) for k,s in board.items()}
    for who, patch in patches.items():
        apply_seat(board[who], patch, draw if who == "me" else None, initial)
    new = {k:s["river"][lengths[k]:] for k,s in board.items() if len(s["river"])>lengths[k]}
    for k in ready:
        passed = {t for source,tiles in new.items() if source != k for t in tiles}
        if passed:
            board[k]["passed"] = sorted(set(board[k].get("passed", [])) | passed)
    if new or draw or me.hand is not None or me.melds or me.kakan:
        state["call_sources"] = [k for k in new if k != "me"]
    if draw or me.hand is not None or me.river or me.melds or me.kakan:
        holding = board["me"]
        size = len(holding["hand"]) + 3*len(holding["melds"])
        state["last_draw"] = single(draw) if draw and size==14 else None
        state["await_rinshan"] = bool(not initial and not draw and size==13 and
            (me.kakan or (me.melds and len(parse(holding["melds"][-1]["tiles"].removeprefix("ankan:")))==4)))
        state["just_called"] = bool(not initial and me.melds and not me.river and size==14 and
                                    len(parse(holding["melds"][-1]["tiles"].removeprefix("ankan:")))==3)
    state["dora_indicators"].extend(parse(dora_indicators))
    if scores is not None:
        state["scores"] = scores
    if strategy:
        state["strategy"] = strategy
    # Do not invent the number of intervening draws, calls, or replacement draws.
    if remaining_tiles is not None or draw or any(
            p.river or p.melds or p.kakan or p.nuki or p.hand is not None for p in patches.values()):
        state["remaining_tiles"] = remaining_tiles
    return state


def response(key, revision, state, snapshot=False):
    counts, claimed = inspect(state)
    if state["strategy"] in HUMAN_MODES and state["players"] != 4:
        raise ValueError("真人牌谱模型只支持四麻")
    policy = POLICY if state["players"]==4 and state["strategy"] in ("auto", *HUMAN_MODES) else None
    analysis = evaluate(state, counts, claimed, policy=policy)
    if policy:
        describe_routes(state,counts,analysis)
    result = dict(round_id=key, revision=revision, analysis=analysis,
                  river_lengths={k: len(v["river"]) for k, v in state["seats"].items()})
    if snapshot or os.getenv("RIICHI_CLIENT_SNAPSHOT") == "1":
        result["state"] = state
    return result


@contextmanager
def database():
    folder = Path(os.getenv("RIICHI_STATE_DIR", Path.home() / ".local/share/skydive-riichi/rounds"))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "rounds-v1.sqlite3", timeout=0.5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS rounds (id TEXT PRIMARY KEY, rev INTEGER, "
                   "updated REAL, snapshot TEXT, last_delta TEXT)")
        yield db


def start(hand, players, seat, round_wind, last=False, draw=None, **args):
    state = dict(players=players, seat=seat, round_wind=round_wind, last=last, dora_indicators=[],
                 scores=None, strategy="auto", remaining_tiles=None,
                 seats={s: dict(name=s, river=[], hand=[], melds=[], riichi=False, nuki=[])
                        for s in seats(players)})
    if draw is not None:
        if len(parse(hand))+3*len(args["me"].melds)!=13:
            raise ValueError("开局单列摸牌时，手牌请填摸前的等效 13 张")
        draw=single(draw)
        hand="".join(parse(hand))+draw
    args["me"].hand = hand
    change(state, initial=True, **args)
    state["last_draw"]=draw
    key = uuid.uuid4().hex
    result = response(key, 0, state)
    if draw and players==4 and state["strategy"] in HUMAN_MODES:
        lengths=result["river_lengths"]
        event=turn_reaction(key,0,state,lengths,dict(draw=draw,me=args["me"]))
        if event:
            result["reaction"]=event
        result["draw_advice"]=draw_advice(draw,result["analysis"],event)
    with database() as db:
        db.execute("DELETE FROM rounds WHERE updated < ?", (time.time() - TTL,))
        db.execute("INSERT INTO rounds VALUES (?,0,?,?,NULL)", (key, time.time(), json.dumps(state)))
    return result


def load(db, key):
    row = db.execute("SELECT rev,snapshot,last_delta FROM rounds WHERE id=? AND updated>=?",
                     (key, time.time() - TTL)).fetchone()
    if not row:
        raise ValueError("牌局不存在、已结束或超过六小时未更新，请 start_round")
    return row[0], json.loads(row[1]), row[2]


def read(key, preview=False):
    with database() as db:
        revision, state, _ = load(db, key)
    result = response(key, revision, state, snapshot=True)
    add_current_draw(state,result)
    if preview:
        result["plan"] = turn_plan(state, revision)
    return result


def consider(key, revision, from_seat, river_index):
    with database() as db:
        current, state, _ = load(db, key)
    if revision != current:
        raise ValueError(f"版本冲突，当前 revision={current}，请 get_round 核实")
    return call_decision(key, current, state, from_seat, river_index)


def call_decision(key, current, state, from_seat, river_index):
    """Evaluate against this exact revision, without adding the discard again."""
    known, used = inspect(state)
    if state["players"] != 4:
        raise ValueError("吃碰建议仅支持四麻")
    board = state["seats"]
    me = board["me"]
    if from_seat not in state.get("call_sources", []) or river_index < 0 or (
        river_index != len(board[from_seat]["river"])-1 or (from_seat,river_index) in used
    ):
        raise ValueError("请指定最近一批中该家最后一张尚未被鸣走的弃牌")
    if len(me["hand"]) + 3*len(me["melds"]) != 13:
        raise ValueError("判断吃碰时应为等待摸牌的 13 张状态")
    if state.get("await_rinshan"):
        raise ValueError("杠后请先确认岭上牌")
    tile = board[from_seat]["river"][river_index]
    base = dict(round_id=key, revision=current, tile=tile, from_seat=from_seat,
                river_index=river_index, action="pass")
    if Shanten.calculate_shanten(counts(me["hand"]+[tile])) == -1:
        return dict(base, action="check_win_first", reason="verify_yaku_and_furiten")
    if me["riichi"] or state["remaining_tiles"] == 0:
        return dict(base, reason="riichi_locked" if me["riichi"] else "last_tile")
    _, fixed, values = context(state)
    base["options"] = sorted({kind for kind,*_ in offers(
        me["hand"],fixed,tile,from_seat=="left",values,extended=True)})
    if sum(INDEX[t]==INDEX[tile] for t in me["hand"])==3:
        base["options"].append("daiminkan")
        kan = kan_options(state,known,discard=tile)
        if kan["action"]=="daiminkan":
            return kan_reply(base,me,kan)
        if kan.get("reason")=="need_remaining_tiles":
            return dict(base,action="need_remaining_tiles",reason="need_remaining_tiles")
    choice = choose_call(state, known, from_seat, tile, POLICY)
    if choice is None:
        return dict(base, reason="no_preferred_call")
    after = me["hand"].copy()
    for t in choice["consume"] + [choice["discard"]]:
        after.remove(t)
    link = dict(tiles="".join(choice["consume"]+[tile]), from_seat=from_seat,
                river_index=river_index)
    update = dict(round_id=key, revision=current, my_melds=[link], my_river=choice["discard"],
                  hand="".join(after))
    return dict(base, **choice, append_on_confirmation=update)


def kan_reply(base, me, choice):
    after = me["hand"].copy()
    for t in choice["consume"]:
        after.remove(t)
    update = dict(round_id=base["round_id"], revision=base["revision"], hand="".join(after))
    if choice["action"]=="ankan":
        update["my_melds"] = ["ankan:"+"".join(choice["consume"])]
    elif choice["action"]=="kakan":
        update["my_kakan"] = choice["tile"]
    else:
        update["my_melds"] = [dict(tiles="".join(choice["consume"])+base["tile"],
                                    from_seat=base["from_seat"],river_index=base["river_index"])]
    return dict(base, **choice, append_on_confirmation=update)


def consider_kan(key, revision, drawn_tile=None):
    with database() as db:
        current, state, _ = load(db,key)
    if current!=revision:
        raise ValueError(f"版本冲突，当前 revision={current}，请 get_round 核实")
    return draw_decision(key, current, state, drawn_tile)


def draw_decision(key, current, state, drawn_tile):
    if state["players"]!=4:
        raise ValueError("杠牌建议仅支持四麻")
    known,_ = inspect(state)
    drawn = single(drawn_tile) if drawn_tile is not None else state.get("last_draw")
    if state.get("last_draw") and drawn != state["last_draw"]:
        raise ValueError("摸牌与最近一次追加不符")
    if state.get("just_called"):
        raise ValueError("吃碰后应先弃牌，不能直接杠")
    choice = kan_options(state,known,drawn=drawn)
    base = dict(round_id=key,revision=current,drawn_tile=drawn)
    if choice["action"] in ("ankan","kakan"):
        return kan_reply(base,state["seats"]["me"],choice)
    return dict(base,**choice)


def turn_reaction(key, revision, state, lengths, args):
    """Use only a fresh public discard or a confirmed draw. Never infer turn
    order from a snapshot or apply an unconfirmed meld to the player's hand."""
    waiting = state.pop("reaction_wait", None)
    if state["players"] != 4 or state["strategy"] not in HUMAN_MODES:
        return None
    board = state["seats"]
    me = board["me"]
    size = len(me["hand"]) + 3*len(me["melds"])
    new = [(who, i) for who,row in board.items() if who!="me"
           for i in range(lengths[who],len(row["river"]))]
    patch = args["me"]
    if args.get("draw") and size == 14 and state.get("last_draw"):
        event = {"drawn_tile":state["last_draw"]}
    elif new and size == 13 and not (patch.melds or patch.kakan or args.get("draw") or state.get("await_rinshan")):
        _, claimed = inspect(state)
        remaining = [(who,i) for who,i in new if (who,i) not in claimed]
        if not remaining:
            return None
        if len(new)!=1:
            sources = [who for who,i in remaining if i==len(board[who]["river"])-1]
            return dict(action="verify_source",sources=sources,revision=revision,
                        tiles={who:board[who]["river"][-1] for who in sources}) if sources else None
        who, i = remaining[0]
        event = {"from_seat":who,"river_index":i}
    elif (waiting and args.get("remaining_tiles") is not None and not args.get("draw")
          and not args.get("opponents") and not patch.model_dump(exclude_defaults=True)):
        event = waiting
    else:
        return None

    if "from_seat" in event:
        decision = call_decision(key,revision,state,**event)
    else:
        shape = counts(me["hand"])
        pons = [g for _,g,_ in groups([m["tiles"] for m in me["melds"]],4)
                if len(g)==3 and len({INDEX[t] for t in g})==1]
        if 4 not in shape and not any(shape[INDEX[g[0]]] for g in pons):
            return None
        decision = draw_decision(key,revision,state,**event)
    if decision.get("reason")=="need_remaining_tiles":
        state["reaction_wait"] = event
        decision["action"]="need_remaining_tiles"
    return decision


def draw_advice(drawn, analysis, decision=None):
    """Classify a known draw by exact identity. Never infer the draw from the order of a hand."""
    if analysis["status"]=="complete_shape" or (decision and decision["action"]=="check_win_first"):
        return dict(action="check_win_first",drawn_tile=drawn)
    if decision and decision["action"] in ("ankan","kakan","need_remaining_tiles"):
        return dict(action=decision["action"],drawn_tile=drawn,tile=decision.get("tile"))
    cut=drawn if analysis["status"]=="riichi_locked" else analysis["recommended_discard"]
    return dict(action="tsumogiri" if cut==drawn else "tedashi",drawn_tile=drawn,discard=cut)


def add_current_draw(state, result):
    """Refresh a known draw on a read or context change without issuing a new action token."""
    if state.get("last_draw") and state["players"]==4 and state["strategy"] in HUMAN_MODES:
        event=turn_reaction(result["round_id"],result["revision"],deepcopy(state),result["river_lengths"],
                            dict(draw=state["last_draw"],me=SeatInput()))
        result["draw_advice"]=draw_advice(state["last_draw"],result["analysis"],event)


def possible_tiles(state):
    """Unseen identities for four-player play with one red five in each suit."""
    known,_=inspect(state)
    seen=set(state["dora_indicators"])
    for row in state["seats"].values():
        seen.update(row["hand"])
        seen.update(row["river"])
        for meld in row["melds"]:
            seen.update(parse(meld["tiles"].removeprefix("ankan:")))
    for i,face in enumerate(FACES):
        if known[i]>=4:
            continue
        if i<27 and face[0]=="5":
            aka="0"+face[1]
            if aka not in seen:
                yield aka
                if known[i]==3:
                    continue
        yield face


def turn_plan(state, revision):
    """Read-only branches. No writes, action tokens or self-confirming moves."""
    me=state["seats"]["me"]
    if (state["players"]!=4 or state["strategy"] not in HUMAN_MODES or
            len(me["hand"])+3*len(me["melds"])!=13):
        raise ValueError("预案仅用于四麻 human 或 human_rl 的等效 13 张局面")
    wall=state["remaining_tiles"]
    rinshan=state.get("await_rinshan",False)
    result=dict(revision=revision,hypothetical=True,rinshan=rinshan,calls=[],draws={})
    if wall==0 and not rinshan:
        return result
    lengths={k:len(v["river"]) for k,v in state["seats"].items()}
    # These estimates hold the public board fixed. Actual observations always
    # go through append and a new computation, including the actual wall count.
    for face in possible_tiles(state):
        if not rinshan:
            for source in ("left","opposite","right"):
                trial=deepcopy(state)
                change(trial,SeatInput(),opponents=Opponents(**{source:{"river":face}}),
                       remaining_tiles=wall)
                event=call_decision("",revision,trial,source,lengths[source])
                if event["action"]!="pass" or event.get("options"):
                    result["calls"].append({k:event[k] for k in
                        ("action","tile","from_seat","consume","discard","options","reason") if k in event})
        trial=deepcopy(state)
        args=dict(me=SeatInput(),draw=face,remaining_tiles=None if wall is None else max(0,wall-1))
        change(trial,**args)
        counts34,claimed=inspect(trial)
        analysis=evaluate(trial,counts34,claimed,policy=POLICY)
        event=turn_reaction("",revision,trial,lengths,args)
        result["draws"][face]=draw_advice(face,analysis,event)
    return result


def append(key, revision, **args):
    delta = json.dumps(args, sort_keys=True, default=lambda m: m.model_dump(exclude_none=True))
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current, state, previous = load(db, key)
        if revision == current - 1 and delta == previous:
            return dict(response(key, current, state), replayed=True)
        if revision != current:
            raise ValueError(f"版本冲突，当前 revision={current}，请 get_round 核实")
        before = json.dumps(state)
        lengths = {name:len(row["river"]) for name,row in state["seats"].items()}
        change(state, **args)
        if json.dumps(state) == before:
            raise ValueError("没有新增信息，请用 get_round 查询")
        result = response(key, current + 1, state)
        reaction = turn_reaction(key, current+1, state, lengths, args)
        if reaction:
            result["reaction"] = reaction
        if state.get("last_draw") and state["strategy"] in HUMAN_MODES and (args.get("draw") or reaction):
            result["draw_advice"] = draw_advice(state["last_draw"],result["analysis"],reaction)
        elif not args.get("opponents"):
            add_current_draw(state,result)
        db.execute("UPDATE rounds SET rev=?,updated=?,snapshot=?,last_delta=? WHERE id=?",
                   (current + 1, time.time(), json.dumps(state), delta, key))
        return dict(result, replayed=False)


def correct(key, revision, board):
    """Edit in place, keeping the source and history of every retained call."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current, state, _ = load(db, key)
        if revision != current or state["players"] != 4:
            raise ValueError("请核对当前四麻局面和版本")
        before = json.dumps(state)
        old = state["seats"]
        links = []
        replacements = {}
        # Match by physical group, including red fives and concealed status.
        def signature(raw):
            return raw.startswith("ankan:"), sorted(parse(raw.removeprefix("ankan:")))
        for who, row in old.items():
            target = getattr(board, who)
            previous = row["melds"].copy()
            retained = []
            for raw in target.melds:
                match = next((m for m in previous if signature(m["tiles"]) == signature(raw)), None)
                if match is None:
                    retained.append(dict(tiles=raw))
                    continue
                previous.remove(match)
                retained.append(match)
                if "from_seat" in match:
                    src, idx = match["from_seat"], match["river_index"]
                    links.append((src, idx, old[src]["river"][idx], match))
            replacements[who] = dict(river=parse(target.river), melds=retained, riichi=target.riichi)
        # The inputs are projected rivers. Put the hidden discards back into
        # their histories and reindex after edits or removal of a claimed group.
        for src, idx, tile, meld in sorted(links, key=lambda x: x[:2]):
            river = replacements[src]["river"]
            meld["river_index"] = min(idx, len(river))
            river.insert(meld["river_index"], tile)
        for who, row in old.items():
            if who != "me" and (row["river"] != replacements[who]["river"] or
                                row["melds"] != replacements[who]["melds"]):
                row["hand"] = []
            row.update(replacements[who])
        old["me"]["hand"] = parse(board.hand)
        state["dora_indicators"] = parse(board.dora_indicators)
        if json.dumps(state) == before:
            return response(key, current, state, snapshot=True)
        # A historical edit invalidates timing-dependent safety and call labels.
        for row in old.values():
            row.pop("passed", None)
        state.update(call_sources=[], last_draw=None, just_called=False, await_rinshan=False)
        state.pop("reaction_wait", None)
        result = response(key, current + 1, state, snapshot=True)
        db.execute("UPDATE rounds SET rev=?,updated=?,snapshot=?,last_delta=NULL WHERE id=?",
                   (current + 1, time.time(), json.dumps(state), key))
        return result


def end(key, revision):
    with database() as db:
        deleted = db.execute("DELETE FROM rounds WHERE id=? AND rev=?", (key, revision))
        if not deleted.rowcount:
            raise ValueError("牌局不存在或版本冲突，请核对 round_id 和 revision")
    return dict(round_id=key, ended=True)

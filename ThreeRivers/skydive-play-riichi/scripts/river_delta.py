"""Read normalized, confirmed four-player boxes on stdin. No capture or MCP writes."""
import json
import re
import sys
from collections import Counter

SEATS = ("me", "left", "opposite", "right")
TOKEN = re.compile(r"([0-9]+)([mps])|([1-7]+)(z)")


def tiles(text):
    if not isinstance(text, str) or not text.strip() or "?" in text:
        raise ValueError("空框、未知牌或非文本，先核对原图")
    if text.strip() == "无":
        return []
    result = []
    for word in text.split():
        pos = 0
        while pos < len(word):
            m = TOKEN.match(word, pos)
            if m is None:
                raise ValueError("请逐张核对牌码")
            result.extend(n + (m[2] or m[4]) for n in (m[1] or m[3]))
            pos = m.end()
    if any(n > 4 for n in Counter(map(face, result)).values()) or any(
            result.count("0"+s)>1 for s in "mps"):
        raise ValueError("单框内同种牌超过四枚或赤五重复")
    return result


def face(tile):
    return tile.replace("0", "5")


def group(text):
    hidden = text.strip().startswith("ankan:")
    raw = text.strip()[6:] if hidden else text
    hand = tuple(sorted(tiles(raw)))
    faces = [face(t) for t in hand]
    if len(hand) == 4 and len(set(faces)) == 1:
        return hidden, hand
    if not hidden and len(hand) == 3:
        ranks = sorted(int(t[0]) for t in faces)
        if len(set(faces)) == 1 or (len({t[1] for t in faces}) == 1 and faces[0][1] != "z"
                                    and ranks == list(range(ranks[0], ranks[0]+3))):
            return hidden, hand
    raise ValueError("副露必须按组录入，暗杠标明 ankan:")


def changes(old, new):
    before = Counter(group(m["tiles"]) for m in old)
    after = Counter(group(m) for m in new)
    missing = list((before-after).elements())
    added = list((after-before).elements())
    delta = {}
    for hidden, hand in added:
        if hidden:
            delta.setdefault("melds", []).append("ankan:"+"".join(t[0] for t in hand)+hand[0][1])
            continue
        if len(hand) == 4 and "kakan" not in delta:
            matches = [g for g in missing if not g[0] and len(g[1]) == 3
                       and not (Counter(g[1])-Counter(hand))]
            if len(matches) == 1:
                old_group = matches[0]
                missing.remove(old_group)
                delta["kakan"] = next((Counter(hand)-Counter(old_group[1])).elements())
                continue
        raise ValueError("发现新的明副露，先核实来源弃牌与历史下标")
    if missing:
        raise ValueError("旧副露消失或改变，核对是否换局、看漏或加杠")
    return delta


def project(seats):
    called = set()
    for name in SEATS:
        river, melds = seats[name]["river"], seats[name]["melds"]
        if not isinstance(river,list) or any(tiles(t) != [t] for t in river):
            raise ValueError("旧牌河必须来自 get_round 的逐张数组")
        if not isinstance(melds,list) or len(melds)>4:
            raise ValueError("旧副露必须来自 get_round 的面子数组")
        for m in melds:
            group(m["tiles"])
            if "from_seat" in m:
                src, idx = m["from_seat"], m["river_index"]
                if (src not in SEATS or src == name or type(idx) is not int or idx < 0
                        or (src,idx) in called or seats[src]["river"][idx] not in group(m["tiles"])[1]):
                    raise ValueError("已有鸣牌引用异常，先用 get_round 核对")
                called.add((src,idx))
    return {name:[t for i,t in enumerate(seats[name]["river"]) if (name,i) not in called]
            for name in SEATS}


def convert(data):
    start = data.get("mode") == "start"
    if not start and data.get("mode") != "append":
        raise ValueError("指定 start 或 append")
    if start and "seats" in data:
        raise ValueError("已有记录时请核对是否确实换局")
    visible = {} if start else project(data["seats"])
    result = {}
    boxes = data["boxes"]
    if not boxes or set(boxes)-set(SEATS[1:]):
        raise ValueError("请提供已确认的 left、opposite、right 座位")
    for name, box in boxes.items():
        if not box or set(box)-{"river","melds"}:
            raise ValueError("每家仅填已核实的 river 或 melds")
        piece = {}
        if "river" in box:
            current = tiles(box["river"])
            previous = visible.get(name, [])
            if current[:len(previous)] != previous:
                raise ValueError(name+" 牌河不再延续旧记录，核对鸣牌、漏读或换局")
            if len(current)>len(previous):
                piece["river"] = "".join(current[len(previous):])
        if "melds" in box:
            raw = box["melds"].strip()
            groups = [] if raw == "无" else [x.strip() for x in raw.split("|")]
            if len(groups)>4:
                raise ValueError("一家的副露超过四组")
            if start:
                for g in groups:
                    group(g)
                if groups:
                    piece["melds"] = ["".join(g.split()) for g in groups]
            else:
                piece.update(changes(data["seats"][name]["melds"],groups))
        if piece:
            result[name] = piece
    return dict(status="start" if start else "append" if result else "unchanged", opponents=result)


def split_groups(text):
    if text.strip() in ("", "无"):
        return []
    raw = ["".join(g.split()) for g in text.split("|")]
    if len(raw)>4:
        raise ValueError("一家的副露超过四组")
    for g in raw:
        group(g)
    return raw


def current_board(state):
    seats = state["seats"]
    visible = project(seats)
    fields = {"hand":"".join(seats["me"]["hand"]), "dora":"".join(state["dora_indicators"])}
    for name, row in seats.items():
        fields[name+".river"] = "".join(visible[name])
        fields[name+".melds"] = " | ".join(m["tiles"] for m in row["melds"])
        fields[name+".ready"] = "1" if row["riichi"] else "0"
    return fields


def correction(fields):
    board = dict(hand=fields["hand"], dora_indicators=fields["dora"])
    for name in SEATS:
        ready = fields[name+".ready"]
        if ready not in ("0","1"):
            raise ValueError("核对立直状态")
        river = fields[name+".river"]
        board[name] = dict(river="" if river.strip()=="无" else river,
                           melds=split_groups(fields[name+".melds"]), riichi=ready=="1")
    return board


def manual_delta(boxes, seats):
    """Each field contains new tiles only. An explicit @seat refers to its last discard."""
    if not boxes or set(boxes)-set(SEATS[1:]):
        raise ValueError("请选择追加的座位")
    result = {}
    for name, box in boxes.items():
        if set(box)-{"river","melds"}:
            raise ValueError("手动框只填新增牌河或副露")
        patch = {}
        if "river" in box and (added := tiles(box["river"])):
            patch["river"] = "".join(added)
        raw = box.get("melds","").strip()
        if raw and raw!="无":
            for text in raw.split("|"):
                value, mark, source = "".join(text.split()).partition("@")
                if value.startswith("kakan:") and not mark and "kakan" not in patch:
                    patch["kakan"] = value[6:]
                    continue
                hidden, hand = group(value)
                entry = value
                if mark:
                    source = {"上家":"left","对家":"opposite","下家":"right","我":"me"}.get(source,source)
                    if hidden or source not in SEATS or not seats[source]["river"]:
                        raise ValueError("请先核对鸣牌来源和该家已记录的末张")
                    entry = dict(tiles=value, from_seat=source, river_index=len(seats[source]["river"])-1)
                elif not hidden:
                    for src, row in seats.items():
                        if src != name and row["river"] and row["river"][-1] in hand:
                            raise ValueError("末张可能被鸣走。用 333p@上家 标明来源，或在下方修正可见局面")
                patch.setdefault("melds",[]).append(entry)
        if patch:
            result[name] = patch
    return result


def convert_live(data, watch):
    """Convert a complete visible observation to one atomic delta, including calls."""
    boxes = data["boxes"]
    others = set(SEATS[1:])
    if (set(boxes)!=others or any(set(b)!={"river","melds"} for b in boxes.values())
            or set(watch)!={"marks","ready"} or set(watch["marks"])!=others
            or not set(watch["ready"])<=others):
        raise ValueError("自动识别需同时核对三家牌河和副露")
    seats = data.get("seats")
    start = data["mode"]=="start"
    if start != (seats is None):
        raise ValueError("请核对牌局模式")
    visible = {} if start else project(seats)
    now = {name:tiles(boxes[name]["river"]) for name in others}
    result, calls = {}, []
    for who in SEATS[1:]:
        raw = split_groups(boxes[who]["melds"])
        marks = watch["marks"][who]
        if len(raw)!=len(marks):
            raise ValueError("请核对副露横置牌")
        old = [] if start else seats[who]["melds"]
        remaining = Counter(group(m["tiles"]) for m in old)
        patch = {}
        if who in watch["ready"] and (start or not seats[who]["riichi"]):
            patch["riichi"] = True
        # Open groups grow from right to left. Match old groups before processing
        # new ones, preserving repeated identical sequences and red fives.
        for g, mark in reversed(list(zip(raw, marks))):
            hidden, hand = key = group(g)
            if hidden or type(mark) is not int or not 0<=mark<len(hand):
                raise ValueError("暗杠或横置牌不明确，请手动核对")
            if remaining[key]:
                remaining[key] -= 1
                continue
            if not start and len(hand)==4:
                pons = [h for h in remaining if remaining[h] and len(h[1])==3 and not (Counter(h[1])-Counter(hand))]
                if len(pons)==1 and "kakan" not in patch:
                    remaining[pons[0]] -= 1
                    patch["kakan"] = next((Counter(hand)-Counter(pons[0][1])).elements())
                    continue
            src = SEATS[(SEATS.index(who)+min(3,mark+1))%4]
            if len(set(map(face,hand)))>1 and mark:
                raise ValueError("吃牌方向不明确，请核对")
            melds = patch.setdefault("melds",[])
            if not start:
                calls.append((melds,len(melds),src,tiles(g)[mark]))
            melds.append(g)
        if any(remaining.values()):
            raise ValueError("旧副露消失或改变，请核对或结束上一局")
        if patch:
            result[who] = patch
    for melds, pos, src, called in calls:
        prev = visible[src]
        # A just-claimed tile can disappear between frames. Only claim the
        # actual last unclaimed discard, never an earlier copy of the same tile.
        if src!="me" and now[src][:len(prev)]==prev:
            if prev and prev[-1]==called:
                raise ValueError("同牌鸣牌来源不唯一，请手动核对")
            continue  # unseen between frames, already counted once in the meld
        history = seats[src]["river"]
        if (not prev or prev[-1]!=called or history[-1]!=called or
                sum(s==src and t==called for _,_,s,t in calls)!=1):
            raise ValueError("请核对鸣牌来源，若被鸣的是本人弃牌请先追加实切")
        melds[pos] = dict(tiles=melds[pos],from_seat=src,river_index=len(history)-1)
        prev.pop()
    for name in SEATS[1:]:
        prev = visible.get(name,[])
        if now[name][:len(prev)]!=prev:
            raise ValueError("牌河回退或改序，请核对鸣牌、识别结果或换局")
        if len(now[name])>len(prev):
            result.setdefault(name,{})["river"]="".join(now[name][len(prev):])
    return dict(status="start" if start else "append" if result else "unchanged",opponents=result)


if __name__ == "__main__":
    try:
        value = convert(json.load(sys.stdin))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        value = dict(status="review", reason=str(exc))
    print(json.dumps(value, ensure_ascii=False))
    if value["status"] == "review":
        sys.exit(2)

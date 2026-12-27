"""Open-hand routes. Directions are estimates; completed waits require an actual partition."""
from functools import lru_cache

from mahjong.shanten import Shanten
from calculator import FACES, INDEX, counts, groups
from meld_advice import offers, value_tiles
from round_strategy import dora, simple

# Each entry describes three required sequences by the index of the first tile.
SEQUENCES = (
    [("ittsu", (s,s+3,s+6)) for s in (0,9,18)] +
    [("sanshoku_doujun", (i,i+9,i+18)) for i in range(7)]
)
PATTERNS = [(name,tuple(tuple(range(k,k+3)) for k in starts)) for name,starts in SEQUENCES]
VALUE = dict(chinitsu=5, honitsu=2, toitoi=2, sanshoku_doujun=1, ittsu=1, chanta=1,
             junchan=2, honroutou=2, yakuhai=1, tanyao=1, sanshoku_doukou=2, sankantsu=2)


def fixed_faces(raw):
    return tuple(tuple(sorted(INDEX[t] for t in group)) for group in raw)


def triplet(g):
    return g[0] == g[-1]


@lru_cache(maxsize=32768)
def partitions(shape, pair=True):
    """Enumerate all standard concealed decompositions with exactly one pair."""
    first = next((i for i,n in enumerate(shape) if n), None)
    if first is None:
        return () if pair else ((),)
    options = []
    if pair and shape[first] >= 2:
        options.append((first, first))
    if shape[first] >= 3:
        options.append((first,)*3)
    if first < 27 and first%9 < 7 and shape[first+1] and shape[first+2]:
        options.append((first, first+1, first+2))
    result = []
    for group in options:
        rest = list(shape)
        for i in group:
            rest[i] -= 1
        for tail in partitions(tuple(rest), pair and len(group)!=2):
            result.append((group,)+tail)
    return tuple(result)


def completed(shape, fixed, values):
    """Recognized open yaku, independent of dora and situational bonuses."""
    routes = set()
    for parts in partitions(tuple(shape)):
        melds = fixed + parts
        tiles = {i for g in melds for i in g}
        sets = {g[0] for g in melds if len(g)>=3 and triplet(g)}
        if sets & values:
            routes.add("yakuhai")
        if all(simple(i) for i in tiles):
            routes.add("tanyao")
        suited = {i//9 for i in tiles if i<27}
        honors = any(i>=27 for i in tiles)
        if len(suited)==1:
            routes.add("honitsu" if honors else "chinitsu")
        if len(sets)==4:
            routes.add("toitoi")
        if sum(len(g)==4 for g in fixed)>=3:
            routes.add("sankantsu")
        if any({i,i+9,i+18} <= sets for i in range(9)):
            routes.add("sanshoku_doukou")
        if all(any(not simple(i) for i in g) for g in melds):
            if len(sets)==4:
                routes.add("honroutou")
            else:
                routes.add("chanta" if honors else "junchan")
        for name, pattern in PATTERNS:
            if all(g in melds for g in pattern):
                routes.add(name)
    return sorted(routes, key=lambda name:(-VALUE[name], name))


def win_outs(shape, fixed, values, known, river):
    """Public unseen copies only. Shape furiten also includes no-yaku and exhausted waits."""
    valid = {}
    furiten = False
    for i in range(34):
        if shape[i]>=4:
            continue
        shape[i] += 1
        if Shanten.calculate_shanten(shape)==-1:
            if i in river:
                furiten = True
            if known[i]<4:
                routes = completed(shape, fixed, values)
                if routes:
                    valid[FACES[i]] = dict(routes=routes, unseen=4-known[i])
        shape[i] -= 1
    live = sum(v["unseen"] for v in valid.values())
    return live, furiten, valid


def directions(shape, fixed, values, sh):
    """Conservative partial paths for non-tenpai. These are not a yaku guarantee."""
    paths = []
    secured = any(triplet(g) and g[0] in values for g in fixed)
    if secured or any(shape[i]>=3 for i in values):
        paths.append("yakuhai")
    faces = [i for i,n in enumerate(shape) if n]
    locked = {i for g in fixed for i in g}
    if all(simple(i) for i in locked) and all(simple(i) for i in faces):
        paths.append("tanyao")
    suits = {i//9 for i in faces if i<27} | {i//9 for i in locked if i<27}
    if len(suits)==1:
        paths.append("honitsu" if any(i>=27 for i in faces) or any(i>=27 for i in locked)
                     else "chinitsu")
    if all(triplet(g) for g in fixed):
        triplets = len(fixed) + sum(n>=3 for n in shape)
        pairs = sum(n==2 for n in shape)
        if triplets + pairs >= 5 and 4-triplets <= sh:
            paths.append("toitoi")
        if all(not simple(i) for i in locked) and all(not simple(i) for i in faces):
            paths.append("honroutou")
    if sh<=1:
        for name, pattern in PATTERNS:
            missing = [g for g in pattern if g not in fixed]
            if len(missing) <= 4-len(fixed) and len(missing)<3 and sum(
                    not shape[i] for g in missing for i in g) <= 1:
                paths.append(name)
        if all(any(not simple(i) for i in g) for g in fixed) and all(
                i>=27 or i%9 in (0,1,2,6,7,8) for i in faces):
            if sum(n for i,n in enumerate(shape) if not simple(i)) >= 5-len(fixed):
                paths.append("chanta" if any(i>=27 for i in faces+list(locked)) else "junchan")
    return paths


def context(state):
    me = state["seats"]["me"]
    raw = [g for _,g,_ in groups([m["tiles"] for m in me["melds"]],4)]
    return me, raw, value_tiles(state["seat"],state["round_wind"])


def choose_call(state, known, source, tile, style):
    me, raw, values = context(state)
    hand = me["hand"]
    if me["riichi"] or state["remaining_tiles"]==0:
        return None
    before = Shanten.calculate_shanten(counts(hand))
    if before<=0 or len(raw)==4:
        return None
    bonus = [dora(INDEX[t],4) for t in state["dora_indicators"]]
    doors = [v for k,v in state["seats"].items() if k!="me" and v["riichi"]]
    safe = [{INDEX[t] for t in v["river"]+v.get("passed",[])} for v in doors]
    river = {INDEX[t] for t in me["river"]}
    best = None
    for kind,take,after,legal,_ in offers(hand,raw,tile,source=="left",values,extended=True):
        fixed = fixed_faces(raw+[take+[tile]])
        shape = counts(after)
        for discard in legal:
            i = INDEX[discard]
            if doors and not all(i in row for row in safe):
                continue
            rest = shape.copy()
            rest[i] -= 1
            sh = Shanten.calculate_shanten(rest)
            if sh>=before or (doors and sh>0) or (best and sh>best[0][0]):
                continue
            lost = bonus.count(i) + int(discard.startswith("0"))
            if sh==0:
                live, furiten, valid = win_outs(rest,fixed,values,known,river|{i})
                if not live:
                    continue
                routes = sorted({name for v in valid.values() for name in v["routes"]},
                                key=lambda name:(-VALUE[name],name))
            else:
                routes = directions(rest,fixed,values,sh)
                if not routes:
                    continue
                if style in ("guard4","pace","focus","value4","flex4") and not raw and not any(
                        r in ("yakuhai","chinitsu","honitsu","toitoi") for r in routes):
                    if not ("tanyao" in routes and sh==1):
                        continue
                if not raw and routes==["tanyao"] and style not in ("sprint","race","rush","flex4"):
                    if sum(INDEX[t] in bonus or t.startswith("0") for t in hand)<2:
                        continue
                furiten, valid, live = False, {}, 0
                for j,n in enumerate(known):
                    if n==4 or (routes==["tanyao"] and not simple(j)):
                        continue
                    if routes==["toitoi"] and rest[j]!=2:
                        continue
                    if routes[0] in ("honitsu","chinitsu") and j<27 and j//9!=fixed[0][0]//9:
                        # An honor pon does not determine which suit will be kept.
                        if fixed[0][0]<27:
                            continue
                    rest[j] += 1
                    if Shanten.calculate_shanten(rest)<sh:
                        live += 4-n
                    rest[j] -= 1
                if not live:
                    continue
            route = max(routes, key=VALUE.get)
            if style in ("focus","flex4") and not raw and sh==0:
                if (furiten or live<=2) and not doors and (state["remaining_tiles"] or 0)>24:
                    continue
            score = live*(0.25 if furiten else 1) - 2*lost + 0.75*(VALUE[route]-1)
            key = (sh, -score, lost, i)
            if best is None or key < best[0]:
                best = key, dict(action=kind, consume=take, discard=discard, shanten=sh,
                                 yaku_route=route, routes=routes, route_ukeire=live,
                                 own_discard_wait=furiten, yaku_waits=valid)
    return best[1] if best else None


def refine(state, known, result, style):
    """Prioritize winnable waits for open hands, retaining the option to fold."""
    me, raw, values = context(state)
    fixed = fixed_faces(raw)
    choices = result["candidates"]
    river = {INDEX[t] for t in me["river"]}
    hand = counts(me["hand"])
    decision = result["decision"]
    if decision["reason"]=="fold":
        return
    target = min(c["shanten"] for c in choices)
    best = None
    for rank,c in enumerate(choices):
        if c["shanten"]!=target:
            continue
        i = INDEX[c["discard"]]
        rest = hand.copy()
        rest[i] -= 1
        if target==0:
            live,furiten,valid = win_outs(rest,fixed,values,known,river|{i})
            routes = sorted({name for v in valid.values() for name in v["routes"]},
                            key=lambda name:(-VALUE[name],name))
            c.update(yaku_waits=valid, route_ukeire=live)
            if not routes:
                continue
            key = (-live*(0.25 if furiten else 1), rank)
        else:
            routes = directions(rest,fixed,values,target)
            if not routes:
                continue
            key = (0,rank)
        if best is None or key < best[0]:
            best = key,rank,routes
    if best:
        _,rank,routes = best
        choices.insert(0, choices.pop(rank))
        decision.update(yaku_route=routes[0], routes=routes, selected_ukeire=choices[0]["ukeire"])
    elif target==0:
        decision["warning"] = "no_known_live_yaku_wait"


def describe_routes(state, known, result):
    """Describe the actual 13-tile state or the proposed cut. Do not count dora as yaku."""
    if result["status"] not in ("await_draw","compare_discards"):
        return
    me,raw,values = context(state)
    hand = me["hand"].copy()
    river = {INDEX[t] for t in me["river"]}
    distance = result["shanten"]
    if result["status"]=="compare_discards":
        cut = result["recommended_discard"]
        hand.remove(cut)
        river.add(INDEX[cut])
        distance = result["candidates"][0]["shanten"]
    fixed = fixed_faces(raw)
    shape = counts(hand)
    opened = any(not m["tiles"].startswith("ankan:") for m in me["melds"])
    if distance==0 and opened:
        live,furiten,valid = win_outs(shape,fixed,values,known,river)
        result["yaku_paths"] = dict(stage="open_tenpai", waits=valid, route_ukeire=live,
                                    own_discard_wait=furiten)
    else:
        possible = directions(shape,fixed,values,distance)
        if not raw:
            if Shanten.calculate_shanten_for_chiitoitsu_hand(shape)<=min(2,distance+1):
                possible.append("chiitoitsu")
            if Shanten.calculate_shanten_for_kokushi_hand(shape)<=min(3,distance+1):
                possible.append("kokushi")
        if not opened and distance==0:
            possible.append("menzen_tsumo")
        result["yaku_paths"] = dict(stage="potential", routes=possible)

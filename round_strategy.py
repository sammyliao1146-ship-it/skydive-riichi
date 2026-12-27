"""Explainable table heuristics. Risk tiers are ordering hints, not probabilities."""

from functools import lru_cache

from mahjong.shanten import Shanten

from calculator import FACES, INDEX, analyze, counts, groups, score


def simple(i):
    return i < 27 and 0 < i % 9 < 8


def risk(i, river, known):
    if i in river:
        return "genbutsu", 0
    if i >= 27:
        return ("visible_honor", 1) if known[i] >= 3 else ("unknown", 3)
    rank = i % 9 + 1
    # Every possible two-sided wait including this tile has a corresponding suji.
    offsets = [d for d in (-3, 3) if 1 <= rank + d <= 9]
    blocked = []
    for d in offsets:
        step = d // 3
        if i + d in river:
            blocked.append("suji")
        elif known[i + step] == 4 or known[i + step * 2] == 4:
            blocked.append("wall")
    if len(blocked) == len(offsets):
        return ("+".join(sorted(set(blocked))), 1)
    if blocked:
        return "partial_" + blocked[0], 2
    if any(t // 9 == i // 9 and (rank < (t % 9 + 1) <= 4 or
                                 rank > (t % 9 + 1) >= 6) for t in river[:3]):
        return "early_outside", 2
    return "unknown", 3


def dora(i, players):
    if players == 3 and i in (0, 8):
        return 8 - i
    if i < 27:
        return 9 * (i // 9) + (i + 1) % 9
    if i < 31:
        return 27 + (i - 26) % 4
    return 31 + (i - 30) % 3


def discarded_waits(hand, river, players):
    shape = counts(hand)
    waits = []
    for i in sorted({INDEX[t] for t in river}):
        if shape[i] == 4 or (players == 3 and 1 <= i <= 7):
            continue
        shape[i] += 1
        if Shanten.calculate_shanten(shape) == -1:
            waits.append(FACES[i])
        shape[i] -= 1
    return waits


def waiting_value(result, state, hand, river, melds, draws):
    result["own_discard_waits"] = discarded_waits(hand, river, state["players"])
    if state["players"] != 4 or not state["seat"] or not state["round_wind"]:
        return
    # Ordinary tsumo, no new riichi, ura, honba or sticks. No expected-value claim.
    projected = {}
    for tile in draws:
        try:
            value = score("".join(hand) + tile, tile, "tsumo", state["seat"],
                          state["round_wind"], melds, state["seats"]["me"]["riichi"],
                          "".join(state["dora_indicators"]))
        except ValueError:
            # A fourth five might have to be red. Do not guess its identity.
            projected[tile] = {"status": "check_red_identity"}
            continue
        projected[tile] = dict(status=value["status"], yaku=value.get("yaku", []),
                               total=(value["points"] or {}).get("total"))
    result["ordinary_tsumo_if_drawn"] = projected


def threat_risk(signal):
    if signal == "genbutsu":
        return 0
    if signal == "unknown":
        return 3
    return 2 if signal.startswith(("early", "partial")) else 1


def order_candidates(state, result, threats, danger, costs, bonuses, hand, own_river, *, value, guard):
    """Use a conditional push at one shanten. Risk ranks are not probabilities."""
    choices = result["candidates"]
    distance = min(c["shanten"] for c in choices)
    peak = max(c["ukeire"] for c in choices if c["shanten"] == distance)
    scores = state["scores"]
    lead = scores[0] - max(scores[1:]) if scores else None
    protect = lead is not None and lead >= 8000
    threshold = 16 if result["late"] else 12
    push = distance == 1 and len(threats) == 1 and (
        result["dora_in_hand"] >= 2 or (peak >= threshold and not protect))
    if guard:
        last = state.get("last", False)
        trailing = last and scores and all(x > scores[0] for x in scores[1:])
        if trailing and distance == 1:
            push = bool(threats)
        elif push and (protect or (last and lead is not None and lead > 0) or
                       (result["late"] and peak < 10)):
            push = False
        elif push and peak < 16 and result["dora_in_hand"] < 2:
            push = any(c["shanten"] == 1 and c["ukeire"] >= 6 and
                       threat_risk(danger[c["discard"]][threats[0]]) <= 1 for c in choices)
    fold = bool(threats) and distance > 0 and not push

    def key(c):
        tile = c["discard"]
        i = INDEX[tile]
        lost = bonuses.count(i) + int(tile.startswith("0"))
        marks = danger[tile]
        unsafe = sum(marks[k] != "genbutsu" for k in (threats or marks))
        risk_sum = sum(threat_risk(marks[k]) for k in threats)
        draws = c["ukeire"] + c.get("shape_adjustment",0)
        if fold:
            # Break equal safety against real threats by progress, then by other seats.
            return (unsafe, risk_sum, c["shanten"], -draws, lost, costs[tile], i)
        if push:
            return (c["shanten"], risk_sum > 1, 4 * risk_sum + 2 * lost - draws,
                    unsafe, costs[tile], i)
        if c["shanten"] == 0:
            after = hand.copy()
            after.remove(tile)
            if discarded_waits(after, own_river + [tile], state["players"]):
                # Furiten prevents ron on every wait. Preserve the raw tile count in the API.
                draws *= 0.25
        if value:
            # Small sacrifices in raw ukeire for dora and flexible, central tiles.
            center = min(3, i%9, 8-i%9) if i < 27 else 0
            draws -= (1.5 if not c["shanten"] else 4) * lost
            if c["shanten"]:
                draws -= 0.65 * center
        return (c["shanten"], -draws, lost, unsafe, costs[tile], i)

    choices.sort(key=key)
    result["strategy"] = "defense" if fold else "efficiency"
    reason = ("fold" if fold else "push" if push else
              "tenpai" if distance == 0 else "develop")
    result["decision"] = dict(reason=reason, best_ukeire=peak, lead=lead,
                              selected_ukeire=choices[0]["ukeire"])


def automatic_order(state, result, threats, danger, costs, bonuses, hand, own_river):
    four = state["players"] == 4
    order_candidates(state, result, threats, danger, costs, bonuses, hand, own_river,
                     value=four, guard=four)


def evaluate(state, known, claimed, *, auto_order=automatic_order, policy=None):
    board, players = state["seats"], state["players"]
    me = board["me"]
    hand, own_river = me["hand"], me["river"]
    melds = [m["tiles"] for m in me["melds"]]
    fixed = groups(melds, players)
    owned = hand + [t for _, group, _ in fixed for t in group]
    mine = counts(owned)
    visible = "".join(face * (known[i] - mine[i]) for i, face in enumerate(FACES))
    result = analyze("".join(hand), players, visible, melds)
    enemies = {k: v for k, v in board.items() if k != "me"}
    rivers = {k: [INDEX[t] for t in v["river"]] for k, v in enemies.items()}
    passed = {k:{INDEX[t] for t in v.get("passed", [])} if v["riichi"] else set()
              for k,v in enemies.items()}
    weights = {k: 5 if s["riichi"] else 1 + min(2, len(s["melds"]))
               for k, s in enemies.items()}
    if policy in ("race","sprint","tactical","rush","kan","drive","vision","pace","guard4","focus","value4","flex4"):
        # Two cheap exposed groups alone are a weaker signal than riichi.
        for k,v in enemies.items():
            if v["riichi"] or len(v["melds"])!=2:
                continue
            bonus = [dora(INDEX[t],players) for t in state["dora_indicators"]]
            value = sum(t.startswith("0") or INDEX[t] in bonus
                        for _,group,_ in groups([m["tiles"] for m in v["melds"]],players)
                        for t in group)
            if value < 2 and (policy=="rush" or len(v["river"])<12):
                weights[k] = 2
    threats = [k for k, weight in weights.items() if weight >= 3]
    danger = {}
    costs = {}
    for tile in dict.fromkeys(hand):
        marks = {k: ("genbutsu", 0) if INDEX[tile] in passed[k] else risk(INDEX[tile], river, known)
                 for k, river in rivers.items()}
        danger[tile] = {k: label for k, (label, _) in marks.items()}
        costs[tile] = sum(weights[k] * cost for k, (_, cost) in marks.items())

    bonuses = [dora(INDEX[t], players) for t in state["dora_indicators"]]
    bonus_count = sum(mine[i] for i in bonuses) + sum(t.startswith("0") for t in owned)
    rank = None
    if state["scores"]:
        rank = 1 + sum(x > state["scores"][0] for x in state["scores"][1:])
    late = state["remaining_tiles"] is not None and state["remaining_tiles"] <= 18
    human = state["strategy"] in ("human", "human_rl")
    mode = "auto" if human else state["strategy"]
    result.update(strategy=mode, basis="public_tiles_heuristic", threats=threats,
                  risk_by_tile=danger, rank=rank, late=late, dora_in_hand=bonus_count,
                  claimed_discards=len(claimed))
    result.pop("defense_fallback", None)
    if result["status"] == "await_draw" and result["shanten"] == 0:
        waiting_value(result, state, hand, own_river, melds, result["improving"])
    if result["status"] != "compare_discards":
        return result
    if me["riichi"]:
        result.pop("recommended_discard")
        result.pop("candidates")
        result["status"] = "riichi_locked"
        return result

    def key(choice):
        tile = choice["discard"]
        signals = danger[tile]
        unsafe = sum(signals[k] != "genbutsu" for k in (threats or enemies))
        keep_value = bonuses.count(INDEX[tile]) + int(tile.startswith("0"))
        efficiency = (choice["shanten"], -choice["ukeire"], keep_value)
        safety = (unsafe, costs[tile])
        return (safety + efficiency if mode == "defense" else efficiency + safety) + (INDEX[tile],)

    for choice in result["candidates"]:
        choice.pop("genbutsu")
    if policy in ("drive","pace","guard4","focus","value4","flex4") and mode=="auto" and players==4:
        # Prioritize usable improvements instead of raw count, preserving the raw API.
        signals = [k for k,v in enemies.items() if v["melds"] and not v["riichi"]]
        for c in result["candidates"]:
            if c["shanten"]==0:
                continue
            tile = c["discard"]
            i = INDEX[tile]
            progress = sum(n for t,n in c["improving"].items() if simple(INDEX[t]))
            weight = 0.16*progress
            if signals:
                weight -= sum(threat_risk(danger[tile][k]) for k in signals)*0.40
            c["shape_adjustment"] = round(weight,2)
    if mode == "auto":
        auto_order(state, result, threats, danger, costs, bonuses, hand, own_river)
    else:
        result["candidates"].sort(key=key)
    if (policy in ("vision","pace","focus","value4","flex4") and mode=="auto" and players==4 and not fixed
            and not threats and result["candidates"][0]["shanten"]==1):
        forecast_waits(result["candidates"],hand,own_river,known,bonuses)
        result["decision"]["selected_ukeire"] = result["candidates"][0]["ukeire"]
    if (policy in ("focus","value4","flex4") and mode=="auto" and players==4 and not fixed
            and result["candidates"][0]["shanten"]==0 and
            (state["remaining_tiles"] is not None and state["remaining_tiles"]>=4) and
            (not state["scores"] or state["scores"][0]>=1000)):
        compare_tenpai(state,result["candidates"],hand,own_river,melds,threats,danger,policy!="value4")
        result["decision"]["selected_ukeire"] = result["candidates"][0]["ukeire"]
    # A hand opened for tanyao must not silently acquire a terminal or honor.
    # Leave manual efficiency and defense untouched.
    if policy and players==4 and mode=="auto" and any(opened for _,_,opened in fixed):
        from yaku_paths import refine
        refine(state,known,result,policy)
    elif (players == 4 and mode == "auto" and fixed and any(opened for _,_,opened in fixed)
            and all(simple(INDEX[t]) for _,group,_ in fixed for t in group)
            and sum(not simple(INDEX[t]) for t in hand) == 1):
        result["candidates"].sort(key=lambda c:simple(INDEX[c["discard"]]))
        if "decision" in result:
            result["decision"].update(yaku_route="tanyao",
                                      selected_ukeire=result["candidates"][0]["ukeire"])
    if human and players == 4 and not state.get("just_called"):
        if state["strategy"] == "human_rl":
            from human_rl import apply
        else:
            from human_policy import apply
        apply(state,known,result)
    best = result["candidates"][0]
    tile = best["discard"]
    result.update(recommended_discard=tile,
                  genbutsu_for=[k for k, signal in danger[tile].items() if signal == "genbutsu"])
    if best["shanten"] == 0:
        after = hand.copy()
        after.remove(tile)
        waiting_value(result, state, after, own_river + [tile], melds, best["improving"])
    return result


@lru_cache(maxsize=8192)
def _winning_faces(shape):
    """Closed 13-tile shapes only. Visible copies, red fives and furiten vary by line."""
    if Shanten.calculate_shanten(shape)!=0:
        return ()
    work=list(shape)
    waits=[]
    for i,n in enumerate(shape):
        if n==4:
            continue
        work[i]+=1
        if Shanten.calculate_shanten(work)==-1:
            waits.append(i)
        work[i]-=1
    return tuple(waits)


def forecast_waits(choices, hand, river, known, bonuses):
    """One further draw and cut, strictly bounded. Use known copies, never a sampled wall."""
    best = choices[0]["ukeire"]
    options = [c for c in choices if c["shanten"]==1 and c["ukeire"]>=best-4 and c["ukeire"]][:3]
    if len(options)<2:
        return
    for c in options:
        cut = c["discard"]
        after = hand.copy()
        after.remove(cut)
        own = {INDEX[t] for t in river+[cut]}
        effective = {}
        # At most eight continuations per candidate. Stable order for tied quantities.
        for draw,n in sorted(c["improving"].items(), key=lambda x:(-x[1],INDEX[x[0]]))[:8]:
            # Only tenpai cuts can score here. Avoid computing all of the
            # non-tenpai ukeire for every branch of the conditional draw table.
            next_hand=after+[draw]
            shape=counts(next_hand)
            drawn_index=INDEX[draw]
            quality = 0
            for out in dict.fromkeys(next_hand):
                idx=INDEX[out]
                shape[idx]-=1
                wins=_winning_faces(tuple(shape))
                shape[idx]+=1
                if not wins:
                    continue
                live={i:4-known[i]-(i==drawn_index) for i in wins if known[i]+(i==drawn_index)<4}
                count=sum(live.values())
                if any(i in own or i==idx for i in live):
                    count *= .25
                cost = bonuses.count(INDEX[out])+int(out.startswith("0"))
                quality = max(quality,count-1.25*cost)
            effective[draw] = (n,quality)
        n = sum(x for x,_ in effective.values())
        value = sum(x*y for x,y in effective.values())/n if n else 0
        loss = bonuses.count(INDEX[cut])+int(cut.startswith("0"))
        c["next_wait_estimate"] = round(value,3)
        c["continuation_score"] = (value+2)*c["ukeire"]-15*loss
    chosen = max(options,key=lambda c:c["continuation_score"])
    choices.insert(0,choices.pop(choices.index(chosen)))


def compare_tenpai(state, choices, hand, river, melds, threats, danger, tight):
    """Balance clean waits and known hand value across the top three ready cuts."""
    if not state.get("seat") or not state.get("round_wind"):
        return
    options = [c for c in choices if c["shanten"]==0 and c["ukeire"]][:3]
    if len(options)<2:
        return
    for c in options:
        tile = c["discard"]
        after = hand.copy()
        after.remove(tile)
        furiten = bool(discarded_waits(after,river+[tile],4))
        total = 0
        for draw,n in c["improving"].items():
            try:
                value = score("".join(after)+draw,draw,"ron",state["seat"],state["round_wind"],
                              melds,True,"".join(state["dora_indicators"]))
            except ValueError:
                return
            points = (value["points"] or {}).get("total",0)
            total += n*(points/2000)**0.58
        risk = sum(threat_risk(danger[tile][k]) for k in threats)
        c["wait_value_weight"] = round((0.25 if furiten else 1)*total-(1.1 if tight else .4)*risk,3)
    chosen = max(options,key=lambda c:c["wait_value_weight"])
    choices.insert(0,choices.pop(choices.index(chosen)))

"""Four-player discard imitation. Pure Python inference, shared features with offline training."""
from array import array
from functools import lru_cache
import json
import math
from pathlib import Path

from calculator import FACES, INDEX, counts, groups
from human_defense import adjust
from round_strategy import dora, risk

MODEL = Path(__file__).with_name("human_discard.json")
FEATURES = """
back back_ready back_one back_late back_threat back_open back_multi
loss loss_fraction best_ukeire ready_loss one_loss loss_threat dead furiten
honor wind dragon value double_value guest honor_seen honor_dead value_pair
terminal edge center lone lone_edge inner_lone pair third quad last_pair many_pairs
adjacent gap three_between middle run near_dora near2_dora dora red red_with_plain
exposed copies_safe same_suit flush isolated_suit tanyao tanyao_open
own_repeat seen_by_others seen_late early_honor late_honor early_terminal late_lone
riichi_safe riichi_risk riichi_safe_ready riichi_safe_far riichi_risk_late
meld_safe meld_risk meld_late safe_to_dealer risk_leading risk_trailing
drawn drawn_late drawn_ready drawn_threat drawn_far drawn_pair own_open turn distance
threats open_groups gap_to_first value_owned top_outs draw_known
relative_width same_shanten_options total_pairs outside max_suit suit_honors
adjacent_exposed gap_exposed adjacent_pair double_gap outside_of_sequence
third_stranded ryanmen sequence_side true_isolate lone_of_suit solo_run
opp_last recent_cut riichi_dora
""".split()


def features(state, known, choices):
    """Rows are in the caller's candidate order. Never read another player's hand."""
    board = state["seats"]
    me = board["me"]
    shape = counts(me["hand"])
    fixed = groups([x["tiles"] for x in me["melds"]],4)
    opened = any(o for _,_,o in fixed)
    owned = counts(me["hand"] + [t for _,g,_ in fixed for t in g])
    ready, calls, rivers = [], [], []
    for name,v in board.items():
        if name == "me":
            continue
        river = [INDEX[t] for t in v["river"]]
        rivers.append(set(river))
        if v["riichi"]:
            ready.append(river)
        elif v["melds"]:
            calls.append((river,min(3,len(v["melds"]))))
    scores = state.get("scores")
    lead = scores[0]-max(scores[1:]) if scores else 0
    seat = INDEX.get(state.get("seat"),-1)
    wind = INDEX.get(state.get("round_wind"),-1)
    dealer = (seat-27)-1 if 28 <= seat <= 30 else None
    remaining = state["remaining_tiles"]
    turn = (70-remaining)/70 if remaining is not None else min(1,len(me["river"])/17)
    early, late = turn < .3, turn >= .7
    bonuses = [dora(INDEX[t],4) for t in state["dora_indicators"]]
    river = {INDEX[t] for t in me["river"]}
    suits = [sum(owned[j:j+9]) for j in (0,9,18)]
    dominant = max(suits)
    outside = sum(n for i,n in enumerate(owned) if i>=27 or i%9 in (0,8))
    pairs = sum(n>=2 for n in shape)
    distance = min(c["shanten"] for c in choices)
    peak = max(c["ukeire"] for c in choices if c["shanten"]==distance)
    top_choices = sum(c["shanten"]==distance for c in choices)
    draw = state.get("last_draw")
    owned_dora = sum(owned[j] for j in bonuses)+sum(t.startswith("0") for t in me["hand"])
    recent = [INDEX[t] for name,v in board.items() if name!="me" for t in v["river"][-2:]]
    last = [INDEX[v["river"][-1]] for name,v in board.items() if name!="me" and v["river"]]
    rows = []
    for c in choices:
        tile = c["discard"]
        i = INDEX[tile]
        back = c["shanten"]-distance
        loss = 0 if back else peak-c["ukeire"]
        frac = loss/max(1,peak)
        furiten = (c["shanten"] == 0 and
                   any(INDEX[t] in river or INDEX[t]==i for t in c["improving"]))
        n = shape[i]
        honor = i>=27
        edge = 0 if honor else min(i%9,8-i%9)
        terminal = not honor and edge==0
        value = (i==seat)+(i==wind)+(i>=31)
        seen = known[i]-n
        suit = 0 if honor else suits[i//9]
        left = right = l2 = r2 = l3 = r3 = 0
        if not honor:
            pos = i%9
            left, right = shape[i-1] if pos else 0, shape[i+1] if pos<8 else 0
            l2, r2 = shape[i-2] if pos>=2 else 0, shape[i+2] if pos<=6 else 0
            l3, r3 = shape[i-3] if pos>=3 else 0, shape[i+3] if pos<=5 else 0
        lone = not honor and n==1 and not (left or right or l2 or r2)
        near = [abs(i-j) for j in bonuses if not honor and i//9==j//9]
        safe = sum(i in r for r in ready)
        danger = sum(risk(i,r,known)[1] for r in ready)/3
        call_safe = sum(w for r,w in calls if i in r)/3
        call_risk = sum(w*risk(i,r,known)[1] for r,w in calls)/9
        common = sum(i in r for r in rivers)
        red = tile.startswith("0")
        drawn = tile == draw
        adj_seen = gap_seen = 0
        if not honor:
            adj_seen = sum(known[i+d]-shape[i+d] for d in (-1,1) if 0<=pos+d<=8)
            gap_seen = sum(known[i+d]-shape[i+d] for d in (-2,2) if 0<=pos+d<=8)
        sequence_side = bool((left and l2) or (right and r2))
        rows.append((
            back, back*(distance==0), back*(distance==1), back*late, back*bool(ready),
            back*opened, back*(len(ready)>1),
            loss/16, frac, not back and loss==0, frac*(distance==0), frac*(distance==1),
            frac*bool(ready), c["ukeire"]==0, furiten,
            honor, 27<=i<=30, i>=31, bool(value), value==2, honor and not value,
            honor*min(2,seen), honor and known[i]>=3, bool(value) and n==2,
            terminal, edge==1, edge/4, lone, lone and edge<=1, lone and edge>=2,
            n==2, n==3, n==4, n==2 and pairs==1, n==2 and pairs>=4 and not opened,
            bool(left)+bool(right), bool(l2)+bool(r2), bool(l3)+bool(r3), bool(left and right),
            bool((left and l2) or (right and r2)), 1 in near, 2 in near,
            bonuses.count(i), red, red and n>=2,
            seen/3, known[i]>=3, suit/9, suit==dominant and dominant>=8,
            suit==1, (honor or terminal) and outside<=2, (honor or terminal) and opened,
            i in river, common/3, turn*common/3, early and honor, late and honor,
            early and terminal, late and lone,
            safe, danger, safe*(distance==0), safe*(distance>=2), danger*late,
            call_safe, call_risk, call_risk*late, dealer is not None and i in rivers[dealer],
            danger*(lead>=8000), danger*(lead<=-8000),
            drawn, drawn*turn, drawn*(distance==0), drawn*bool(ready), drawn*(distance>=2),
            drawn*(n>=2), opened, turn, distance/4, len(ready), len(fixed), lead/25000,
            owned_dora, peak/32, draw is not None, c["ukeire"]/32, top_choices/10,
            pairs/4, outside/7, dominant/9, (suit+sum(owned[27:]))/14,
            adj_seen/4, gap_seen/4, left>=2 or right>=2, bool(l2 and r2),
            bool((left and l2 and l3) or (right and r2 and r3)),
            lone and bool(l3 or r3), bool(edge and ((left and pos>1) or (right and pos<7))),
            sequence_side, lone and not (l3 or r3), suit==1 and dominant>=6,
            sequence_side and not ((left and right) or l3 or r3) and n==1,
            i in last, i in recent, danger*bool(i in bonuses or red),
        ))
    return rows


@lru_cache(maxsize=1)
def model():
    data = json.loads(MODEL.read_text())
    if (data["format"] != "logit-hist-v1" or data["features"] != FEATURES
            or not data["trees"] or len(data["mix"]) != 2
            or len(data["weights"]) != len(FEATURES) or not all(map(math.isfinite,data["weights"]))):
        raise ValueError("真人弃牌模型版本或特征不匹配")
    return data


def logits(rows, params):
    linear, nonlinear = params["mix"]
    scores = []
    for row in rows:
        x = array("f", row)
        score = sum(v*w for v,w in zip(x,params["weights"],strict=True))
        leaves = 0.
        for tree in params["trees"]:
            node = tree[0]
            while len(node)>1:
                feature, threshold, left, right = node
                node = tree[left if x[feature] <= threshold else right]
            leaves += node[0]
        scores.append(linear*score+nonlinear*leaves)
    return scores


def predict(state, known, choices):
    scores = logits(features(state,known,choices),model())
    order = sorted(range(len(choices)),key=lambda j:(-scores[j], choices[j]["discard"]))
    top = scores[order[0]]
    z = sum(math.exp(x-top) for x in scores)
    return [dict(discard=choices[j]["discard"], share=round(math.exp(scores[j]-top)/z,6))
            for j in order]



def guard(state, result, candidate, ranking):
    """Keep the existing controls for defense, tenpai, dora and open yaku paths."""
    decision = result["decision"]
    first = result["candidates"][0]
    if candidate is first:
        return "agree"
    if decision["reason"] != "develop":
        return decision["reason"]
    if candidate["shanten"] != first["shanten"]:
        return "shanten"
    if candidate["ukeire"] < first["ukeire"]-min(4, first["ukeire"]//5):
        return "ukeire"
    old = next(r for r in ranking if r["discard"] == first["discard"])
    if ranking[0]["share"]-old["share"] < .06:
        return "close"
    bonuses = [dora(INDEX[t],4) for t in state["dora_indicators"]]

    def loss(c):
        return bonuses.count(INDEX[c["discard"]])+int(c["discard"].startswith("0"))

    if loss(candidate) > loss(first):
        return "dora"
    if "continuation_score" in first and candidate.get("continuation_score",0) < .9*first["continuation_score"]:
        return "continuation"
    if "yaku_route" in decision:
        from yaku_paths import context, directions, fixed_faces
        me, raw, values = context(state)
        after = counts(me["hand"])
        after[INDEX[candidate["discard"]]] -= 1
        routes = directions(after,fixed_faces(raw),values,candidate["shanten"])
        if decision["yaku_route"] not in routes:
            return "yaku"
        decision["routes"] = routes
    return "rerank"


def apply(state, known, result):
    choices = result["candidates"]
    baseline = choices[0]["discard"]
    ranking = predict(state,known,choices)
    candidate = next(c for c in choices if c["discard"] == ranking[0]["discard"])
    reason = guard(state,result,candidate,ranking)
    if reason == "rerank":
        choices.insert(0, choices.pop(choices.index(candidate)))
        result["decision"]["selected_ukeire"] = candidate["ukeire"]
    result["human_model"] = dict(id=model()["id"], top=ranking[:3],
                                 baseline=baseline, reason=reason, changed=reason=="rerank")
    adjust(state, known, result)

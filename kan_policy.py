"""Four-player kan decisions made before any unknown indicator or replacement draw."""
from mahjong.shanten import Shanten

from calculator import INDEX, counts, groups
from yaku_paths import context, directions, fixed_faces, partitions, win_outs


def tenpai_waits(shape):
    waits = set()
    for i,n in enumerate(shape):
        if n>=4:
            continue
        shape[i] += 1
        if Shanten.calculate_shanten(shape)==-1:
            waits.add(i)
        shape[i] -= 1
    return waits


def unchanged_riichi(shape, i, after):
    """Allow only the drawn fourth tile of an unambiguous locked triplet."""
    before = shape.copy()
    before[i] -= 1
    old = tenpai_waits(before)
    if not old or old != tenpai_waits(after):
        return False
    for j in old:
        before[j] += 1
        options = partitions(tuple(before))
        before[j] -= 1
        if not options or any((i,i,i) not in option for option in options):
            return False
    return True


def kan_options(state, known, *, discard=None, drawn=None):
    """Use discard for daiminkan and drawn for ankan/kakan. Requires a confirmed turn."""
    me,raw,values = context(state)
    hand = me["hand"]
    shape = counts(hand)
    external = discard is not None
    if len(hand)+3*len(raw) != (13 if external else 14):
        raise ValueError("大明杠须为 13 张状态，自摸后暗杠或加杠须为 14 张状态")
    if not external and drawn is not None and drawn not in hand:
        raise ValueError("声明的摸牌不在当前手牌内")
    if Shanten.calculate_shanten(counts(hand+([discard] if external else []))) == -1:
        return dict(action="check_win_first", reason="verify_yaku_and_furiten")
    if state["remaining_tiles"] is None:
        return dict(action="pass", reason="need_remaining_tiles")
    if state["remaining_tiles"]<=0:
        return dict(action="pass", reason="last_tile")
    if not external and not drawn:
        return dict(action="pass", reason="need_confirmed_draw")
    if external and me["riichi"]:
        return dict(action="pass", reason="riichi_locked")
    board = state["seats"]
    kans = {k:sum(len(t)==4 for _,t,_ in groups([m["tiles"] for m in s["melds"]],4))
            for k,s in board.items()}
    total = max(sum(kans.values()),len(state["dora_indicators"])-1)
    if total>=4 or (total==3 and kans["me"]!=3):
        return dict(action="pass", reason="kan_limit_or_abort")
    others = [s for k,s in board.items() if k!="me"]
    scores = state["scores"]
    if state.get("last") and scores and scores[0]>max(scores[1:]):
        return dict(action="pass", reason="protect_last_lead")
    if any(s["riichi"] for s in others):
        return dict(action="pass", reason="opponent_riichi")
    candidates = []
    if external:
        if shape[INDEX[discard]]==3:
            candidates.append(("daiminkan",INDEX[discard],None))
    else:
        candidates.extend(("ankan",i,None) for i,n in enumerate(shape) if n==4)
        if not me["riichi"]:
            for pos,g in enumerate(raw):
                i = INDEX[g[0]]
                if len(g)==3 and all(INDEX[t]==i for t in g) and shape[i]:
                    candidates.append(("kakan",i,pos))
    if not candidates:
        return dict(action="pass",reason="no_matching_set")
    before = Shanten.calculate_shanten(shape)
    best = None
    reason = "preserve_shape"
    for kind,i,pos in candidates:
        take = [t for t in hand if INDEX[t]==i]
        rest = shape.copy()
        rest[i] -= len(take)
        if me["riichi"] and (kind!="ankan" or INDEX[drawn]!=i or not unchanged_riichi(shape,i,rest)):
            reason = "riichi_wait_or_partition_change"
            continue
        sh = Shanten.calculate_shanten(rest)
        if sh>before or sh>(2 if kind=="ankan" else 1):
            continue
        fixed = list(fixed_faces(raw))
        if pos is None:
            fixed.append((i,)*4)
        else:
            fixed[pos] = (i,)*4
        fixed = tuple(fixed)
        opened = kind!="ankan" or any(not m["tiles"].startswith("ankan:") for m in me["melds"])
        if opened:
            if sh:
                routes = directions(rest, fixed, values, sh)
            else:
                live, _, legal = win_outs(rest,fixed,values,known,{INDEX[t] for t in me["river"]})
                routes = sorted({r for v in legal.values() for r in v["routes"]}) if live else []
            if not routes:
                reason = "no_open_yaku_route"
                continue
        elif sh==0 and not any(known[j]<4 for j in tenpai_waits(rest)):
            reason = "dead_wait"
            continue
        if kind=="daiminkan" and (not raw and (i not in values or sh>0)):
            reason = "keep_closed"
            continue
        if kind!="ankan" and any(len(s["melds"])>=2 for s in others):
            reason = "open_pressure"
            continue
        key = sh, kind!="ankan", i
        if best is None or key<best[0]:
            best = key, dict(action=kind, tile=discard or take[0], consume=take,
                             shanten_before_rinshan=sh, next_step="await_rinshan",
                             indicator_timing="immediate" if kind=="ankan" else "after_discard_or_before_next_kan",
                             robbing_risk="kokushi_only" if kind=="ankan" else
                             "chankan" if kind=="kakan" else "ron_precedes_call")
    return best[1] if best else dict(action="pass",reason=reason)

"""Bounded pon/chi choices. Uses only the caller's tiles and visible information."""
from mahjong.shanten import Shanten
from calculator import INDEX, counts, groups
from round_strategy import dora, simple


def value_tiles(seat, wind):
    return {31, 32, 33} | {INDEX[x] for x in (seat, wind) if x}


def offers(hand, fixed, tile, can_chi, values, *, extended=False):
    """Return eligible melds and required discards, respecting same-tile and suji kuikae."""
    if len(fixed) >= 4:
        return
    face = INDEX[tile]
    by_face = {}
    for t in hand:
        by_face.setdefault(INDEX[t], []).append(t)
    has_value = any(INDEX[group[0]] in values for group in fixed)
    all_simple = all(simple(INDEX[t]) for group in fixed for t in group)
    options = []
    if len(by_face.get(face, [])) >= 2:
        options.append(("pon", [face, face], {face}))
    if can_chi and face < 27:
        for start in range(max(face - 2, face // 9 * 9), min(face, face // 9 * 9 + 6) + 1):
            needed = [i for i in range(start, start+3) if i != face]
            if all(i in by_face for i in needed):
                forbidden = {face}
                if face == start and start % 9 < 6:
                    forbidden.add(start+3)
                if face == start+2 and start % 9 > 0:
                    forbidden.add(start-1)
                options.append(("chi", needed, forbidden))
    for kind, needed, forbidden in options:
        secured = has_value or (kind == "pon" and face in values)
        if not extended and not secured and not (all_simple and all(simple(i) for i in needed+[face])):
            continue
        remaining = hand.copy()
        take = []
        for i in needed:
            chosen = min(t for t in remaining if INDEX[t] == i)
            remaining.remove(chosen)
            take.append(chosen)
        ends = [] if secured or extended else [t for t in remaining if not simple(INDEX[t])]
        if len(ends) > 1:
            continue
        legal = [t for t in dict.fromkeys(remaining) if INDEX[t] not in forbidden and
                 (not ends or t in ends)]
        if legal:
            yield kind, take, remaining, legal, secured


def recommend(hand, fixed, tile, can_chi, values, before, pressure, profile, bonus, *,
              known, bonuses, river, safe):
    """Only open for real progress along a yakuhai or all-simples route."""
    if before <= 0 or len(fixed) == 4:
        return None
    best = None
    discarded = {INDEX[t] for t in river}
    for kind, take, after, legal, secured in offers(hand, fixed, tile, can_chi, values):
        shape = counts(after)
        for discard in legal:
            face = INDEX[discard]
            shape[face] -= 1
            sh = Shanten.calculate_shanten(shape)
            shape[face] += 1
            if sh >= before:
                continue
            if profile == "guarded" and pressure and (sh > 0 or face not in safe):
                continue
            if not fixed and pressure and sh > 0:
                continue
            if not fixed and profile != "wide" and not (secured or sh == 0 or bonus >= 2):
                continue
            if best and sh > best[0][0]:
                continue
            shape[face] -= 1
            # Don't count terminal completions as a win for an open all-simples route.
            live = 0
            furiten = False
            for i,n in enumerate(known):
                if shape[i]==4 or (n>=4 and sh>0):
                    continue
                shape[i] += 1
                improved = Shanten.calculate_shanten(shape) < sh
                shape[i] -= 1
                if improved:
                    if sh==0 and (i in discarded or i==face):
                        furiten = True
                    if secured or simple(i):
                        live += 4-n
            shape[face] += 1
            if live <= 0:
                continue
            lost = bonuses.count(face) + int(discard.startswith("0"))
            risk_cost = 3 if pressure and face not in safe else 0
            key = (sh, (0.25 if furiten else 1)*-live + 2*lost + risk_cost,
                   lost, not secured, face)
            if best is None or key < best[0]:
                best = key, dict(action=kind, consume=take, discard=discard, shanten=sh,
                                 yaku_route="yakuhai" if secured else "tanyao",
                                 route_ukeire=live, own_discard_wait=furiten)
    return best[1] if best else None


def visible_call(state, known, source, tile, profile="guarded"):
    """Same caller policy in the simulator and the MCP. Only public data crosses this boundary."""
    me = state["seats"]["me"]
    hand = me["hand"]
    fixed = [group for _,group,_ in groups([m["tiles"] for m in me["melds"]], 4)]
    before = Shanten.calculate_shanten(counts(hand))
    values = value_tiles(state["seat"], state["round_wind"])
    bonuses = [dora(INDEX[t],4) for t in state["dora_indicators"]]
    threat_sets = [{INDEX[t] for t in s["river"] + s.get("passed", [])}
                   for k,s in state["seats"].items() if k != "me" and s["riichi"]]
    safe = set.intersection(*threat_sets) if threat_sets else set()
    return recommend(hand, fixed, tile, source=="left", values, before, bool(threat_sets), profile,
                     sum(INDEX[t] in bonuses or t.startswith("0") for t in hand),
                     known=known, bonuses=bonuses, river=me["river"], safe=safe)

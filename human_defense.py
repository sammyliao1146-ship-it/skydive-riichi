"""Four-player public discard risk. No reading of opponent hands or sampled walls."""
from functools import lru_cache
import json
from math import exp
from pathlib import Path

from calculator import INDEX, counts, groups
from round_strategy import dora, simple

MODEL = Path(__file__).with_name("human_loss.json")
OTHERS = ("left", "opposite", "right")
FEATURES = """
turn river_size riichi sets open dealer yakuhai simple_sets triplets kans exposed_dora
flush_strength in_flush off_flush own_suit_sets wait_honor value_honor edge
unseen public dora red near_dora dora_count suji partial wall outside
neighbors min_neighbors no_sequence tanki_available tanki_suji last_draw
""".split()


def flush_read(river, fixed):
    """Return a possible flush suit and evidence tier. A lone honor call needs a clear river."""
    if not any(opened for _, _, opened in fixed):
        return None, 0
    suits = [g[0][1] for _, g, _ in fixed if g[0][1] != "z"]
    if len(set(suits)) > 1:
        return None, 0
    early = [t[1] for t in river[:6] if t[1] != "z"]
    if not suits:
        # Honor-only calls do not by themselves identify a suit. Allow a late discard
        # in the missing suit once both other suits have been cut repeatedly.
        first = [t[1] for t in river[:5]]
        if len(first) < 5 or "z" in first or len(set(first)) != 2 or any(first.count(s) < 2 for s in first):
            return None, 0
        suit = next(s for s in "mps" if s not in first)
    else:
        suit = suits[0]
        outside = len(early) - early.count(suit)
        if len(suits) == 1 and (outside < 4 or early.count(suit) > 1):
            return None, 0
        if len(suits) >= 2 and (outside < 2 or early.count(suit) > 1):
            return None, 0
    hits = sum(t[1] == suit for t in river)
    if hits > max(2, len(river) // 4):
        return None, 0
    return suit, 2 if len(fixed) >= 2 and early.count(suit) == 0 else 1


def opponent(state, who, bonuses):
    enemy = state["seats"][who]
    fixed = groups([m["tiles"] for m in enemy["melds"]], 4)
    river = enemy["river"]
    suit, strength = flush_read(river, fixed)
    seat = INDEX.get(state.get("seat"))
    wind = 27 + (seat - 27 - 1 - OTHERS.index(who)) % 4 if seat is not None else None
    prevailing = INDEX.get(state.get("round_wind"))
    exposed = [t for _, g, _ in fixed for t in g]
    pons = [INDEX[g[0]] for _, g, _ in fixed if INDEX[g[0]] == INDEX[g[1]]]
    value = sum((i >= 31) + (i == wind) + (i == prevailing) for i in pons)
    open_count = sum(o for _, _, o in fixed)
    bonus = sum(bonuses.count(INDEX[t]) + t.startswith("0") for t in exposed)
    rem = state.get("remaining_tiles")
    public = dict(riichi=enemy["riichi"], sets=len(fixed), opened=open_count,
                  dealer=wind == 27 if wind is not None else None, exposed_dora=bonus,
                  yakuhai=value, flush_suit=suit, flush_strength=strength,
                  tanki_alert=len(fixed) >= 3)
    # A river-length proxy must never flag the final draw when remaining is unknown.
    common = (70-rem if rem is not None else min(69, 4*len(river)), len(river),
              enemy["riichi"], len(fixed), open_count, wind == 27, value,
              bool(fixed) and all(simple(INDEX[t]) for t in exposed),
              len(pons), sum(len(g) == 4 for _, g, _ in fixed), bonus, strength)
    return public, common, [g[0][1] for _, g, _ in fixed], (wind, prevailing)


def loss_features(view, tile, signal, known, held, bonuses):
    info, common, suits, winds = view
    i = INDEX[tile]
    honor = i >= 27
    edge = -1 if honor else min(i % 9, 8 - i % 9)
    flush = info["flush_suit"]
    suited = flush == tile[1]
    near = not honor and any(j // 9 == i // 9 and abs(i-j) == 1 for j in bonuses)
    remaining = 4-known[i]
    # Availability of adjacent and gapped waits, independent of single/pair waits.
    pairs = [] if honor else [
        min(4-known[i+a], 4-known[i+b]) for a,b in ((-2,-1),(-1,1),(1,2))
        if i % 9+a >= 0 and i % 9+b < 9]
    single = info["tanki_alert"] and remaining > 0
    return common + (
        suited, bool(flush and not suited and not honor), suits.count(tile[1]),
        honor, (i >= 31 or i in winds), edge, remaining, known[i]-held[i],
        bonuses.count(i), tile.startswith("0"), near, len(bonuses),
        "suji" in signal and not signal.startswith("partial"), signal.startswith("partial"),
        "wall" in signal, signal == "early_outside", sum(pairs), min(pairs, default=0),
        not any(pairs), single, single and "suji" in signal, common[0] == 70)


@lru_cache(maxsize=1)
def model():
    params = json.loads(MODEL.read_text())
    if params["features"] != FEATURES or params["format"] != "ron-loss-v1":
        raise ValueError("放铳风险模型版本或特征不匹配")
    return params


def predict(row, params):
    def raw(fit):
        total = fit["bias"]
        for tree in fit["trees"]:
            node = tree[0]
            while len(node) > 1:
                col, threshold, left, right = node
                node = tree[left if row[col] <= threshold else right]
            total += node[0]
        return total
    return 1 / (1 + exp(-raw(params["hit"]))), exp(raw(params["points"]))


def assess(state, known, danger):
    """Estimate immediate ron payments per opponent. The expectation adds even for double ron."""
    params = model()
    bonuses = [dora(INDEX[t], 4) for t in state["dora_indicators"]]
    held = counts(state["seats"]["me"]["hand"])
    views = {k: opponent(state, k, bonuses) for k in OTHERS}
    profiles = {k: view[0] for k, view in views.items()}
    by_tile = {}
    for tile, marks in danger.items():
        remaining = 4-known[INDEX[tile]]
        seats = {}
        for k, view in views.items():
            info = profiles[k]
            blocked = marks[k] == "genbutsu" or (info["sets"] == 4 and not remaining)
            if blocked:
                p, points = 0., 0.
            else:
                row = loss_features(view, tile, marks[k], known, held, bonuses)
                p, points = predict(row, params)
            seats[k] = dict(ron_probability=round(p, 6), points_if_ron=round(points),
                            expected_loss=round(p*points, 2),
                            tanki_alert=not blocked and info["tanki_alert"] and remaining > 0,
                            in_flush=tile[1] == info["flush_suit"])
        by_tile[tile] = dict(expected_loss=round(sum(s["expected_loss"] for s in seats.values()), 2),
                             by_seat=seats)
    return dict(model=params["format"], opponents=profiles, by_tile=by_tile)


def adjust(state, known, result):
    """Keep loss estimates distinct from placement utility and shape concessions."""
    rows = result["candidates"]
    first = rows[0]
    current = first["discard"]
    decision = result["decision"]
    defense = assess(state, known, result["risk_by_tile"])
    result["defense"] = defense
    profiles = defense["opponents"]
    costs = defense["by_tile"]
    original = result["threats"]
    flushes = [k for k, v in profiles.items() if v["flush_suit"]]
    result["threats"] = list(dict.fromkeys(original + flushes))
    scores = state.get("scores")
    lead = decision["lead"]
    leading = lead is not None and lead > 0
    last = state.get("last", False)
    protect = leading and (lead >= 4000 or result["late"] or last)
    defend = decision["reason"] == "fold"
    distance = first["shanten"]

    # The raw price is a mean over recorded ron payments. A direct hit to the
    # pursuer also closes our lead by the same amount on their side.
    def price(tile):
        total = 0
        for j, k in enumerate(OTHERS, 1):
            item = costs[tile]["by_seat"][k]
            loss = item["expected_loss"]
            if item["tanki_alert"]:
                # Suji blocks two-sided waits only. Price the uncertainty of a
                # single wait higher when several other copies are unaccounted for.
                left = 4-known[INDEX[tile]]
                suji = "suji" in result["risk_by_tile"][tile][k]
                loss *= 1 + (.09 if suji else .04)*left
            if item["in_flush"]:
                loss *= 1.2
            if leading and scores[0]-scores[j] <= 2*item["points_if_ron"]:
                loss *= 1.35 if last else 1.15
            total += loss
        return total * (1.6 if protect else 1.15 if leading else 1.)

    for row in rows:
        row["expected_loss"] = costs[row["discard"]]["expected_loss"]
    defense.update(protect_lead=protect, before=current, changed=False)
    decision["expected_loss"] = first["expected_loss"]
    pressure = price(current)
    # Ordinary development keeps the imitation choice when the possible gain
    # from switching is too small. Preserve a valuable ready hand.
    if not defend and pressure < (150 if distance == 1 else 105):
        return
    if not defend and distance == 0 and not (
            protect and first["ukeire"] <= 3 and result["dora_in_hand"] <= 1 and pressure > 850):
        return
    if not original and not flushes and not (leading or result["late"]):
        return

    protected = [k for k in original if result["risk_by_tile"][current][k] == "genbutsu"]
    bonuses = [dora(INDEX[t], 4) for t in state["dora_indicators"]]

    def lost(tile):
        return bonuses.count(INDEX[tile]) + tile.startswith("0")

    def routes_after(row):
        from yaku_paths import context, directions, fixed_faces
        me, raw, values = context(state)
        rest = counts(me["hand"])
        rest[INDEX[row["discard"]]] -= 1
        return directions(rest, fixed_faces(raw), values, row["shanten"])

    # Prices in points for one immediate discard. Prefer the original recommendation
    # on close comparisons, avoid changing a tenpai wait or forcing an open no-yaku hand.
    best, best_cost = first, pressure
    for c in rows[1:]:
        tile = c["discard"]
        if any(result["risk_by_tile"][tile][k] != "genbutsu" for k in protected):
            continue
        back = c["shanten"] - distance
        fewer = max(0, first["ukeire"] - c["ukeire"]) if back == 0 else 0
        if defend:
            penalty = 20 + 45*max(0, back) + 3*fewer
        elif back or distance == 0:
            if back <= 0 or not protect or pressure < (850 if not distance else 460):
                continue
            penalty = (630 if not distance else 315) + 60*(back-1)
        else:
            if not c["ukeire"] and first["ukeire"]:
                continue
            if "yaku_route" in decision and decision["yaku_route"] not in routes_after(c):
                continue
            penalty = (95 + 32*fewer if distance == 1 else 65 + 13*fewer)
            penalty += 100*max(0, lost(tile)-lost(current))
        cost = price(tile) + penalty
        if cost < best_cost and c["expected_loss"] < first["expected_loss"]:
            best, best_cost = c, cost
    if best is first:
        return

    rows.insert(0, rows.pop(rows.index(best)))
    tile = best["discard"]
    defense.update(changed=True, saved_estimate=round(first["expected_loss"]-best["expected_loss"], 2))
    if defend or best["shanten"] > distance or (protect and distance >= 2):
        decision["reason"] = "fold"
        result["strategy"] = "defense"
        for key in ("yaku_route", "routes", "warning"):
            decision.pop(key, None)
    elif "yaku_route" in decision:
        decision["routes"] = routes_after(best)
    decision.update(selected_ukeire=best["ukeire"], expected_loss=best["expected_loss"])
    info = result["human_model"]
    info.update(reason="expected_loss", changed=tile != info["baseline"])

"""Frozen candidate orderings for reproducing offline trials only."""
from calculator import INDEX, counts
from mahjong.shanten import Shanten
from meld_advice import offers
from round_strategy import discarded_waits, order_candidates
from functools import partial

v2_order = partial(order_candidates, value=False, guard=False)


def legacy_order(state, result, threats, danger, costs, bonuses, hand, own_river):
    shanten = result["shanten"]
    fold = shanten >= 2 or (
        shanten == 1 and (result["late"] or result["rank"] == 1) and result["dora_in_hand"] < 2)
    result["strategy"] = "defense" if threats and fold else "efficiency"

    def key(c):
        tile = c["discard"]
        unsafe = sum(danger[tile][k] != "genbutsu" for k in (threats or danger[tile]))
        lost = bonuses.count(INDEX[tile]) + int(tile.startswith("0"))
        speed = (c["shanten"], -c["ukeire"], lost)
        safety = (unsafe, costs[tile])
        return (safety + speed if result["strategy"] == "defense" else speed + safety) + (INDEX[tile],)

    result["candidates"].sort(key=key)


def hybrid_order(state, result, threats, danger, costs, bonuses, hand, own_river, variant):
    choices = result["candidates"]
    shanten = min(c["shanten"] for c in choices)
    scores = state["scores"]
    lead = scores[0] - max(scores[1:]) if scores else None
    protect = lead is not None and lead >= 8000
    need = 12 + 4 * (result["late"] or protect)
    best_draws = max(c["ukeire"] for c in choices if c["shanten"] == shanten)
    high_value = result["dora_in_hand"] >= 2
    allow_push = shanten == 1 and len(threats) == 1 and (
        high_value or (best_draws >= need and not protect))
    if allow_push and variant in ("guard", "flex", "value"):
        allow_push = any(
            c["shanten"] == 1 and c["ukeire"] >= 6 and
            danger[c["discard"]][threats[0]] in ("genbutsu","suji","wall","suji+wall","visible_honor")
            for c in choices)
    fold = threats and shanten > 0 and not allow_push
    mode = "defense" if fold else "efficiency"

    def key(c):
        tile = c["discard"]
        i = INDEX[tile]
        lost = bonuses.count(i) + int(tile.startswith("0"))
        unsafe = sum(danger[tile][k] != "genbutsu" for k in (threats or danger[tile]))
        risk_tier = sum(0 if danger[tile][k] == "genbutsu" else
                        3 if danger[tile][k] == "unknown" else
                        2 if danger[tile][k].startswith(("early", "partial")) else 1
                        for k in threats)
        speed = (c["shanten"], -c["ukeire"], lost)
        if fold:
            return (unsafe, risk_tier, *speed, costs[tile], i)
        if allow_push:
            # Take a minor loss in speed to discard safer tiles while keeping tenpai potential.
            return (c["shanten"], risk_tier > 1, 4 * risk_tier + 2 * lost - c["ukeire"], unsafe, costs[tile], i)
        draws = c["ukeire"]
        if c["shanten"] == 0:
            after = hand.copy()
            after.remove(tile)
            if discarded_waits(after, own_river + [tile], state["players"]):
                draws *= 0.25
        if variant in ("flex", "value"):
            # Keep flexible middle tiles when immediate tile counts are close.
            center = 0 if i >= 27 else min(3, i % 9, 8 - i % 9)
            cost = (0.55 * center if shanten else 0) + (3 if variant == "value" else 1) * lost
        else:
            cost = 0
        return (c["shanten"], cost - draws, lost, unsafe, costs[tile], i)

    choices.sort(key=key)
    result["strategy"] = mode
    result["decision"] = dict(best_ukeire=best_draws, lead=lead,
                              reason="fold" if fold else "push" if threats else "develop")


def automatic_order(state, result, threats, danger, costs, bonuses, hand, own_river, variant):
    """Rank legal shape candidates using only known discards, hand and score context."""
    choices = result["candidates"]
    distance = min(c["shanten"] for c in choices)
    best_draws = max(c["ukeire"] for c in choices if c["shanten"] == distance)
    scores = state["scores"]
    lead = scores[0] - max(scores[1:]) if scores else 0
    left = state["remaining_tiles"]
    late = left is not None and left <= 18
    value = result["dora_in_hand"]
    pressure = len(threats)
    protect = lead >= 8000
    # Only commit to a push when the hand is close and has live improvements.
    need = 8 + 4 * (pressure > 1) + 4 * late + 4 * protect - 2 * min(value, 2)
    push = distance == 0 or (distance == 1 and best_draws >= need)
    mode = "defense" if pressure and not push else "efficiency"
    if variant == "shape":
        old_fold = distance >= 2 or (distance == 1 and (late or result["rank"] == 1) and value < 2)
        mode = "defense" if pressure and old_fold else "efficiency"

    def key(c):
        tile = c["discard"]
        i = INDEX[tile]
        lost = bonuses.count(i) + int(tile.startswith("0"))
        unsafe = sum(danger[tile][k] != "genbutsu" for k in (threats or danger[tile]))
        safety = (unsafe, costs[tile])
        speed = (c["shanten"], -c["ukeire"], lost)
        if variant == "push":
            return (safety + speed if mode == "defense" else speed + safety) + (i,)
        if mode == "defense":
            # Among equally safe choices against the actual threats, preserve progress.
            risk_tier = sum(0 if danger[tile][k] == "genbutsu" else
                            3 if danger[tile][k] == "unknown" else
                            2 if danger[tile][k].startswith(("early", "partial")) else 1
                            for k in threats)
            return (unsafe, risk_tier, *speed, costs[tile], i)

        draws = c["ukeire"]
        if c["shanten"] == 0:
            after = hand.copy()
            after.remove(tile)
            furiten = bool(discarded_waits(after, own_river + [tile], state["players"]))
            # Ron is unavailable on *all* waits in furiten. Prefer live, clean waits.
            draws *= 0.25 if furiten else 1
        # Only give up a few draws for value or safer one-away play.
        penalty = (1 if c["shanten"] == 0 else 2) * lost
        if pressure and distance == 1:
            penalty += min(2, unsafe) * 3
        return (c["shanten"], penalty - draws, lost, *safety, i)

    choices.sort(key=key)
    result["strategy"] = mode
    result["decision"] = dict(best_ukeire=best_draws, lead=lead if scores else None,
                              reason="fold" if mode == "defense" else
                                     "push" if pressure else "develop")




def trial_call(hand, fixed, tile, can_chi, values, before, pressure, profile, last, lead, bonus):
    """Original inexpensive call heuristics used only by offline opponents and ablations."""
    if before <= 0 or len(fixed) == 4:
        return None
    best = None
    for kind, take, after, legal, secured in offers(hand, fixed, tile, can_chi, values):
        shape = counts(after)
        for discard in legal:
            face = INDEX[discard]
            shape[face] -= 1
            sh = Shanten.calculate_shanten(shape)
            shape[face] += 1
            if sh >= before:
                continue
            if profile != "speed" and not fixed:
                if pressure and sh > 0:
                    continue
                if profile == "selective" and not (secured or sh == 0 or bonus >= 2):
                    continue
                if profile == "finish" and not (last and lead is not None and lead > 0):
                    if (not secured or sh > 1) and (sh > 0 or bonus == 0):
                        continue
            center = min(3, face%9, 8-face%9) if face < 27 else 0
            connected = sum(shape[j] for j in range(max(face-2,face//9*9),
                            min(face+3,face//9*9+9))) if face < 27 else shape[face]
            key = (sh, not secured, discard.startswith("0"), connected, center, face)
            if best is None or key < best[0]:
                best = key, dict(action=kind, consume=take, discard=discard, shanten=sh,
                                 yaku_route="yakuhai" if secured else "tanyao")
    return best[1] if best else None

"""Paired local four-player closed-hand experiments against efficiency bots."""

import argparse
import json
import math
import random
import statistics

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache, partial
from pathlib import Path

from mahjong.constants import AKA_DORAS
from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules
from mahjong.shanten import Shanten

from calculator import FACES, counts
from round_strategy import evaluate
import trial_orders

NAMES = ("me", "right", "opposite", "left")
LABELS = tuple("0" + FACES[t // 4][1] if t in AKA_DORAS else FACES[t // 4] for t in range(136))


def labels(tiles):
    return [LABELS[t] for t in tiles]


def waiting(hand):
    shape = counts(labels(hand))
    if Shanten.calculate_shanten(shape) != 0:
        return set()
    waits = set()
    for i in range(34):
        if shape[i] == 4:
            continue
        shape[i] += 1
        if Shanten.calculate_shanten(shape) == -1:
            waits.add(i)
        shape[i] -= 1
    return waits


def random_cut(hand, rng):
    # Randomized prehistory only. Choose uniformly among minimum-shanten cuts.
    shape = counts(labels(hand))
    values = []
    for tile in hand:
        i = tile // 4
        shape[i] -= 1
        values.append(Shanten.calculate_shanten(shape))
        shape[i] += 1
    return rng.choice([t for t, v in zip(hand, values) if v == min(values)])


@lru_cache(maxsize=256)
def policy(hand, rivers, ready, indicator, remaining, strategy):
    # Only the player's hand and public information cross this boundary.
    board = {name: dict(hand=list(hand) if j == 0 else [], river=list(rivers[j]),
                        riichi=ready[j], melds=[]) for j, name in enumerate(NAMES)}
    scores = [25000 - 1000 * declared for declared in ready]
    state = dict(players=4, seats=board, remaining_tiles=remaining, dora_indicators=[indicator],
                 scores=scores, strategy=strategy, seat=None, round_wind=None)
    known = counts([*hand, indicator] + [t for row in rivers for t in row])
    if strategy in ("auto", "efficiency", "defense"):
        a = evaluate(state, known, set())
    else:
        if strategy == "v2":
            order = trial_orders.v2_order
        elif strategy == "legacy":
            order = trial_orders.legacy_order
        elif strategy in ("guard", "flex", "value", "tempo"):
            order = partial(trial_orders.hybrid_order, variant=strategy)
        elif strategy in ("push", "shape", "balanced"):
            order = partial(trial_orders.automatic_order, variant=strategy)
        else:
            raise ValueError(strategy)
        state["strategy"] = "auto"
        a = evaluate(state, known, set(), auto_order=order)
    return a["recommended_discard"], a["strategy"]


def settle(hands, ready, points, turn, dealer, tile, winner, wall, wind):
    tsumo = winner == turn
    declared = ready[winner]
    config = HandConfig(
        player_wind=27 + (winner - dealer) % 4, round_wind=wind,
        is_riichi=bool(declared), is_tsumo=tsumo,
        kyoutaku_number=sum(map(bool, ready)), options=OptionalRules(has_aka_dora=True))
    value = HandCalculator.estimate_hand_value(
        hands[winner] + [tile], tile, config=config,
        dora_indicators=[wall[122]], ura_dora_indicators=[wall[123]] if declared else [])
    if value.error == "no_yaku":
        return None
    if value.error:
        raise ValueError(value.error)
    cost = value.cost
    if tsumo:
        for i in range(4):
            if i != winner:
                points[i] -= cost["main"] if i == dealer or winner == dealer else cost["additional"]
    else:
        points[turn] -= cost["main"]
    points[winner] += cost["total"]
    assert sum(points) == 0, (points, cost)
    return dict(outcome="tsumo" if tsumo else "ron", winner=winner,
                deal_in=None if tsumo else turn, points=points[0])


def play(seed, prefix, strategy):
    rng = random.Random(seed)
    wall = list(range(136))
    rng.shuffle(wall)
    dealer = rng.randrange(4)
    wind = rng.choice((27, 28))
    hands = [wall[i*13:i*13+13] for i in range(4)]
    rivers = [[] for _ in range(4)]
    ready = [False] * 4
    points = [0] * 4
    waits = [waiting(h) for h in hands]
    decisions = []
    snapshot = None

    def finish(result):
        if snapshot is None:
            return None  # Ended during randomized prehistory. No test decision yet.
        return dict(**result, actions=decisions, snapshot=snapshot)

    for step, tile in enumerate(wall[52:122]):
        turn = (dealer + step) % 4
        remaining = 69 - step
        if step == prefix * 4:
            if ready[0]:
                return None  # Policy already locked before the comparison.
            snapshot = dict(hand=labels(hands[0]), rivers=[labels(row) for row in rivers],
                            dealer=dealer, wind=wind, dora=LABELS[wall[122]], ready=ready[:])
        if tile // 4 in waits[turn]:
            result = settle(hands, ready, points, turn, dealer, tile, turn, wall, wind)
            assert result is not None
            return finish(result)
        hand = hands[turn]
        hand.append(tile)
        if ready[turn]:
            cut = tile
        elif step < prefix * 4:
            cut = random_cut(hand, rng)
        else:
            order = [(turn + i) % 4 for i in range(4)]
            mode = strategy if turn == 0 else "efficiency"
            name, active = policy(tuple(labels(hand)), tuple(tuple(labels(rivers[i])) for i in order),
                                  tuple(ready[i] for i in order), LABELS[wall[122]], remaining, mode)
            cut = next(t for t in hand if LABELS[t] == name)
            if turn == 0:
                decisions.append((step, name, active))
        hand.remove(cut)
        rivers[turn].append(cut)
        for offset in range(1, 4):
            other = (turn + offset) % 4
            if cut // 4 not in waits[other]:
                continue
            if any(t // 4 in waits[other] for t in rivers[other]):
                continue
            result = settle(hands, ready, points, turn, dealer, cut, other, wall, wind)
            if result:
                return finish(result)
        if not ready[turn]:
            waits[turn] = waiting(hand)
            if waits[turn] and remaining >= 4:
                ready[turn] = True
                points[turn] -= 1000

    tenpai = sum(bool(w) for w in waits)
    if 0 < tenpai < 4:
        for i in range(4):
            points[i] += 3000 // tenpai if waits[i] else -3000 // (4-tenpai)
    assert sum(points) == -1000 * sum(ready)
    return finish(dict(outcome="draw", winner=None, deal_in=None, points=points[0]))


def pair(args, strategy='auto'):
    base, index, mid = args
    prefix = random.Random(base+index).randint(3, 8) if mid else 0
    seed = base + 1000 * index + int(mid) * 100000000
    skips = 0
    while True:
        policy.cache_clear()
        auto = play(seed, prefix, strategy)
        if auto is not None:
            break
        skips += 1
        seed += 1
    plain = play(seed, prefix, "efficiency")
    snapshot = auto.pop("snapshot")
    assert snapshot == plain.pop("snapshot")
    if auto["actions"] == plain["actions"]:
        assert auto == plain
    return dict(seed=seed, prefix=prefix, skips=skips, initial=snapshot, auto=auto, efficiency=plain)


def ci(delta):
    mean = statistics.mean(delta)
    err = 1.96 * statistics.stdev(delta) / math.sqrt(len(delta))
    return [round(v, 3) for v in (mean, mean - err, mean + err)]


def summarize(rows):
    result = dict(n=len(rows), skipped=sum(r["skips"] for r in rows),
                  different_cuts=sum([x[:2] for x in r["auto"]["actions"]] !=
                                     [x[:2] for x in r["efficiency"]["actions"]] for r in rows),
                  prefixes=dict(Counter(r["prefix"] for r in rows)))
    for k in ("auto", "efficiency"):
        group = [r[k] for r in rows]
        wins = [x for x in group if x["winner"] == 0]
        result[k] = dict(wins=len(wins), tsumo=sum(x["outcome"]=="tsumo" for x in wins),
                         ron=sum(x["outcome"]=="ron" for x in wins),
                         deal_ins=sum(x["deal_in"] == 0 for x in group),
                         draws=sum(x["winner"] is None for x in group),
                         mean_points=statistics.mean(x["points"] for x in group))
    for name, fn in (("win_pp",lambda x: 100*(x["winner"]==0)),
                     ("deal_in_pp",lambda x: 100*(x["deal_in"]==0)),
                     ("points", lambda x:x["points"])):
        result["paired_"+name+"_mean_low_high"] = ci([fn(r["auto"])-fn(r["efficiency"]) for r in rows])
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--legacy", action="store_true", help="Reproduce the pre-iteration auto policy")
    cli.add_argument("--n", type=int, default=1000)
    cli.add_argument("--seed", type=int, default=264031)
    cli.add_argument("--workers", type=int, default=8)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    groups = [[], []]
    jobs = [(args.seed, i, mid) for i in range(args.n) for mid in (0,1)]
    with (args.out/"trials.jsonl").open("w") as log, ProcessPoolExecutor(args.workers) as pool:
        for i, row in enumerate(pool.map(partial(pair, strategy="legacy" if args.legacy else "auto"), jobs, chunksize=2)):
            groups[i % 2].append(row)
            print(json.dumps(row, separators=(",",":")), file=log)
            if (i+1) % 100 == 0:
                log.flush()
                print(i+1, "pairs", flush=True)
    report = dict(seed=args.seed, full=summarize(groups[0]), mid=summarize(groups[1]),
                  pooled=summarize(groups[0]+groups[1]))
    print(json.dumps(report, indent=2))
    (args.out/"summary.json").write_text(json.dumps(report, indent=2)+"\n")

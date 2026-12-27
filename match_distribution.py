"""Four-player ranked-match simulations. Seats 0..3 are initial East through North."""
import argparse
import json
import math
import random
import statistics
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules

import round_strategy
from calculator import counts
from ranking_shapes import ClosedHandTable
from simulate import LABELS, labels, waiting
from trial_orders import v2_order

OPTIONS = OptionalRules(has_aka_dora=True, has_double_yakuman=True, has_open_tanyao=True)
NAMES = ("me", "left", "opposite", "right")


def configure(table):
    if table:
        round_strategy.analyze = ClosedHandTable(table)


def standings(scores):
    return sorted(range(4), key=lambda i: (-scores[i], i))


@dataclass
class Match:
    length: int
    scores: list = field(default_factory=lambda: [25000] * 4)
    round_index: int = 0
    honba: int = 0
    pot: int = 0

    @property
    def dealer(self):
        return self.round_index % 4

    def advance(self, repeat, draw, abort=False):
        """Apply match-end tests before awarding any unclaimed riichi sticks."""
        assert sum(self.scores) + self.pot * 1000 == 100000
        leader = standings(self.scores)[0]
        reached = self.scores[leader] >= 30000
        last = self.round_index >= self.length - 1
        reason = None
        if min(self.scores) < 0:
            reason = "bust"
        elif last and not abort:
            if repeat and reached and leader == self.dealer:
                reason = "dealer_stop"
            elif not repeat and reached:
                reason = "target"
            elif not repeat and self.round_index == self.length + 3:
                reason = "extension_limit"
        if reason:
            self.scores[leader] += self.pot * 1000
            self.pot = 0
            return reason
        if not repeat:
            self.round_index += 1
        self.honba = self.honba + 1 if repeat or draw else 0
        return None


def choose(match, hero, turn, hands, rivers, ready, indicator, remaining):
    order = [(turn - j) % 4 for j in range(4)]
    board = {name: dict(hand=labels(hands[turn]) if j == 0 else [],
                        river=labels(rivers[i]), riichi=ready[i] >= 0, melds=[])
             for j, (name, i) in enumerate(zip(NAMES, order))}
    state = dict(players=4, seats=board, remaining_tiles=remaining,
                 scores=[match.scores[i] for i in order],
                 strategy="auto" if turn == hero else "efficiency",
                 dora_indicators=[LABELS[indicator]],
                 seat=f"{(turn-match.dealer)%4+1}z", round_wind=f"{match.round_index//4+1}z")
    known = counts(board["me"]["hand"] + [LABELS[indicator]] +
                   [tile for seat in board.values() for tile in seat["river"]])
    choice = round_strategy.evaluate(state, known, set(), auto_order=v2_order)["recommended_discard"]
    return next(t for t in hands[turn] if LABELS[t] == choice)


def value(match, hand, tile, who, tsumo, step, declared, wall, first):
    """First ron in turn order gets all deposits and the honba premium."""
    dealer = who == match.dealer
    config = HandConfig(
        player_wind=27 + (who - match.dealer) % 4, round_wind=27 + match.round_index // 4,
        is_riichi=declared >= 0, is_daburu_riichi=0 <= declared < 4, is_tsumo=tsumo,
        is_ippatsu=declared >= 0 and step - declared <= 4,
        is_tenhou=tsumo and step == 0, is_chiihou=tsumo and step < 4 and not dealer,
        is_haitei=tsumo and step == 69, is_houtei=not tsumo and step == 69,
        tsumi_number=match.honba if first else 0, kyoutaku_number=match.pot if first else 0,
        options=OPTIONS)
    score = HandCalculator.estimate_hand_value(
        hand + [tile], tile, config=config, dora_indicators=[wall[122]],
        ura_dora_indicators=[wall[123]] if declared >= 0 else [])
    if score.error == "no_yaku":
        return None
    if score.error:
        raise ValueError(score.error)
    return score.cost


def pay(match, who, from_seat, cost):
    if from_seat == who:
        for i in range(4):
            if i != who:
                part = "main" if who == match.dealer or i == match.dealer else "additional"
                match.scores[i] -= cost[part] + cost[part + "_bonus"]
    else:
        match.scores[from_seat] -= cost["main"] + cost["main_bonus"]
    match.scores[who] += cost["total"]
    match.pot = 0


def exhaustive(match, waits, rivers):
    nagashi = [i for i, row in enumerate(rivers)
               if row and all(t//4 >= 27 or (t//4)%9 in (0, 8) for t in row)]
    if nagashi:
        for who in nagashi:
            for j in range(4):
                if j != who:
                    payment = 4000 if match.dealer in (who, j) else 2000
                    match.scores[j] -= payment
                    match.scores[who] += payment
    else:
        tenpai = sum(map(bool, waits))
        if 0 < tenpai < 4:
            for i in range(4):
                match.scores[i] += 3000 // tenpai if waits[i] else -(3000 // (4-tenpai))
    return ("nagashi" if nagashi else "draw"), bool(waits[match.dealer])


def deal(match, hero, rng):
    wall = list(range(136))
    rng.shuffle(wall)
    hands = [wall[i*13:i*13+13] for i in range(4)]
    rivers = [[] for _ in range(4)]
    river_faces = [set() for _ in range(4)]
    waits = [waiting(h) for h in hands]
    ready = [-1]*4
    temporary = [False]*4
    for step, tile in enumerate(wall[52:122]):
        turn = (match.dealer + step) % 4
        hand = hands[turn]
        temporary[turn] = False
        if tile // 4 in waits[turn]:
            cost = value(match, hand, tile, turn, True, step, ready[turn], wall, True)
            assert cost
            pay(match, turn, turn, cost)
            return "tsumo", turn == match.dealer
        hand.append(tile)
        cut = tile if ready[turn] >= 0 else choose(
            match, hero, turn, hands, rivers, ready, wall[122], 69 - step)
        hand.remove(cut)
        rivers[turn].append(cut)
        river_faces[turn].add(cut // 4)
        winners = []
        for offset in (1, 2, 3):
            other = (turn + offset) % 4
            if (cut // 4 not in waits[other] or temporary[other]
                    or not waits[other].isdisjoint(river_faces[other])):
                continue
            cost = value(match, hands[other], cut, other, False, step, ready[other], wall, not winners)
            if cost:
                winners.append(other)
                pay(match, other, turn, cost)
            else:
                temporary[other] = True
        if winners:
            return ("ron", "double_ron", "triple_ron")[len(winners)-1], match.dealer in winners
        if ready[turn] < 0:
            waits[turn] = waiting(hand)
            if waits[turn] and 69-step >= 4 and match.scores[turn] >= 1000:
                ready[turn] = step
                match.scores[turn] -= 1000
                match.pot += 1
        if all(d >= 0 for d in ready):
            return "four_riichi", True
        if step == 3 and 27 <= cut//4 <= 30 and all(row[0]//4 == cut//4 for row in rivers):
            return "four_winds", True
    return exhaustive(match, waits, rivers)


def play(job):
    length, seed, hero = job
    rng = random.Random(seed)
    match = Match(length)
    events = []
    for _ in range(200):
        event, repeat = deal(match, hero, rng)
        events.append([match.round_index, match.honba, event, match.scores.copy(), match.pot])
        abort = event in ("four_winds", "four_riichi")
        end = match.advance(repeat, abort or event in ("draw", "nagashi"), abort)
        if end:
            assert sum(match.scores) == 100000
            return dict(length=length, seed=seed, hero=hero, end=end, events=events,
                        rank=standings(match.scores).index(hero)+1, scores=match.scores)
    raise RuntimeError(f"Match did not finish: {job}")


def interval(k, n):
    z = 1.96
    p = k/n
    center = p + z*z/(2*n)
    half = z * math.sqrt(p*(1-p)/n + z*z/(4*n*n))
    return [round((center+h)/(1+z*z/n)*100, 3) for h in (-half,half)]


def summarize(rows):
    n = len(rows)
    ranks = [r["rank"] for r in rows]
    freq = [ranks.count(rank) for rank in range(1, 5)]
    return dict(matches=n, hands=sum(len(r["events"]) for r in rows),
                counts=freq, percentages=[100*k/n for k in freq],
                rank_ci95_pct=[interval(k,n) for k in freq],
                average_rank=statistics.mean(ranks), top_two_pct=sum(freq[:2])*100/n,
                mean_points=statistics.mean(r["scores"][r["hero"]] for r in rows),
                extensions=sum(r["events"][-1][0]>=r["length"] for r in rows),
                endings=dict(Counter(r["end"] for r in rows)),
                events=dict(Counter(e[2] for r in rows for e in r["events"])),
                seat_counts=dict(Counter(r["hero"] for r in rows)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--table", type=Path, help="Optional local shape.cpp shared library")
    parser.add_argument("--seed", type=int, default=57221000)
    parser.add_argument("--matches", type=int, default=2000, help="Per format, multiple of four")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.matches < 4 or args.matches % 4:
        parser.error("Choose a positive multiple of 4 to balance the four starting seats")
    args.out.mkdir(parents=True, exist_ok=True)
    rows = {4:[], 8:[]}
    jobs = [(length, args.seed + 2*i + j, i%4) for i in range(args.matches)
            for j, length in enumerate((4,8))]
    with ProcessPoolExecutor(args.workers, initializer=configure, initargs=(args.table,)) as pool, \
            (args.out/"matches.jsonl").open("w") as log:
        for i, row in enumerate(pool.map(play,jobs,chunksize=2)):
            rows[row["length"]].append(row)
            print(json.dumps(row, separators=(",",":")),file=log)
            if (i+1)%200 == 0:
                log.flush()
                print(i+1,"matches",flush=True)
    report = {key:summarize(rows[length]) for key,length in [("east",4),("south",8)]}
    (args.out/"summary.json").write_text(json.dumps(report, indent=2)+"\n")
    print(report)

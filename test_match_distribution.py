"""Match state tests and post-run audit/replay without any shanten accelerator."""
import json
import unittest
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from match_distribution import Match, standings, exhaustive, pay, play, summarize, value
from calculator import INDEX, parse

class MatchRules(unittest.TestCase):
    def test_zero_survives_but_negative_ends(self):
        m = Match(4, [0, 40000, 30000, 30000])
        self.assertIsNone(m.advance(False, False))
        m.scores = [-100, 40100, 30000, 30000]
        self.assertEqual(m.advance(True, False), "bust")

    def test_same_score_and_sticks(self):
        m = Match(8, [15000, 30000, 30000, 23000], round_index=7, pot=2)
        self.assertEqual(m.advance(False, True), "target")
        self.assertEqual(m.scores, [15000, 32000, 30000, 23000])
        self.assertEqual(standings([25000]*4), [0,1,2,3])

    def test_unclaimed_sticks_do_not_trigger_target(self):
        m = Match(4, [29000, 26000, 23000, 20000], round_index=3, pot=2)
        self.assertIsNone(m.advance(False, True))
        self.assertEqual((m.round_index, m.pot, m.honba), (4,2,1))

    def test_overtime_and_limit(self):
        for n in (4,8):
            m = Match(n, round_index=n-1)
            self.assertIsNone(m.advance(False, False))
            self.assertEqual(m.round_index, n)
            m.scores = [23000,30000,24000,23000]
            self.assertEqual(m.advance(False, False), "target")
            m = Match(n, round_index=n+3)
            self.assertEqual(m.advance(False, True), "extension_limit")

    def test_last_dealer_repeats_and_stops(self):
        for n in (4,8):
            m = Match(n, [32000, 24000, 23000, 21000], round_index=n-1, honba=2)
            self.assertIsNone(m.advance(True, False))
            self.assertEqual((m.round_index, m.honba), (n-1,3))
            m.scores = [23000, 23000, 22000, 32000]
            self.assertIsNone(m.advance(True, True, abort=True))
            self.assertEqual(m.honba, 4)
            self.assertEqual(m.advance(True, True), "dealer_stop")

    def test_draw_payments_and_dealer(self):
        m = Match(8)
        rivers = [[4],[8],[12],[16]]
        self.assertEqual(exhaustive(m, [{1},set(),set(),set()], rivers), ("draw",True))
        self.assertEqual(m.scores, [28000,24000,24000,24000])
        self.assertEqual(exhaustive(m, [set(),{1},{1},set()], rivers), ("draw",False))
        self.assertEqual(m.scores, [26500,25500,25500,22500])
        m = Match(4)
        self.assertEqual(exhaustive(m,[set()]*4,[[0],[8],[16],[20]]),("nagashi",False))
        self.assertEqual(m.scores,[37000,21000,21000,21000])

    def test_multi_ron_deposits_and_honba_once(self):
        m = Match(8, [25000,24000,24000,25000], honba=2, pot=2)
        # A single yaku for the South player, with two honba and two deposits.
        hand = [4*INDEX[t]+1 for t in parse('123m456p789s12z')]+[4*27+2,4*28+2]
        wall = list(range(136))
        wall[122] = 4*INDEX["6z"]
        first = value(m,hand,4*28+3,1,False,12,-1,wall,True)
        self.assertEqual(first["total"],3900)
        pay(m,1,0,first)
        second = value(m,hand,4*28+3,2,False,12,4,wall,False)
        self.assertEqual(second["kyoutaku_bonus"]+second["main_bonus"],0)
        pay(m,2,0,second)
        self.assertEqual(sum(m.scores),100000)
        self.assertEqual(m.pot,0)


def replay(row):
    result = play((row["length"],row["seed"],row["hero"]))
    if result != row:
        raise AssertionError(f"Replay mismatch {row['seed']}")
    return len(row["events"])


def audit(folder):
    report = json.loads((folder / "summary.json").read_text())
    groups = {4:[],8:[]}
    seeds = set()
    with (folder/"matches.jsonl").open() as f:
        for line in f:
            row = json.loads(line)
            assert row["seed"] not in seeds
            seeds.add(row["seed"])
            n = row["length"]
            groups[n].append(row)
            assert sum(row["scores"]) == 100000
            assert row["rank"] == standings(row["scores"]).index(row["hero"])+1
            last = None
            for event in row["events"]:
                idx, honba, kind, scores, sticks = event
                assert sum(scores) + 1000*sticks == 100000
                assert 0 <= idx < n+4 and sticks >= 0
                if last is None:
                    assert idx == honba == 0
                else:
                    assert idx in (last[0],last[0]+1) and min(last[3]) >= 0
                    draw = last[2] in ("draw","nagashi","four_winds","four_riichi")
                    assert honba == (last[1]+1 if idx==last[0] or draw else 0)
                last = event
            points = last[3].copy()
            points[standings(points)[0]] += last[-1]*1000
            assert points == row["scores"]
            if row["end"] == "bust":
                assert min(points) < 0
            else:
                assert last[0] >= n-1
    samples = []
    for n, key in [(4,"east"), (8,"south")]:
        group = groups[n]
        assert Counter(r["hero"] for r in group) == {i:len(group)//4 for i in range(4)}
        assert json.loads(json.dumps(summarize(group))) == report[key]
        samples += group[:4] + group[-4:]
        for end in ("extension_limit","dealer_stop","bust","target"):
            samples += [next((r for r in group if r["end"]==end),group[len(group)//2])]
    print("Audited",len(seeds),"matches and",sum(k["hands"] for k in report.values()),"hands")
    samples = list({r["seed"]:r for r in samples}.values())
    with ProcessPoolExecutor(6) as pool:
        hands = sum(pool.map(replay, samples))
    print("Matched unaccelerated replays:",len(samples),"matches,",hands,"hands")


if __name__ == "__main__":
    audit(Path(__file__).parent / "simulation/rankings")

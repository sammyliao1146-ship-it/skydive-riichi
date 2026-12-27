"""Invariants and cross-checks for the offline paired hand simulator."""

import json
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from calculator import INDEX, parse, validate
from rounds import Opponents
from server import start_round
from simulate import NAMES, labels, pair, policy, settle, summarize, waiting


class SimulationTests(unittest.TestCase):
    def test_only_public_information_reaches_policy(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, RIICHI_STATE_DIR=d):
            hand = "123m456p789s11223z"
            seen = ["9s", "2s", "2p", "1m"]
            active = [False, False, False, True]
            pick, mode = policy(tuple(parse(hand)), tuple(tuple(parse(r)) for r in seen),
                                tuple(active), "4p", 25, "defense")
            others = Opponents(**{NAMES[i]:dict(river=seen[i], riichi=active[i]) for i in (1,2,3)})
            state = start_round(hand, my_river=seen[0], opponents=others, dora_indicators="4p",
                                strategy="defense", remaining_tiles=25, scores=[25000]*3+[24000])
            self.assertEqual(pick, state["analysis"]["recommended_discard"])
            self.assertEqual(mode, state["analysis"]["strategy"])

    def test_scoring_and_waits(self):
        hand = [4*INDEX[x]+1 for x in parse("123m456p789s12z")] + [4*INDEX["1z"]+2,4*INDEX["2z"]+2]
        self.assertEqual(waiting(hand), {27,28})
        wall = list(range(136))
        wall[122] = 4*INDEX["6z"]
        hands = [[], hand, [], []]
        for source, value in [(0, 1300), (1, 2700)]:
            points = [0] * 4
            settle(hands, [False]*4, points, source, 0, 4*INDEX["2z"]+3, 1, wall, 27)
            self.assertEqual(points[1], value)
            self.assertEqual(sum(points), 0)

    def test_seeded_replay_and_dora(self):
        a = pair((264031, 1, 1))
        self.assertEqual(pair((264031, 1, 1)), a)
        wall = list(range(136))
        random.Random(a["seed"]).shuffle(wall)
        self.assertEqual(labels(wall[122:123])[0], a["initial"]["dora"])
        self.assertTrue(3 <= a["prefix"] <= 8)

    def test_paired_statistics(self):
        rows = [dict(prefix=0, skips=0,
                     auto=dict(winner=0, deal_in=2, points=1300, outcome="ron", actions=[]),
                     efficiency=dict(winner=2, deal_in=0, points=-8000, outcome="ron", actions=[]))]*2
        stats = summarize(rows)
        self.assertEqual(stats["paired_win_pp_mean_low_high"], [100]*3)
        self.assertEqual(stats["paired_deal_in_pp_mean_low_high"], [-100]*3)
        self.assertEqual(stats["paired_points_mean_low_high"], [9300]*3)


def audit(folder):
    report = json.loads((folder/"summary.json").read_text())
    rows = [json.loads(line) for line in (folder/"trials.jsonl").read_text().splitlines()]
    assert len({r["seed"] for r in rows}) == len(rows)
    for row in rows:
        initial = row["initial"]
        assert len(initial["hand"]) == 13 and len(initial["rivers"]) == 4
        assert all(len(r) == row["prefix"] for r in initial["rivers"])
        validate(initial["hand"] + [initial["dora"]] + sum(initial["rivers"], []), 4)
        for strategy in ("auto", "efficiency"):
            outcome = row[strategy]
            if outcome["outcome"] == "ron":
                assert outcome["deal_in"] != outcome["winner"] and outcome["deal_in"] is not None
            else:
                assert outcome["deal_in"] is None
            assert (outcome["winner"] is None) == (outcome["outcome"] == "draw")
            for step, tile, mode in outcome["actions"]:
                assert row["prefix"]*4 <= step < 70 and (step + initial["dealer"]) % 4 == 0
                assert tile in INDEX and (strategy != "efficiency" or mode == strategy)
    for name, sample in (("full", rows[::2]), ("mid", rows[1::2]), ("pooled", rows)):
        assert json.loads(json.dumps(summarize(sample))) == report[name]
    # Independently replay a fixed subsample, including skipped prehistories.
    for index in (0, 1, len(rows)//2, len(rows)//2+1, len(rows)-2, len(rows)-1):
        reproduced = pair((report["seed"], index//2, index%2), strategy="legacy")
        assert json.loads(json.dumps(reproduced)) == rows[index]
    print(len(rows), "unique paired deals; tile, action, outcome and aggregate checks passed")


if __name__ == "__main__":
    audit(Path(__file__).with_name("simulation"))

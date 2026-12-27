"""Regression checks for the incremental MCP auto mode and paired experiment."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compare import compare
from rounds import Opponents
from server import start_round, append_round, get_round
from simulate import play, policy

ROOT = Path(__file__).with_name("simulation")
ONE_AWAY = "12356m456p78s1123z"


class StrategyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, RIICHI_STATE_DIR=directory.name)
        env.start()
        self.addCleanup(env.stop)

    def test_tie_then_protect_real_lead(self):
        a = start_round(ONE_AWAY, opponents=Opponents(left={"riichi":True, "river":"1m"}),
                        scores=[25000,24000,25000,25000], remaining_tiles=31)
        decision = a["analysis"]["decision"]
        self.assertEqual((decision["lead"], decision["reason"], decision["best_ukeire"]), (0,"push",16))
        self.assertEqual(a["analysis"]["candidates"][0]["shanten"], 1)
        b = append_round(a["round_id"], 0, scores=[33000,23000,22000,21000])
        self.assertEqual(b["analysis"]["decision"]["reason"], "fold")
        self.assertEqual(b["analysis"]["recommended_discard"], "1m")
        self.assertEqual(get_round(a["round_id"])["analysis"], b["analysis"])

    def test_multiple_threats(self):
        a = start_round(ONE_AWAY, opponents=Opponents(
            left={"riichi":True,"river":"12m"}, right={"riichi":True,"river":"1m"}))
        self.assertEqual(a["analysis"]["decision"]["reason"], "fold")
        self.assertEqual(a["analysis"]["genbutsu_for"], ["left", "right"])

    def test_furiten_and_raw_counts(self):
        def run(mode):
            return start_round("123456m345p34567s", my_river="4s", strategy=mode,
                               opponents=Opponents(left={"river":"36s"}))["analysis"]
        new, plain = run("auto"), run("efficiency")
        self.assertEqual(new["recommended_discard"], "7s")
        self.assertEqual(new["own_discard_waits"], [])
        self.assertEqual(new["decision"]["selected_ukeire"], 4)
        self.assertEqual(plain["recommended_discard"], "3s")
        self.assertEqual(plain["own_discard_waits"], ["4s"])
        self.assertEqual({c["discard"]:c["ukeire"] for c in new["candidates"]},
                         {c["discard"]:c["ukeire"] for c in plain["candidates"]})
        self.assertNotIn("decision", plain)

    def test_push_needs_a_reasonably_safe_cut(self):
        a = start_round(ONE_AWAY, opponents=Opponents(left={"riichi":True, "river":"4m"}))
        self.assertEqual(a["analysis"]["decision"]["best_ukeire"], 15)
        self.assertEqual(a["analysis"]["decision"]["reason"], "fold")

    def test_late_threshold_and_dora(self):
        a = start_round(ONE_AWAY, opponents=Opponents(left={"riichi":True, "river":"4m2z"}))
        self.assertEqual(a["analysis"]["decision"]["reason"], "push")
        b = append_round(a["round_id"], 0, remaining_tiles=16)
        self.assertEqual(b["analysis"]["decision"]["reason"], "fold")
        c = append_round(a["round_id"], 1, dora_indicators="4z")
        self.assertEqual(c["analysis"]["decision"]["reason"], "push")

    def test_never_recommend_a_free_cut_after_riichi(self):
        a = start_round(ONE_AWAY, my_riichi=True)["analysis"]
        self.assertNotIn("decision", a)
        self.assertNotIn("recommended_discard", a)


def audit():
    old = [json.loads(s) for s in (ROOT/"trials.jsonl").read_text().splitlines()]
    seen = {r["seed"] for r in old}
    for name in ("iteration","iteration2","holdout"):
        folder = ROOT/name
        rows = [json.loads(s) for s in (folder/"trials.jsonl").read_text().splitlines()]
        report = json.loads((folder/"summary.json").read_text())
        assert len({r["seed"] for r in rows}) == len(rows)
        if name == "holdout":
            assert not seen.intersection(r["seed"] for r in rows)
        else:
            assert all(a["legacy"] == b["auto"] and a["initial"] == b["initial"]
                       for a,b in zip(rows, old))
        for variant, data in report["variants"].items():
            for key, sample in (("full",rows[::2]),("mid",rows[1::2]),("pooled",rows)):
                assert json.loads(json.dumps(compare(sample,variant))) == data[key]
        for row in (rows[0],rows[1],rows[-2],rows[-1]):
            policy.cache_clear()
            for variant in ("legacy",*report["variants"]):
                # "auto" in this historical dataset names the second-generation policy.
                replay = "v2" if variant == "auto" else variant
                result = play(row["seed"],row["prefix"],replay)
                assert result.pop("snapshot") == row["initial"]
                assert json.loads(json.dumps(result)) == row[variant]
                if variant == "tempo":
                    assert play(row["seed"], row["prefix"], "v2") == dict(result, snapshot=row["initial"])
        print(name, len(rows), "deals checked")


if __name__ == "__main__":
    audit()

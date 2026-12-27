"""Policy, MCP and reproducibility checks for heterogeneous four-player matches."""
import gzip
import json
import os
import random
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import patch

from calculator import INDEX, parse
from match_distribution import Match, standings
from meld_advice import offers, value_tiles
from rounds import Call, Opponents
from server import append_round, consider_call, get_round, start_round
from style_game import Table
from style_trials import CHALLENGE, jobs, play, summarize
from style_report import add_discard_only

PON = "123m456p78s1155z9p"
CHI = "34m345p456s66p239s"
ONE_AWAY = "12356m456p78s1123z"


class CallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, RIICHI_STATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_call_is_read_only_then_confirm_once(self):
        key = start_round(PON, opponents=Opponents(right={"river":"3s5z"}))["round_id"]
        previous = get_round(key)
        with self.assertRaises(ValueError):
            consider_call(key, 0, "right", 0)
        choice = consider_call(key, 0, "right", 1)
        self.assertEqual(get_round(key), previous)
        self.assertEqual((choice["action"], choice["discard"], choice["route_ukeire"]), ("pon","9p",8))
        update = choice["append_on_confirmation"]
        update["my_melds"] = [Call(**m) for m in update["my_melds"]]
        result = append_round(**update)
        self.assertEqual(result["analysis"]["claimed_discards"], 1)
        self.assertEqual(result["analysis"]["shanten"], 0)
        self.assertTrue(append_round(**update)["replayed"])
        for revision in (0,1):
            with self.assertRaises(ValueError):
                consider_call(key, revision, "right", 1)

    def test_chi_from_left_only(self):
        for source in ("left","right","opposite"):
            key = start_round(CHI, opponents=Opponents(**{source:{"river":"5m"}}))["round_id"]
            choice = consider_call(key, 0, source, 0)
            if source != "left":
                self.assertEqual(choice["action"], "pass")
            else:
                self.assertEqual((choice["action"],choice["yaku_route"]),("chi","tanyao"))
                self.assertEqual(choice["discard"], "9s")
                self.assertEqual(choice["route_ukeire"],7)

    def test_check_win_before_open_or_pass(self):
        key = start_round("123m456p789s1122z", opponents=Opponents(left={"river":"1z"}),
                          remaining_tiles=0)["round_id"]
        self.assertEqual(consider_call(key,0,"left",0)["action"],"check_win_first")
        for info in (dict(remaining_tiles=0), dict(my_riichi=True)):
            key = start_round(PON, opponents=Opponents(left={"river":"5z"}), **info)["round_id"]
            self.assertEqual(consider_call(key,0,"left",0)["action"],"pass")

    def test_no_guess_about_winds_or_kuikae(self):
        self.assertNotIn(INDEX["2z"], value_tiles(None, "1z"))
        hand = parse("23456m23345s")
        options = list(offers(hand, [parse("555z")], "2m", True, value_tiles(None,None)))
        legal = next(legal for kind, take, _, legal, _ in options if take == ["3m","4m"])
        self.assertFalse(set(legal) & {"2m","5m"})
        self.assertIn("6m",legal)

    def test_post_riichi_order_and_visible_counts(self):
        a = start_round("123m456p789s1122z", opponents=Opponents(
            left={"riichi":True}, right={"river":"2z"}))
        self.assertNotEqual(a["analysis"]["risk_by_tile"]["2z"]["left"], "genbutsu")
        key = a["round_id"]
        b = append_round(key,0,opponents=Opponents(opposite={"river":"1z"}))
        self.assertEqual(b["analysis"]["risk_by_tile"]["1z"]["left"],"genbutsu")
        self.assertEqual(b["analysis"]["improving"], {"1z":1,"2z":1})
        self.assertEqual(get_round(key)["state"]["seats"]["left"]["river"], [])

    def test_no_call_on_unsafe_discard_against_riichi(self):
        for river, expected in (("1s","pass"),("9p","pon")):
            key = start_round(PON, opponents=Opponents(left={"riichi":True,"river":river},
                              opposite={"river":"5z"}))["round_id"]
            self.assertEqual(consider_call(key,0,"opposite",0)["action"],expected)

    def test_final_hand_rank_is_public_and_optional(self):
        for last,scores,reason in ((False,[31000,26000,23000,19000],"push"),
                                    (True,[31000,26000,23000,19000],"fold"),
                                    (True,[19000,26000,23000,31000],"push")):
            a = start_round(ONE_AWAY, last=last, scores=scores,
                            opponents=Opponents(left={"riichi":True,"river":"1m"}))
            self.assertEqual(a["analysis"]["decision"]["reason"],reason)

    def test_tanyao_route_after_draw(self):
        a = start_round("345p456s66p239m",my_melds=["345m"])
        self.assertEqual(a["analysis"]["recommended_discard"],"9m")
        self.assertEqual(a["analysis"]["decision"]["yaku_route"],"tanyao")

    def test_unsupported_and_stale(self):
        a = start_round("123p789s1122556z",players=3,opponents=Opponents(left={"river":"5z"}))
        with self.assertRaises(ValueError):
            consider_call(a["round_id"],0,"left",0)
        key = start_round(PON,opponents=Opponents(left={"river":"5z"}))["round_id"]
        append_round(key,0,opponents=Opponents(right={"river":"4s"}))
        with self.assertRaises(ValueError):
            consider_call(key,1,"left",0)


class StyleTests(unittest.TestCase):
    def test_blind_to_opponents_and_unseen_wall(self):
        wall = list(range(136))
        random.Random(9837).shuffle(wall)
        table = Table(Match(4),["current","speed","silent","value"],wall,[Counter() for _ in range(4)])
        table.hands[0].append(wall[52])
        table.step = 0
        state, known = table.public(0)
        self.assertEqual(sum(known), 15)
        self.assertFalse(any(v["hand"] for k,v in state["seats"].items() if k != "me"))
        table.styles[1:] = ["attack","balanced","cautious"]
        table.hands[1],table.hands[2] = table.hands[2],table.hands[1]
        table.wall[60:80] = reversed(table.wall[60:80])
        self.assertEqual((state,known),table.public(0))

    def test_schedule(self):
        schedule = list(jobs(12,10000,["baseline","current"],expanded=True))
        self.assertEqual(len(schedule),len({a["seed"] for a,_ in schedule}))
        for name in CHALLENGE:
            group = [a for a,_ in schedule if a["name"]==name and a["length"]==8]
            self.assertEqual(Counter(a["hero"] for a in group),{i:3 for i in range(4)})
            if name.startswith("mixed"):
                self.assertEqual(len(set(a["opponents"] for a in group)),6)


def audit():
    folder = Path(__file__).with_name("simulation")/"styles"
    seen = set()
    replays = []
    for name in ("opens","policies","calls","holdout"):
        with gzip.open(folder/f"{name}.jsonl.gz") as f:
            rows = [json.loads(line) for line in f]
        variants = list(rows[0]["outcomes"])
        assert summarize(rows,variants) == json.loads((folder/f"{name}.json").read_text())
        if name == "holdout":
            comparisons = add_discard_only(folder/"discard-only", rows)
            details = json.loads((folder/"holdout-details.json").read_text())
            for label, data in comparisons.items():
                assert data == details[label]
        by_table = {}
        for r in rows:
            assert r["seed"] not in seen
            seen.add(r["seed"])
            for o in r["outcomes"].values():
                assert sum(o["scores"]) == 100000
                assert o["rank"] == standings(o["scores"]).index(r["hero"])+1
            by_table.setdefault((r["name"],r["length"]),[]).append(r)
        for group in by_table.values():
            assert Counter(r["hero"] for r in group) == {i:len(group)//4 for i in range(4)}
        replays.extend([group[0] for group in by_table.values()] if name=="holdout" else [rows[-1]])
        print(name, len(rows), "paired seeds, all ranks and totals checked", flush=True)
    with ProcessPoolExecutor(6) as pool:
        tasks = [({k:v for k,v in r.items() if k!="outcomes"},list(r["outcomes"])) for r in replays]
        for r,replayed in zip(replays,pool.map(play,tasks)):
            assert replayed == r, r["seed"]
    print("Unaccelerated replay passed for",len(replays),"seeds",sum(len(r["outcomes"]) for r in replays),"matches")


if __name__ == "__main__":
    audit()

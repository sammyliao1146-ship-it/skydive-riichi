"""Conditional advice is isolated from actual game events and never confirmable."""
import os
import tempfile
import unittest
from unittest.mock import patch

from local_human import choice, describe_plan, reaction_text
from rounds import Opponents, draw_advice
from server import append_round, get_round, start_round


HAND = "56p345m456s66m239s"


class TurnPlan(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env=patch.dict(os.environ,RIICHI_STATE_DIR=folder.name)
        env.start()
        self.addCleanup(env.stop)

    def start(self, hand=HAND, **args):
        return start_round(hand,strategy="human",**args)["round_id"]

    def test_prediction_matches_actual_discard_and_draw(self):
        key=self.start()
        before=get_round(key)
        preview=get_round(key,preview=True)
        self.assertEqual(get_round(key),before)
        plan=preview["plan"]
        self.assertTrue(plan["hypothetical"])
        self.assertEqual(plan["revision"],0)
        self.assertEqual(len(plan["draws"]),37)
        self.assertNotIn("reaction",preview)
        self.assertNotIn("append_on_confirmation",str(plan))
        self.assertNotIn("pending",str(plan))
        chi=next(x for x in plan["calls"] if x["tile"]=="7p" and x["from_seat"]=="left")
        self.assertEqual((chi["action"],chi["consume"],chi["discard"]),("chi",["5p","6p"],"9s"))
        self.assertTrue(all(x["from_seat"]=="left" for x in plan["calls"] if x["action"]=="chi"))
        message=describe_plan(plan)
        self.assertIn("吃",message["call_summary"])
        self.assertIn("手切九索",message["draw_summary"])
        self.assertIn("摸切",message["draw_summary"])
        for face,hypothesis in plan["draws"].items():
            with self.subTest(face=face):
                fresh=self.start()
                r=append_round(fresh,0,draw=face)
                self.assertEqual(hypothesis,r["draw_advice"])
                self.assertEqual(hypothesis["discard"],r["analysis"]["recommended_discard"])
                self.assertEqual(get_round(fresh)["draw_advice"],hypothesis)
        actual=append_round(key,0,opponents=Opponents(left={"river":"7p"}))
        self.assertEqual({k:actual["reaction"][k] for k in chi},chi)
        self.assertEqual(actual["river_lengths"]["left"],1)

    def test_explicit_draw_and_red_identity(self):
        self.assertNotIn("draw_advice",start_round(HAND+"9s",strategy="human"))
        for t,action,words in [("9s","tsumogiri","摸到九索，摸切九索"),("4p","tedashi","摸到四筒，手切九索")]:
            r=start_round(HAND,strategy="human",draw=t)
            self.assertEqual(r["draw_advice"]["action"],action)
            self.assertIn(words,choice(r))
            self.assertEqual(r["revision"],0)
            self.assertEqual(get_round(r["round_id"])["state"]["last_draw"],t)
            after=append_round(r["round_id"],0,remaining_tiles=43)
            self.assertEqual(after["draw_advice"]["drawn_tile"],t)
        with self.assertRaises(ValueError):
            self.start(HAND+"9s",draw="4p")
        result=draw_advice("0p",{"status":"compare_discards","recommended_discard":"5p"})
        self.assertEqual(result["action"],"tedashi")
        self.assertEqual(result["discard"],"5p")
        locked=self.start("111z123456m78p22s",my_riichi=True)
        self.assertEqual(append_round(locked,0,draw="4z")["draw_advice"]["action"],"tsumogiri")

    def test_wins_kans_exhaustion_and_replacement(self):
        triple="555z123456m78p22s"
        key=self.start(triple)
        p=get_round(key,True)["plan"]
        self.assertEqual(p["draws"]["6p"]["action"],"check_win_first")
        self.assertEqual(p["draws"]["5z"]["action"],"need_remaining_tiles")
        self.assertTrue(all(x["action"]=="need_remaining_tiles" for x in p["calls"] if x["tile"]=="5z"))
        key=self.start(triple,remaining_tiles=30)
        p=get_round(key,True)["plan"]
        self.assertEqual(p["draws"]["5z"]["action"],"ankan")
        self.assertEqual([x["action"] for x in p["calls"] if x["tile"]=="5z"],["daiminkan"]*3)
        kan=append_round(key,0,draw="5z",remaining_tiles=29)
        self.assertEqual(kan["draw_advice"]["action"],"ankan")
        self.assertNotIn("discard",kan["draw_advice"])
        append_round(**kan["reaction"]["append_on_confirmation"])
        after=get_round(key,True)["plan"]
        self.assertTrue(after["rinshan"])
        self.assertEqual(after["calls"],[])
        self.assertNotIn("5z",after["draws"])
        self.assertEqual(append_round(key,2,draw="6p")["draw_advice"]["action"],"check_win_first")
        key=self.start("123456m78p22s",my_melds=["555z"],remaining_tiles=29)
        self.assertEqual(get_round(key,True)["plan"]["draws"]["5z"]["action"],"kakan")
        key=self.start(remaining_tiles=0)
        self.assertFalse(get_round(key,True)["plan"]["draws"])
        with self.assertRaises(ValueError):
            get_round(self.start(HAND+"1z"),True)

    def test_only_unseen_tiles_and_no_historical_call(self):
        key=self.start(opponents=Opponents(left=dict(river="0p1111z"),right=dict(river="555s")))
        before=get_round(key)
        plan=get_round(key,True)["plan"]
        self.assertEqual(get_round(key),before)
        for t in ("0p","1z","5s","0s"):
            self.assertNotIn(t,plan["draws"])
        self.assertIn("5p",plan["draws"])
        turn=append_round(key,0,opponents=Opponents(left=dict(river="4s"),opposite=dict(river="7p")))
        self.assertEqual(turn["reaction"]["action"],"verify_source")
        self.assertIn("上家打四索、对家打七筒",reaction_text(turn["reaction"]))

    def test_visible_third_normal_five_preserves_only_red(self):
        key=self.start(opponents=Opponents(left=dict(river="55p")))
        plan=get_round(key,True)["plan"]
        self.assertNotIn("5p",plan["draws"])
        self.assertIn("0p",plan["draws"])

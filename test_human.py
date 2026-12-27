"""Synthetic replay, model boundaries, and the real incremental server interface."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from calculator import INDEX, counts, parse
from human_policy import FEATURES, MODEL, features, model, predict
from mjai_records import TILES, fingerprint, partition, replay
from rounds import Opponents
from server import start_round, append_round, get_round


def fixture():
    # Synthetic no-account fixture: an East discard is called once, then upgraded to a kan.
    wall = [x for x in TILES if not x.endswith("r") and x not in ("E","C","5m")]*4
    hands = [["E"],["E","E"],[],[]]
    for h in hands:
        while len(h)<13:
            h.append(wall.pop())
    return [
        dict(type="start_game",names=["a","b","c","d"]),
        dict(type="start_kyoku",tehais=hands,oya=0,bakaze="E",scores=[25000]*4,dora_marker="C"),
        dict(type="tsumo",actor=0,pai="5mr"),
        dict(type="dahai",actor=0,pai="E",tsumogiri=False),
        dict(type="pon",actor=1,target=0,consumed=["E","E"],pai="E"),
        dict(type="dahai",actor=1,pai=hands[1][-1]),
        dict(type="tsumo",actor=1,pai="E"),
        dict(type="kakan",actor=1,consumed=["E"]*3,pai="E"),
        dict(type="tsumo",actor=1,pai="5m"),
        dict(type="dora",dora_marker="C"),
        dict(type="dahai",actor=1,pai="5m"),
        dict(type="tsumo",actor=2,pai="5m"),
        dict(type="reach",actor=2),
        dict(type="dahai",actor=2,pai="5m"),
        dict(type="reach_accepted",actor=2),
        dict(type="tsumo",actor=2,pai="5m"),
        dict(type="dahai",actor=2,pai="5m"),
        dict(type="ryukyoku"),dict(type="end_kyoku"),dict(type="end_game")]


class Replay(unittest.TestCase):
    def test_public_state_red_kakan_and_lock(self):
        data = replay(fixture(),set(range(20)))
        self.assertEqual([item[2] for item in data],["1z","5m","5m"])
        state,known,_ = data[0]
        self.assertEqual(state["last_draw"],"0m")
        self.assertEqual(known[INDEX["1z"]],1)
        self.assertEqual(state["seats"]["me"]["river"],[])
        for name in ("left","right","opposite"):
            self.assertEqual(state["seats"][name]["hand"],[])
        state,known,_ = data[1]
        self.assertEqual(known[INDEX["1z"]],4)
        self.assertEqual(state["seats"]["me"]["melds"],[dict(tiles="1z"*4)])
        self.assertEqual(state["seats"]["left"]["river"],["1z"])
        self.assertEqual(state["dora_indicators"],["7z","7z"])
        self.assertEqual(data[2][0]["seat"],"3z")
        self.assertFalse(data[2][0]["seats"]["me"]["riichi"])

    def test_no_future_or_identity_inputs(self):
        original = fixture()
        other = copy.deepcopy(original)
        other[0]["names"].reverse()
        other[3]["tsumogiri"] = True
        other[10]["pai"] = other[1]["tehais"][1][3]
        other[1]["tehais"][2], other[1]["tehais"][3] = other[1]["tehais"][3],other[1]["tehais"][2]
        self.assertEqual(replay(original,{3}),replay(other,{3}))

    def test_split_key_ignores_future_and_encoding(self):
        original = fixture()
        other = copy.deepcopy(original)
        other[1]["tehais"][0].append(other.pop(2)["pai"])
        other[1]["tehais"][0].reverse()
        other[0]["names"].reverse()
        other[-3]["deltas"] = [1000,-1000,0,0]
        self.assertEqual(fingerprint(original),fingerprint(other))
        self.assertEqual([partition(f"{i:012x}",False) for i in (0,7,8,9)],
                         ["train","train","validation","test"])
        self.assertEqual(partition("000000000009",True),"future")
        self.assertIsNone(partition("000000000008",True))

    def test_reject_incomplete_and_impossible_claims(self):
        records = fixture()
        with self.assertRaises(ValueError):
            replay(records[:-1],{3})
        records[4]["target"] = 1
        with self.assertRaises(ValueError):
            replay(records,{3})


class HumanStrategy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ,RIICHI_STATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_real_model_changes_cut_without_altering_counts(self):
        hand = "12356m456p78s1123z"
        auto = start_round(hand,seat="2z",round_wind="1z")["analysis"]
        result = start_round(hand,seat="2z",round_wind="1z",strategy="human")["analysis"]
        info = result["human_model"]
        self.assertEqual((info["baseline"],result["recommended_discard"]),("2z","3z"))
        self.assertEqual(info["baseline"],auto["recommended_discard"])
        self.assertTrue(info["changed"])
        self.assertEqual(result["candidates"][0]["discard"],result["recommended_discard"])
        self.assertEqual(result["decision"]["selected_ukeire"],result["candidates"][0]["ukeire"])
        self.assertEqual({c["discard"]:c["improving"] for c in auto["candidates"]},
                         {c["discard"]:c["improving"] for c in result["candidates"]})

    def test_mode_persists_with_real_draw_and_replay(self):
        r = start_round("12356m456p78s112z",strategy="human")
        key = r["round_id"]
        self.assertNotIn("human_model",r["analysis"])
        response = append_round(key,0,draw="3z",opponents=Opponents(left={"river":"1s"}))
        self.assertIn("human_model",response["analysis"])
        self.assertEqual(get_round(key)["state"]["last_draw"],"3z")
        again = append_round(key,0,draw="3z",opponents=Opponents(left={"river":"1s"}))
        self.assertTrue(again["replayed"])
        self.assertEqual(response["analysis"],again["analysis"])
        self.assertNotIn("human_model",append_round(key,1,strategy="efficiency")["analysis"])

    def test_safety_and_boundaries(self):
        hand = "147m258p369s12345z"
        result = start_round(hand,strategy="human",remaining_tiles=12,
                             opponents=Opponents(left={"river":"1m","riichi":True}))["analysis"]
        self.assertEqual(result["decision"]["reason"],"fold")
        self.assertEqual(result["recommended_discard"],"1m")
        self.assertFalse(result["human_model"]["changed"])
        for args in [dict(hand=hand,my_riichi=True),dict(hand="123m456p789s11122z")]:
            analysis = start_round(**args,strategy="human")["analysis"]
            self.assertNotIn("recommended_discard",analysis)
            self.assertNotIn("human_model",analysis)
        with self.assertRaisesRegex(ValueError,"只支持四麻"):
            start_round("19m258p369s123456z",players=3,strategy="human")

    def test_meld_follow_up_uses_original_rules(self):
        r = start_round("12m456p789s11223z",strategy="human")
        result = append_round(r["round_id"],0,hand="456p789s11223z",
                              opponents=Opponents(left={"river":"3m"}),
                              my_melds=[{"tiles":"123m","from_seat":"left","river_index":0}])
        self.assertNotIn("human_model",result["analysis"])
        self.assertEqual(result["analysis"]["recommended_discard"],"3z")

    def test_export_is_pinned_and_inputs_permutation_invariant(self):
        summary = json.loads((Path(__file__).parent/"simulation/human/results.json").read_text())
        self.assertEqual(hashlib.sha256(MODEL.read_bytes()).hexdigest(),summary["sha256"])
        self.assertEqual(model()["decisions"],summary["fit"]["train_decisions"])
        self.assertLess(summary["ensemble_fit"]["export_max_error"],1e-6)
        hand = "12356m456p78s1123z"
        state = get_round(start_round(hand)["round_id"])["state"]
        known = counts(parse(hand))
        choices = start_round(hand)["analysis"]["candidates"]
        self.assertEqual(len(features(state,known,choices)[0]),len(FEATURES))
        first = predict(state,known,choices)
        state["seats"]["left"]["hand"] = ["1p","1p"]
        state["seats"]["me"]["hand"].reverse()
        self.assertEqual(first,predict(state,known,choices[::-1]))
        self.assertAlmostEqual(sum(r["share"] for r in first),1.,places=5)


class ModelProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_human_mode_through_stdio(self):
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with tempfile.TemporaryDirectory() as folder:
            params = StdioServerParameters(command=sys.executable,
                args=[str(Path(__file__).resolve().with_name("server.py"))],
                env={"RIICHI_STATE_DIR":folder})
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tools = {t.name:t.inputSchema for t in (await client.list_tools()).tools}
                for name in ("start_round","append_round"):
                    self.assertIn("human",json.dumps(tools[name]["properties"]["strategy"]))
                start = await client.call_tool("start_round",dict(
                    hand="12356m456p78s1123z",seat="2z",round_wind="1z",strategy="human"))
                self.assertFalse(start.isError)
                info = start.structuredContent
                self.assertEqual(info["analysis"]["recommended_discard"],"3z")
                update = await client.call_tool("append_round",dict(
                    round_id=info["round_id"],revision=0,my_river="3z",draw="8m",
                    opponents={"left":{"river":"4m"},"right":{"river":"1p"}}))
                self.assertFalse(update.isError)
                self.assertEqual(update.structuredContent["analysis"]["human_model"]["id"],model()["id"])
                self.assertEqual(update.structuredContent["river_lengths"],dict(me=1,left=1,opposite=0,right=1))

"""MCP runtime regression. Never depend on NumPy or the training workspace."""
import hashlib
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import StdioServerParameters
from benchmark import connect
from calculator import INDEX
import human_rl
from rounds import Opponents
from server import start_round, append_round, get_round
from test_defense import snapshot
from test_reactions import CHI, PON

HAND = "147m258p369s12345z"
MODEL_ID = "jade-throne-ppo-100000"


class Policy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, RIICHI_STATE_DIR=folder.name)
        env.start()
        self.addCleanup(env.stop)

    def test_export_and_training_manifest(self):
        path = Path(__file__).parent/"simulation/ppo"
        p = human_rl.model()
        meta = json.loads((path/"ppo.json").read_text())
        updates = [json.loads(line) for line in (path/"updates.jsonl").read_text().splitlines()]
        self.assertEqual(hashlib.sha256(human_rl.MODEL.read_bytes()).hexdigest(), meta["sha256"])
        self.assertEqual(p["hands"], 100000)
        self.assertEqual(meta["counts"]["hands"], p["hands"])
        self.assertEqual(len(updates), meta["updates"])
        self.assertEqual(sum(r["batch"]["hands"] for r in updates), p["hands"])
        self.assertEqual(sum(r["batch"]["decisions"] for r in updates), meta["counts"]["decisions"])
        self.assertGreater(meta["actor_shift_l2"],0)
        self.assertLess(max(r["max_logp_error"] for r in updates), 1e-4)
        self.assertEqual(meta["bc_sha256"],json.loads((path/"pretrain.json").read_text())["sha256"])
        self.assertEqual(meta["bc_sha256"],hashlib.sha256((path/"bc.npz").read_bytes()).hexdigest())

    def test_paired_holdout_matches_exported_totals(self):
        from style_trials import jobs
        folder = Path(__file__).parent/"simulation/ppo"
        summary = json.loads((folder/"summary.json").read_text())
        with gzip.open(folder/"pairs.jsonl.gz","rt") as stream:
            rows = list(map(json.loads,stream))
        self.assertEqual(len(rows),20000)
        for row,(game,_) in zip(rows,jobs(1000,67400000,[],expanded=True),strict=True):
            self.assertEqual({k:row[k] for k in game},dict(game,opponents=list(game["opponents"])))
        for group,key,report_key in (("all","before","before"),("all","after","after"),
                                    ("pretrain_vs_ppo","pretrain","before"),
                                    ("pretrain_vs_ppo","after","after")):
            sample = rows if group=="all" else rows[:2400]
            arm = [r[key] for r in sample]
            report = summary[group][report_key]
            self.assertEqual(summary[group]["pairs"],len(arm))
            self.assertEqual(sum(r["hands"] for r in arm),report["hands"])
            for metric,rate in (("deal_in","deal_in_pct"),("win","win_pct")):
                self.assertAlmostEqual(100*sum(r[metric] for r in arm)/report["hands"],report[rate],places=5)
            ranks = [r["rank"] for r in arm]
            self.assertEqual([ranks.count(i) for i in range(1,5)],report["counts"])
            self.assertAlmostEqual(sum(ranks)/len(arm),report["avg_rank"],places=5)

    def test_separate_actor_and_permutation(self):
        base = start_round(HAND, strategy="human")["analysis"]
        self.assertNotIn("rl_policy",base)
        with patch("human_policy.predict",side_effect=AssertionError("old actor used")):
            a = start_round(HAND, strategy="human_rl")["analysis"]
            b = start_round("12345z369s258p147m", strategy="human_rl")["analysis"]
        self.assertEqual(a["recommended_discard"],b["recommended_discard"])
        self.assertEqual(a["human_model"]["top"],b["human_model"]["top"])
        self.assertEqual(a["rl_policy"]["mode"],"greedy")
        self.assertGreater(a["rl_policy"]["choices"],1)
        self.assertEqual(a["rl_policy"]["id"],MODEL_ID)
        self.assertEqual(a["human_model"]["top"][0]["discard"],a["recommended_discard"])
        self.assertEqual(a["decision"]["expected_loss"],a["candidates"][0]["expected_loss"])
        self.assertEqual(a["decision"]["selected_ukeire"],a["candidates"][0]["ukeire"])
        self.assertEqual({r["discard"]:r["improving"] for r in a["candidates"]},
                         {r["discard"]:r["improving"] for r in base["candidates"]})
        self.assertEqual(start_round(HAND,strategy="human")["analysis"],base)

    def test_state_increment_switch_and_replay(self):
        r = start_round("12356m456p78s112z", strategy="human_rl")
        key = r["round_id"]
        self.assertNotIn("rl_policy",r["analysis"])
        response = append_round(key,0,draw="3z",opponents=Opponents(left={"river":"4m"}))
        again = append_round(key,0,draw="3z",opponents=Opponents(left={"river":"4m"}))
        self.assertTrue(again["replayed"])
        self.assertEqual(response["analysis"],again["analysis"])
        self.assertEqual(response["analysis"]["rl_policy"]["id"], MODEL_ID)
        self.assertEqual(get_round(key)["state"]["strategy"],"human_rl")
        self.assertNotIn("rl_policy",append_round(key,1,strategy="human")["analysis"])
        self.assertEqual(append_round(key,2,strategy="human_rl")["analysis"],response["analysis"])

    def test_locks_and_legal_calls(self):
        for hand,params in [(HAND,dict(my_riichi=True)),("123m456p789s11122z",{})]:
            a=start_round(hand,strategy="human_rl",**params)["analysis"]
            self.assertNotIn("recommended_discard",a)
            self.assertNotIn("rl_policy",a)
        with self.assertRaisesRegex(ValueError,"只支持四麻"):
            start_round("19m258p369s123456z",players=3,strategy="human_rl")
        for hand,tile,action in [(CHI,"5m","chi"),(PON,"5z","pon")]:
            key=start_round(hand,strategy="human_rl")["round_id"]
            r=append_round(key,0,opponents=Opponents(left={"river":tile}))
            self.assertEqual(r["reaction"]["action"],action)
        a=start_round(HAND,strategy="human_rl",remaining_tiles=8,
                      opponents=Opponents(left={"river":"1m","riichi":True}))["analysis"]
        self.assertEqual(a["recommended_discard"],"1m")
        self.assertEqual(a["rl_policy"]["mode"],"constrained")

    def test_no_hidden_tiles_in_policy(self):
        import rounds
        st = snapshot(2)
        st["strategy"]="human_rl"
        known,_ = rounds.inspect(st)
        first=rounds.evaluate(st,known,set(),policy=rounds.POLICY)
        st["seats"]["opposite"]["hand"]=["6m","8p"]
        self.assertEqual(rounds.evaluate(st,known,set(),policy=rounds.POLICY),first)
        self.assertEqual(first["recommended_discard"],"8p")
        self.assertEqual(first["rl_policy"]["choices"],1)

    def test_open_route_and_red_identity(self):
        a=start_round("234m406p067s31p",my_melds=["345s"],strategy="human_rl")["analysis"]
        self.assertIn(a["recommended_discard"],[c["discard"] for c in a["candidates"]])
        self.assertEqual(INDEX["0p"],INDEX["5p"])
        self.assertEqual(a["yaku_paths"]["stage"],"open_tenpai")


class Wire(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        with tempfile.TemporaryDirectory() as path:
            server=StdioServerParameters(command=sys.executable,
                args=["-B",str(Path(__file__).resolve().with_name("server.py"))],
                env={"RIICHI_STATE_DIR":path})
            async with connect(server) as client:
                schemas={t.name:t.inputSchema for t in (await client.list_tools()).tools}
                for name in ("start_round","append_round"):
                    self.assertIn("human_rl",json.dumps(schemas[name]["properties"]["strategy"]))
                response=await client.call_tool("start_round",dict(hand=HAND,strategy="human_rl"))
                self.assertFalse(response.isError)
                a=response.structuredContent
                self.assertEqual(a["analysis"]["rl_policy"]["id"],MODEL_ID)
                change=await client.call_tool("append_round",dict(round_id=a["round_id"],revision=0,
                    my_river=a["analysis"]["recommended_discard"],draw="8m"))
                self.assertFalse(change.isError)
                self.assertEqual(change.structuredContent["analysis"]["rl_policy"]["id"],MODEL_ID)

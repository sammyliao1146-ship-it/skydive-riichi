import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from calculator import INDEX
from round_strategy import risk
from rounds import Opponents, TTL
from server import start_round, append_round, get_round, end_round

WAIT = "123m456p789s1122z"
DRAW = "123m456p789s11223z"


class RoundTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, RIICHI_STATE_DIR=temp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_separate_inputs(self):
        a = start_round(WAIT, my_river="1z", opponents=Opponents(
            left={"river":"1z"}, opposite={"hand":"2z"}, right={"river":"2z"}))
        self.assertEqual(a["analysis"]["ukeire"], 0)
        self.assertEqual(a["analysis"]["own_discard_waits"], ["1z"])
        self.assertEqual(a["river_lengths"], {"me":1, "left":1, "opposite":0, "right":1})
        key = a["round_id"]
        b = append_round(key, 0, opponents=Opponents(opposite={"river":"2z"}))
        self.assertEqual(b["analysis"]["ukeire"], 0)
        self.assertEqual(get_round(key)["state"]["seats"]["opposite"]["hand"], [])

    def test_append_retry_and_identical_discards(self):
        key = start_round(DRAW, opponents=Opponents(left={"river":"2m"}))["round_id"]
        args = dict(my_river="3z", draw="7s", opponents=Opponents(
            left={"river":"2m"}, opposite={"river":"7z"}, right={"river":"8m"}))
        a = append_round(key, 0, **args)
        self.assertEqual(a["revision"], 1)
        self.assertTrue(append_round(key, 0, **args)["replayed"])
        with self.assertRaises(ValueError):
            append_round(key, 0, draw="9s")
        append_round(key, 1, opponents=Opponents(left={"river":"2m"}))
        board = get_round(key)["state"]["seats"]
        self.assertEqual(board["left"]["river"], ["2m"] * 3)
        self.assertEqual(board["me"]["river"], ["3z"])
        self.assertEqual(board["me"]["hand"][-1], "7s")
        self.assertEqual(board["right"]["river"], ["8m"])
        self.assertEqual(board["opposite"]["river"], ["7z"])

    def test_concurrency_and_atomicity(self):
        key = start_round(WAIT)["round_id"]
        def send(_):
            return append_round(key, 0, opponents=Opponents(left={"river":"1z"}))
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(r["replayed"] for r in pool.map(send, range(2))), [False,True])
        with self.assertRaises(ValueError):
            append_round(key, 1, draw="3z", opponents=Opponents(right={"river":"11z"}))
        self.assertEqual(get_round(key)["revision"], 1)
        self.assertEqual(get_round(key)["analysis"]["ukeire"], 3)

    def test_claimed_discard_and_kakan(self):
        key = start_round(WAIT, opponents=Opponents(left={"river":"5z"}))["round_id"]
        call = {"tiles":"555z","from_seat":"left","river_index":0}
        a = append_round(key, 0, opponents=Opponents(right={"melds":[call]}))
        self.assertEqual(a["analysis"]["claimed_discards"], 1)
        append_round(key, 1, opponents=Opponents(right={"kakan":"5z"}))
        self.assertEqual(get_round(key)["state"]["seats"]["right"]["melds"][0]["tiles"], "555z5z")
        self.assertEqual(get_round(key)["analysis"]["risk_by_tile"]["1m"]["left"], "unknown")
        with self.assertRaises(ValueError):
            append_round(key, 2, opponents=Opponents(opposite={"melds":[call]}))
        with self.assertRaises(ValueError):
            append_round(key, 2, opponents=Opponents(left={"river":"5z"}))

    def test_own_chi(self):
        key = start_round("12m456p789s11223z")["round_id"]
        a = append_round(key, 0, hand="456p789s11223z",
                         opponents=Opponents(left={"river":"3m"}),
                         my_melds=[{"tiles":"123m","from_seat":"left","river_index":0}])
        self.assertEqual(a["analysis"]["recommended_discard"], "3z")
        self.assertEqual(append_round(key, 1, my_river="3z")["analysis"]["ukeire"], 4)

    def test_value_and_automatic_defense(self):
        a = start_round(WAIT, seat="2z", round_wind="1z")
        self.assertEqual(a["analysis"]["ordinary_tsumo_if_drawn"]["2z"]["total"], 2700)
        b = start_round("147m258p369s12345z", opponents=Opponents(
                        left={"river":"1m","riichi":True}), remaining_tiles=12)
        self.assertEqual(b["analysis"]["strategy"], "defense")
        self.assertEqual(b["analysis"]["recommended_discard"], "1m")

    def test_common_safe_and_riichi(self):
        a = start_round(DRAW, opponents=Opponents(left={"riichi":True,"river":"12m"},
                        opposite={"riichi":True,"river":"1m"}, right={"river":"3z"}),
                        strategy="defense", dora_indicators="4p", scores=[21000,22000,33000,24000])
        analysis = a["analysis"]
        self.assertEqual(analysis["recommended_discard"], "1m")
        self.assertEqual(analysis["genbutsu_for"], ["left", "opposite"])
        self.assertEqual(analysis["rank"], 4)
        self.assertEqual(analysis["dora_in_hand"], 1)
        self.assertEqual(analysis["risk_by_tile"]["3z"]["right"], "genbutsu")
        self.assertNotIn("recommended_discard", start_round(DRAW, my_riichi=True)["analysis"])

    def test_suji_and_wall(self):
        known = [0] * 34
        self.assertEqual(risk(0, [3], known)[0], "suji")
        self.assertEqual(risk(3, [0], known)[0], "partial_suji")
        self.assertEqual(risk(0, [2], known)[0], "early_outside")
        known[1] = 4
        self.assertEqual(risk(0, [], known)[0], "wall")
        self.assertEqual(risk(INDEX["0m"], [INDEX["5m"]], known)[0], "genbutsu")

    def test_sanma(self):
        a = start_round("19m19p19s1234567z", players=3, my_nuki="4z",
                        opponents=Opponents(right={"nuki":"4z"}))
        self.assertEqual(a["analysis"]["ukeire"], 37)
        with self.assertRaises(ValueError):
            append_round(a["round_id"], 0, opponents=Opponents(opposite={"river":"1z"}))
        with self.assertRaises(ValidationError):
            Opponents(lfet={"river":"1m"})

    def test_end_expiry_and_separate_rounds(self):
        key = start_round(WAIT)["round_id"]
        other = start_round(DRAW)["round_id"]
        self.assertNotEqual(key, other)
        with self.assertRaises(ValueError):
            end_round(key, 1)
        end_round(key, 0)
        with self.assertRaises(ValueError):
            append_round(key, 0, draw="1m")
        self.assertEqual(get_round(other)["revision"], 0)
        with patch("rounds.time.time", return_value=10**11 + TTL), self.assertRaises(ValueError):
            get_round(other)


class ProtocolRound(unittest.IsolatedAsyncioTestCase):
    async def test_restart(self):
        with tempfile.TemporaryDirectory() as path:
            params = StdioServerParameters(command=sys.executable,
                args=[str(Path(__file__).resolve().with_name("server.py"))],
                env={"RIICHI_STATE_DIR":path})
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                a = await client.call_tool("start_round", {"hand":WAIT,"opponents":{"left":{"river":"1z"}}})
                key = a.structuredContent["round_id"]
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                b = await client.call_tool("append_round", {"round_id":key,"revision":0,
                    "opponents":{"left":{"river":"2z"},"right":{"river":"3s"}}})
                self.assertEqual(b.structuredContent["analysis"]["ukeire"], 2)
                c = await client.call_tool("get_round", {"round_id":key})
                self.assertEqual(c.structuredContent["state"]["seats"]["left"]["river"], ["1z","2z"])
                choice = await client.call_tool("consider_call", {
                    "round_id":key, "revision":1, "from_seat":"left", "river_index":1})
                self.assertEqual(choice.structuredContent["action"], "check_win_first")
                d = await client.call_tool("end_round", {"round_id":key,"revision":1})
                self.assertTrue(d.structuredContent["ended"])

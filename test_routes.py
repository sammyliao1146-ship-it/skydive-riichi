"""Yaku paths, kan lifecycle, rule gates and public-state checks."""
from collections import Counter
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

from mahjong.meld import Meld
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from calculator import INDEX, parse
from match_distribution import Match
from rounds import Call, Opponents
from server import (start_round, append_round, get_round, consider_call, consider_kan,
                    score_hand)
from simulate import LABELS
from style_game import Table

ANKAN = "1111z123456m78p22s"
KAKAN = "123456m78p22s5z"
DAI = "555z123456m78p22s"


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, RIICHI_STATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_actual_open_waits_score(self):
        for hand,tile,path in [
            ("11m222p333s22z33z9m","1m","toitoi"),
            ("11234678m22z33z9p","1m","honitsu"),
            ("11234678m22m55m9p","1m","chinitsu"),
            ("34m345p345s89m11z9p","5m","sanshoku_doujun"),
            ("12m456789m46p11z9s","3m","ittsu"),
            ("12m789s111p89p99s7z","3m","junchan"),
            ("12m789s111p89p22z7z","3m","chanta")]:
            with self.subTest(path=path):
                key = start_round(hand,opponents=Opponents(left={"river":tile}),seat="1z",
                                  round_wind="1z",remaining_tiles=26)["round_id"]
                decision = consider_call(key,0,"left",0)
                self.assertIn(path,decision["routes"])
                self.assertTrue(decision["yaku_waits"])
                update = decision["append_on_confirmation"]
                for win,v in decision["yaku_waits"].items():
                    self.assertIn(path,v["routes"])
                    score = score_hand(update["hand"]+win,win,"ron","1z","1z",
                                       melds=[update["my_melds"][0]["tiles"]])
                    self.assertEqual(score["status"],"scored")
                update["my_melds"] = [Call(**update["my_melds"][0])]
                after = append_round(**update)["analysis"]
                self.assertEqual(after["yaku_paths"]["waits"],decision["yaku_waits"])

    def test_open_yaku_waits_exclude_no_yaku_terminal(self):
        a = start_round("345p456s66p23s",my_melds=["345m"],my_river="1s")
        self.assertEqual(set(a["analysis"]["improving"]),{"1s","4s","7s"})
        y = a["analysis"]["yaku_paths"]
        self.assertEqual(set(y["waits"]),{"4s","7s"})
        self.assertTrue(y["own_discard_wait"])

    def test_ankan_then_replace_and_retry(self):
        start = start_round("111z123456m78p22s",dora_indicators="2z",my_riichi=True)
        key = start["round_id"]
        append_round(key,0,draw="1z",remaining_tiles=30)
        before = get_round(key)
        a = consider_kan(key,1)
        self.assertEqual(a["action"],"ankan")
        self.assertEqual(get_round(key),before)
        with self.assertRaises(ValueError):
            consider_kan(key,1,"7p")
        after = append_round(**a["append_on_confirmation"],dora_indicators="8s")
        self.assertEqual(after["analysis"]["status"],"await_draw")
        self.assertTrue(append_round(**a["append_on_confirmation"],dora_indicators="8s")["replayed"])
        with self.assertRaises(ValueError):
            consider_kan(key,1)
        self.assertEqual(append_round(key,2,draw="6p",remaining_tiles=29)["analysis"]["status"],
                         "complete_shape")
        state = get_round(key)["state"]
        self.assertEqual(state["dora_indicators"],["2z","8s"])
        self.assertTrue(state["seats"]["me"]["riichi"])

    def test_kan_limits_and_changed_wait(self):
        def check(hand=ANKAN,tile="1z",left=24,**kw):
            key = start_round(hand,remaining_tiles=left,**kw)["round_id"]
            return consider_kan(key,0,tile)
        self.assertEqual(check(left=0)["reason"],"last_tile")
        self.assertEqual(check(left=None)["reason"],"need_remaining_tiles")
        self.assertEqual(check(tile=None)["reason"],"need_confirmed_draw")
        self.assertEqual(check("11112222345m456s","1m",my_riichi=True)["action"],"pass")
        self.assertEqual(check(opponents=Opponents(right={"riichi":True}))["action"],"pass")
        self.assertEqual(check(last=True,scores=[32000,20000,25000,23000])["action"],"pass")
        self.assertEqual(check(dora_indicators="3456z")["reason"],"kan_limit_or_abort")
        self.assertEqual(check(dora_indicators="34567z")["reason"],"kan_limit_or_abort")

    def test_daiminkan_link_and_no_free_discard(self):
        key = start_round(DAI,opponents=Opponents(right={"river":"5z"}),remaining_tiles=30)["round_id"]
        action = consider_call(key,0,"right",0)
        self.assertEqual(action["action"],"daiminkan")
        self.assertEqual(action["indicator_timing"],"after_discard_or_before_next_kan")
        update = action["append_on_confirmation"]
        self.assertNotIn("my_river",update)
        update["my_melds"] = [Call(**update["my_melds"][0])]
        a = append_round(**update)
        self.assertEqual(a["analysis"]["claimed_discards"],1)
        self.assertEqual(a["analysis"]["status"],"await_draw")
        self.assertEqual(get_round(key)["state"]["seats"]["right"]["river"],["5z"])

    def test_kakan_and_robbery_score(self):
        key = start_round(KAKAN,my_melds=["555z"],remaining_tiles=37)["round_id"]
        a = consider_kan(key,0,"5z")
        self.assertEqual((a["action"],a["robbing_risk"]),("kakan","chankan"))
        append_round(**a["append_on_confirmation"])
        fixed = get_round(key)["state"]["seats"]["me"]["melds"]
        self.assertEqual([parse(m["tiles"]) for m in fixed],[["5z"]*4])
        h = "123m456p789s11z"
        self.assertIn("Chankan",score_hand(h,"1z","ron","1z","1z",melds=["222z"],chankan=True)["yaku"])
        self.assertIn("Rinshan Kaihou",score_hand(h,"1z","tsumo","1z","1z",melds=["2222z"],rinshan=True)["yaku"])
        for method,kw in (("tsumo",{"chankan":True}),("ron",{"rinshan":True}),("tsumo",{"rinshan":True})):
            with self.assertRaises(ValueError):
                score_hand(h,"1z",method,"1z","1z",melds=["222z"],**kw)

    def test_after_pon_and_sanma(self):
        key = start_round(DAI)["round_id"]
        append_round(key,0,hand=KAKAN,my_melds=["555z"],remaining_tiles=15)
        with self.assertRaises(ValueError):
            consider_kan(key,1,"5z")
        key = start_round("1111z123456s78p22s",players=3,remaining_tiles=19)["round_id"]
        with self.assertRaises(ValueError):
            consider_kan(key,0,"1z")


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_kan_through_stdio(self):
        with tempfile.TemporaryDirectory() as d:
            params = StdioServerParameters(command=sys.executable,
                args=[str(Path(__file__).with_name("server.py").resolve())],env={"RIICHI_STATE_DIR":d})
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                a = await client.call_tool("start_round",dict(hand=ANKAN,remaining_tiles=32))
                key = a.structuredContent["round_id"]
                k = await client.call_tool("consider_kan",dict(round_id=key,revision=0,drawn_tile="1z"))
                self.assertEqual(k.structuredContent["action"],"ankan")
                b = await client.call_tool("append_round",k.structuredContent["append_on_confirmation"])
                self.assertEqual(b.structuredContent["analysis"]["status"],"await_draw")


def arranged_table(placements):
    """Assign physical tiles without duplicates. Leave all unspecified slots random."""
    deck = list(range(136))
    random.Random(34212).shuffle(deck)
    wall = [None]*136
    for start,raw in placements:
        for j,t in enumerate(parse(raw)):
            tile = next(a for a in deck if LABELS[a]==t)
            deck.remove(tile)
            assert wall[start+j] is None
            wall[start+j] = tile
    for i,t in enumerate(wall):
        if t is None:
            wall[i] = deck.pop()
    assert len(set(wall))==136
    return Table(Match(8),["focus"]*4,wall,[Counter() for _ in range(4)])


class KanSimulation(unittest.TestCase):
    def test_rinshan_exclusively_from_dead_wall(self):
        t = arranged_table([(0,"111z123456m78p22s"),(52,"1z2z"),(135,"6p")])
        self.assertEqual(t.run(),("tsumo",True))
        self.assertEqual(t.step,1)
        self.assertEqual(t.indicators,[t.wall[122],t.wall[124]])
        self.assertEqual((t.stats[0]["ankan"],t.stats[0]["rinshan"]),(1,1))
        self.assertEqual(sum(t.match.scores),100000)

    def test_kakan_robbing_precedes_reveal(self):
        t = arranged_table([(0,"5m"),(13,"123m456p789s34m55z"),(80,"055m"),(122,"6z")])
        t.hands[0] = t.wall[:1]
        t.melds[0] = [Meld(Meld.PON,t.wall[80:83],opened=True)]
        t.fixed[0] = [parse("055m")]
        t.step = 23
        # Keep the focus on the confirmed waiting player.
        t.waits[2:] = [set(),set()]
        result = t.declare_kan(0,dict(action="kakan",tile="5m",consume=["5m"]))
        self.assertEqual(result,("ron",False))
        self.assertEqual(t.stats[1]["chankan"],1)
        self.assertEqual(t.melds[0][0].type,Meld.PON)
        self.assertEqual(t.kans,0)
        self.assertEqual(t.indicators,[t.wall[122]])

    def test_kokushi_can_rob_ankan(self):
        t = arranged_table([(0,"1111z"),(13,"19m19p19s2345677z"),(122,"6p")])
        t.step = 20
        t.waits[2:] = [set(),set()]
        self.assertEqual(t.declare_kan(0,dict(action="ankan",tile="1z",consume=["1z"]*4)),
                         ("ron",False))
        self.assertEqual(t.stats[1]["chankan"],1)
        self.assertEqual(t.kans,0)

    def test_open_kan_delayed_indicator_and_single_count(self):
        t = arranged_table([(0,DAI),(13,"5z"),(122,"1z3s6z")])
        t.step = 30
        t.ippatsu = [True]*4
        cut = t.hands[1].pop(0)
        t.seen.append("5z")
        t.rivers[1].append("5z")
        t.declare_kan(0,dict(action="daiminkan",consume=["5z"]*3,shanten_before_rinshan=0),
                      source=1,cut=cut)
        self.assertFalse(any(t.ippatsu))
        state,known = t.public(0)
        self.assertEqual(known[INDEX["5z"]],4)
        self.assertEqual(state["dora_indicators"],["1z"])
        self.assertTrue(t.pending_dora)
        t.reveal()
        state,known = t.public(0)
        self.assertEqual(state["dora_indicators"],["1z","6z"])
        self.assertEqual(known[INDEX["6z"]],1)
        self.assertFalse(t.pending_dora)

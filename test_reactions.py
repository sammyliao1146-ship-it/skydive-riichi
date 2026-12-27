"""Skydive reacts only to new, unclaimed discards and actual draws."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from server import start_round, append_round, get_round, consider_call, consider_kan
from rounds import Opponents, Call
from local_human import Local
from test_watch import live


CHI = "34m345p456s66p239s"
PON = "123m456p78s1155z9p"
DAI = "555z123456m78p22s"


class Reactions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ,RIICHI_STATE_DIR=folder.name)
        env.start()
        self.addCleanup(env.stop)

    def start(self, hand, **kw):
        result = start_round(hand,strategy="human",**kw)
        self.assertNotIn("reaction",result)
        return result["round_id"]

    def test_seat_hand_and_option(self):
        for hand,source,t,action,consume in [
            (CHI,"left","5m","chi",["3m","4m"]), (CHI,"opposite","5m","pass",[]),
            (CHI,"right","5m","pass",[]), (PON,"left","5z","pon",["5z"]*2),
            (PON,"right","5z","pon",["5z"]*2), (PON,"opposite","5z","pon",["5z"]*2),
            ("56p345m456s66m239s","left","7p","chi",["5p","6p"]),
            ("77p345m456s66m239s","left","7p","pon",["7p","7p"]),
            ("06p345m456s66m239s","left","7p","chi",["0p","6p"]),
            ("123m456p789s1122z","opposite","1z","check_win_first",[])]:
            with self.subTest(source=source,hand=hand):
                key=self.start(hand,opponents=Opponents(**{source:dict(river=t)}))
                delta=Opponents(**{source:dict(river=t)})
                a=append_round(key,0,opponents=delta)
                decision=a["reaction"]
                self.assertEqual(decision,consider_call(key,1,source,1))
                self.assertEqual((decision["action"],decision.get("consume",[])),(action,consume))
                self.assertEqual(decision["river_index"],1)
                if source!="left":
                    self.assertNotIn("chi",decision.get("options",[]))
                self.assertNotIn("reaction",get_round(key))
                self.assertNotIn("reaction",append_round(key,0,opponents=delta))
                self.assertFalse(get_round(key)["state"]["seats"]["me"]["melds"])

    def test_ambiguous_claimed_and_locked(self):
        key=self.start(PON)
        both=Opponents(left={"river":"4p"},right={"river":"5z"})
        r=append_round(key,0,opponents=both)["reaction"]
        self.assertEqual(r["action"],"verify_source")
        self.assertCountEqual(r["sources"],["right","left"])
        self.assertNotIn("append_on_confirmation",r)
        self.assertEqual(consider_call(key,1,"right",0)["action"],"pon")
        key=self.start(CHI)
        link=Call(tiles="555m",from_seat="left",river_index=0)
        a=append_round(key,0,opponents=Opponents(left={"river":"5m"},right={"melds":[link]}))
        self.assertNotIn("reaction",a)
        for args in [{"my_riichi":True},{"remaining_tiles":0}]:
            key=self.start(PON)
            a=append_round(key,0,opponents=Opponents(right={"river":"5z"}),**args)
            self.assertEqual(a["reaction"]["action"],"pass")
        key=self.start(PON+"1s")
        self.assertNotIn("reaction",append_round(key,0,opponents=Opponents(right={"river":"5z"})))

    def test_actual_kan_and_supplement(self):
        key=self.start(DAI,remaining_tiles=34)
        a=append_round(key,0,opponents=Opponents(opposite={"river":"5z"}))
        self.assertEqual(a["reaction"]["action"],"need_remaining_tiles")
        self.assertNotIn("append_on_confirmation",a["reaction"])
        b=append_round(key,1,remaining_tiles=33)
        self.assertEqual(b["reaction"]["action"],"daiminkan")
        self.assertEqual(b["reaction"]["river_index"],0)
        self.assertEqual(b["river_lengths"]["opposite"],1)
        for hand,melds,draw,action in [("111z123456m78p22s",[],"1z","ankan"),
                                         ("123456m78p22s",["555z"],"5z","kakan")]:
            key=self.start(hand,my_melds=melds)
            r=append_round(key,0,draw=draw,remaining_tiles=35)
            self.assertEqual(r["reaction"],consider_kan(key,1))
            self.assertEqual(r["reaction"]["action"],action)
            self.assertNotIn("reaction",append_round(key,1,remaining_tiles=34))
        key=self.start("111z123456m78p22s")
        self.assertEqual(append_round(key,0,draw="1z")["reaction"]["action"],"need_remaining_tiles")
        self.assertEqual(append_round(key,1,remaining_tiles=35)["reaction"]["action"],"ankan")
        key=self.start(DAI)
        append_round(key,0,opponents=Opponents(right={"river":"5z"}))
        append_round(key,1,opponents=Opponents(left={"river":"1s"}))
        self.assertNotIn("reaction",append_round(key,2,remaining_tiles=25))

    def test_local_confirm_dismiss_and_supersede(self):
        asyncio.run(self.client_steps())

    async def client_steps(self):
        params=StdioServerParameters(command=sys.executable,args=["-B",str(Path(__file__).with_name("server.py"))],
                                    env={"RIICHI_STATE_DIR":os.environ["RIICHI_STATE_DIR"],"RIICHI_CLIENT_SNAPSHOT":"1"})
        async with stdio_client(params) as io, ClientSession(*io) as client:
            await client.initialize()
            local=Local(client)
            async def run(**req):
                return await local.handle(req)
            await run(hand=PON,**live())
            turn=await run(**live(right="5z"))
            self.assertEqual(turn["action"],"pon")
            self.assertIn("下家打白",turn["summary"])
            self.assertIn("九筒",turn["summary"])
            self.assertEqual(turn["current"]["me.melds"],"")
            self.assertNotIn("reaction",await run(**live(right="5z")))
            token=turn["reaction"]["id"]
            with self.assertRaises(ValueError):
                await run(op="confirm",revision=1,decision_id="expired")
            after=await run(op="confirm",revision=1,decision_id=token)
            self.assertEqual(after["claimed"],1)
            self.assertEqual(after["current"]["me.river"],"9p")
            self.assertEqual(after["current"]["me.melds"],"5z5z5z")
            self.assertEqual(after["current"]["right.river"],"")
            self.assertEqual(len(after["current"]["hand"]),20)
            with self.assertRaises(ValueError):
                await run(op="confirm",revision=1,decision_id=token)
            again=await run(**live())
            self.assertEqual(again["revision"],2)
            await run(op="end")
            await run(hand=CHI)
            a=await run(boxes={"left":{"river":"5m"}},increment=True,revision=0)
            self.assertEqual(a["action"],"chi")
            b=await run(op="dismiss",decision_id=a["reaction"]["id"],revision=1)
            self.assertEqual(b["revision"],1)
            self.assertEqual(b["current"],a["current"])
            with self.assertRaises(ValueError):
                await run(op="confirm")
            c=await run(opponents={"left":{"river":"5m"}})
            await run(opponents={"right":{"river":"4z"}})
            with self.assertRaises(ValueError):
                await run(op="confirm",decision_id=c["reaction"]["id"],revision=3)
            await run(op="end")
            await run(hand=DAI)
            a=await run(**live(left="2p",right="5z"))
            self.assertEqual(a["action"],"verify_source")
            a=await run(op="call",from_seat="right",revision=1)
            self.assertEqual(a["action"],"need_remaining_tiles")
            b=await run(remaining_tiles=28)
            self.assertEqual((b["action"],b["reaction"]["from_seat"]),("daiminkan","right"))
            self.assertEqual(b["river_lengths"]["right"],1)
            await run(op="end")
            await run(hand=DAI)
            a=await run(**live(right="5z"))
            self.assertEqual(a["action"],"need_remaining_tiles")
            b=await run(remaining_tiles=28)
            self.assertEqual(b["action"],"daiminkan")
            self.assertNotIn("discard",b)
            c=await run(op="confirm",decision_id=b["reaction"]["id"],revision=2)
            self.assertIn("岭上牌",c["summary"])
            self.assertEqual(c["current"]["me.melds"],"5z5z5z5z")
            self.assertEqual(c["current"]["me.river"],"")
            self.assertEqual(c["claimed"],1)

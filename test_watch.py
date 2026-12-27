"""Integration tests with the actual stdio server and an isolated local round."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from local_human import Local

HAND = "12356m456p78s1123z"


def live(left="", opposite="", right="", meld="", mark=0, ready=()):
    boxes = {name:dict(river=value or "无",melds="无")
             for name,value in zip(("left","opposite","right"),(left,opposite,right))}
    marks = {name:[] for name in boxes}
    if meld:
        boxes["left"]["melds"] = meld
        marks["left"] = [mark]
    return dict(boxes=boxes,watch=dict(marks=marks,ready=list(ready)))


class Watch(unittest.TestCase):
    def test_live_manual_and_corrections(self):
        asyncio.run(self.run_rounds())

    async def run_rounds(self):
        with tempfile.TemporaryDirectory() as path:
            params=StdioServerParameters(command=sys.executable,args=["-B",str(Path(__file__).with_name("server.py"))],
                                         env={"RIICHI_STATE_DIR":path,"RIICHI_CLIENT_SNAPSHOT":"1"})
            async with stdio_client(params) as io, ClientSession(*io) as client:
                await client.initialize()
                local=Local(client)
                async def run(**req):
                    return await local.handle(req)
                first=await run(hand=HAND,**live("4m","9p","5m",ready=["right"]))
                self.assertEqual(first["model"],"jade-throne-2019-v2")
                self.assertEqual(first["threats"],["right"])
                self.assertIn("下家立直",first["caution"])
                self.assertIn("下家 现物",first["risk_rows"]["5m"])
                self.assertNotIn("5m",first["risky"])
                self.assertIn("3z",first["risky"])
                self.assertIn("上家 筋",first["risk_rows"]["1m"])
                same=await run(**live("4m","9p","5m",ready=["right"]))
                self.assertEqual((same["revision"],same["tool"]),(0,"get_round"))
                second=await run(**live("44m","9p","5m",ready=["right"]))
                self.assertEqual(second["river_lengths"]["left"],2)
                with self.assertRaises(ValueError):
                    await run(**live("4m","9p","5m"))
                with self.assertRaises(ValueError):
                    await run(**live("34m","9p","5m"))
                third=await run(**live("44m","","5m","999p",ready=["right"]))
                self.assertEqual(third["claimed"],1)
                self.assertEqual(third["current"]["opposite.river"],"")
                self.assertEqual(third["river_lengths"]["opposite"],1)
                self.assertEqual(third["revision"],2)
                repeat=await run(**live("44m","","5m","999p",ready=["right"]))
                self.assertEqual(repeat["revision"],2)
                four=await run(**live("44m","6m","5m","9999p",ready=["right"]))
                self.assertEqual(four["claimed"],1)
                self.assertEqual(four["revision"],3)
                with self.assertRaises(ValueError):
                    await run(**live("44m","6m","5m","999p"))
                with self.assertRaises(ValueError):
                    await run(**live("44m","6m","5m","9999p",ready=["left"]))
                key=local.key
                updates=four["current"].copy()
                updates.update({"left.river":"9m", "opposite.river":"3p", "hand":"12356m456p78s1111z"})
                fixed=await run(op="correct",revision=3,current=updates)
                self.assertEqual(local.key,key)
                self.assertEqual(fixed["revision"],4)
                self.assertEqual(fixed["claimed"],1)
                self.assertEqual(fixed["current"]["left.river"],"9m")
                self.assertEqual(fixed["current"]["opposite.river"],"3p")
                self.assertEqual(fixed["current"]["hand"].count("1z"),4)
                self.assertEqual((await run(op="correct",revision=4,current=updates))["revision"],4)
                with self.assertRaises(ValueError):
                    await run(op="correct",revision=3,current=updates)
                with self.assertRaises(ValueError):
                    await run(op="correct",revision=4,current={**updates,"left.river":"1z"})
                self.assertEqual((await run(op="get"))["current"],fixed["current"])
                fifth=await run(revision=4,increment=True,boxes={"left":{"river":"9m"}})
                self.assertEqual(fifth["current"]["left.river"],"9m9m")
                with self.assertRaises(ValueError):
                    await run(revision=4,increment=True,boxes={"left":{"river":"9m"}})
                again=await run(**live("99m","3p","5m","9999p",ready=["right"]))
                self.assertEqual(again["revision"],5)
                await run(op="end")
                await run(hand=HAND,**live("","9p",""))
                with self.assertRaises(ValueError):
                    await run(**live("","9p","","999p"))
                linked=await run(increment=True,revision=0,boxes={"left":{"melds":"999p@对家"}})
                self.assertEqual(linked["claimed"],1)
                self.assertEqual(linked["current"]["opposite.river"],"")
                await run(op="end")
                await run(hand=HAND,**live())
                new=await run(**live("1m","2p","","456s"))
                self.assertEqual(new["claimed"],0)
                self.assertEqual(new["current"]["left.melds"],"456s")
                await run(op="end")
                await run(hand=HAND,my_river="9p",**live())
                linked=await run(**live(meld="999p",mark=2))
                self.assertEqual(linked["claimed"],1)
                self.assertEqual(linked["current"]["me.river"],"")
                await run(op="end")

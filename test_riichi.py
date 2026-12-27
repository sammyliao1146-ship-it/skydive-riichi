import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from calculator import analyze, score
from server import original

HAND = "123m456p789s1122z"
DRAW = "123m456p789s11223z"
WIN = "123m456p789s11222z"


class CalculatorTest(unittest.TestCase):
    def test_visible(self):
        a = analyze(HAND, visible="1z", threat_river="22z")
        self.assertEqual((a["shanten"], a["improving"], a["ukeire"]), (0, {"1z": 1}, 1))
        self.assertEqual(analyze(HAND, visible="1122z")["ukeire"], 0)

    def test_discard(self):
        a = analyze(DRAW)
        self.assertEqual(a["recommended_discard"], "3z")
        self.assertEqual(a["candidates"][0]["ukeire"], 4)
        one = next(c for c in a["candidates"] if c["discard"] == "1m")
        self.assertEqual(one["improving"]["1m"], 3)

    def test_defense(self):
        a = analyze(DRAW, strategy="defense", threat_river="1m")
        self.assertEqual(a["recommended_discard"], "1m")
        self.assertTrue(a["candidates"][0]["genbutsu"])
        self.assertTrue(analyze(DRAW, strategy="defense", threat_river="7z")["defense_fallback"])

    def test_melds(self):
        a = analyze("123p789s1122z", 3, melds=["555z"])
        self.assertEqual(a["ukeire"], 4)
        a = analyze("123p789s1122z", melds=["ankan:5555z"])
        self.assertEqual(a["shanten"], 0)
        self.assertEqual(analyze("11z", melds=["123m","123p","111s","777z"])["shanten"], -1)

    def test_special(self):
        self.assertEqual(analyze("19m19p19s1234567z", 3)["ukeire"], 39)
        self.assertEqual(analyze("1122m3344p5566s7z")["improving"], {"7z": 3})
        self.assertEqual(analyze(WIN)["status"], "complete_shape")

    def test_invalid(self):
        for kw in [dict(hand="123z"), dict(hand=HAND, players=3),
                   dict(hand=HAND, visible="111z"), dict(hand=HAND, visible="00p"),
                   dict(hand=HAND, strategy="defense"), dict(hand=HAND+"0z"),
                   dict(hand=HAND+"8z"), dict(hand=HAND+"?"),
                   dict(hand="123p789s1122z", players=3, melds=["123s"]),
                   dict(hand="123p789s1122z", melds=["89m1p"]),
                   dict(hand="123p789s1122z", melds=["ankan:555z"])]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                analyze(**kw)

    def test_score(self):
        a = score(WIN, "2z", "ron", "2z", "1z")
        self.assertEqual((a["han"], a["fu"], a["points"]["total"]), (1, 40, 1300))
        a = score(WIN, "2z", "tsumo", "2z", "1z", honba=2, sticks=1)
        self.assertEqual(a["points"]["total"], 4300)
        a = score("123m456p789s11z", "1z", "ron", "2z", "1z", ["222z"])
        self.assertEqual(a["points"]["total"], 1000)

    def test_no_yaku_and_dora(self):
        a = score("123m456p789s11333z", "3z", "ron", "2z", "1z", dora_indicators="2z")
        self.assertEqual(a["status"], "no_yaku")
        a = score(WIN.replace("5", "0"), "2z", "ron", "2z", "1z")
        self.assertEqual(a["han"], 2)
        a = score(WIN, "2z", "ron", "2z", "1z", riichi=True,
                  dora_indicators="1z", ura_indicators="4p")
        self.assertEqual(a["han"], 6)

    def test_original_scope(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, RIICHI_SOURCE_DIR=folder):
            self.assertIsNone(original("ai"))
            path = Path(folder)
            (path / "ai.md").write_text("old guide")
            self.assertEqual(original("ai"), "old guide")
            (path / "hu.md").symlink_to(path / "ai.md")
            self.assertIsNone(original("hu"))


class ProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        params = StdioServerParameters(command=sys.executable,
                                       args=[str(Path(__file__).resolve().with_name("server.py"))])
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            self.assertEqual({t.name for t in tools}, {"read_guide", "analyze_hand", "score_hand", "consider_call", "consider_kan", "start_round", "append_round", "get_round", "correct_round", "end_round"})
            self.assertEqual({t.name for t in tools if t.annotations.readOnlyHint}, {"read_guide", "analyze_hand", "score_hand", "consider_call", "consider_kan", "get_round"})
            uris = {str(r.uri) for r in (await client.list_resources()).resources}
            for topic in ("rules", "strategy", "examples", "rounds"):
                uri = "riichi://guide/" + topic
                self.assertIn(uri, uris)
                doc = (await client.read_resource(uri)).contents[0].text
                reply = await client.call_tool("read_guide", {"topic":topic})
                self.assertEqual(doc, reply.structuredContent["text"])
            for name, args in [("read_guide", {"topic":"../../etc/passwd"}),
                               ("analyze_hand", {"hand":"1m"}),
                               ("score_hand", dict(hand=WIN, win_tile="2z", method="ron",
                                                   seat="2z", round_wind="1z", players=3))]:
                self.assertTrue((await client.call_tool(name, args)).isError)
            result = await client.call_tool("analyze_hand", {"hand":DRAW})
            self.assertEqual(result.structuredContent["recommended_discard"], "3z")
            result = await client.call_tool("score_hand", dict(hand=WIN, win_tile="2z",
                                            method="ron", seat="2z", round_wind="1z"))
            self.assertEqual(result.structuredContent["points"]["total"], 1300)


if __name__ == "__main__":
    unittest.main()

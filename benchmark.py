"""MCP latency gate: real subprocess, official SDK, deterministic inputs, no model calls."""

import argparse
import asyncio
import json
import math
import random
import sys
import tempfile
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from calculator import FACES


@asynccontextmanager
async def connect(params):
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        await client.list_tools()
        yield client


def cases(n):
    rng = random.Random(3603)
    for i in range(n):
        players = 3 if i % 4 == 0 else 4
        wall = [t for t in FACES if players == 4 or t not in FACES[1:8]] * 4
        rng.shuffle(wall)
        size = 13 if i % 5 == 0 else 14
        args = dict(players=players, hand="".join(wall[:size]),
                    visible="".join(wall[size:size + 15]))
        if i % 3 == 0:
            args.update(strategy="defense", threat_river="".join(wall[-8:]))
        yield args


async def call(client, name, args):
    start = perf_counter()
    async with asyncio.timeout(5):
        reply = await client.call_tool(name, args)
    elapsed = 1000 * (perf_counter() - start)
    if reply.isError or not reply.structuredContent:
        raise RuntimeError(str(reply.content)[:300])
    data = reply.structuredContent
    if name == "analyze_hand":
        if data["status"] == "compare_discards":
            assert data["candidates"][0]["discard"] == data["recommended_discard"]
        else:
            assert data["status"] in ("await_draw", "complete_shape")
    elif name == "score_hand":
        assert data["points"]["total"] == 1300
    else:
        assert data["available"] and data["text"]
    return elapsed


def stats(times):
    ordered = sorted(times)
    return {"n": len(times), **{f"p{p}_ms": round(ordered[math.ceil(len(times) * p / 100) - 1], 3)
                               for p in (50, 90, 99, 100)}}


async def round_workload(client):
    """30 separate four-player rounds, ten full cycles per round."""
    rng = random.Random(2103)
    starts, updates = [], []
    async def invoke(name, args):
        begin = perf_counter()
        async with asyncio.timeout(5):
            response = await client.call_tool(name, args)
        elapsed = 1000 * (perf_counter() - begin)
        if response.isError or not response.structuredContent:
            raise RuntimeError(str(response.content)[:250])
        return elapsed, response.structuredContent

    for _ in range(30):
        wall = list(FACES) * 4
        for _ in range(3):
            wall.remove("5z")
        rng.shuffle(wall)
        hand = [wall.pop() for _ in range(14)]
        elapsed, result = await invoke("start_round", {
            "hand":"".join(hand), "seat":"2z", "round_wind":"1z",
            "opponents":{"left":{"riichi":True, "river":wall.pop()},
                         "opposite":{"melds":["555z"]}, "right":{"river":wall.pop()}},
            "dora_indicators":wall.pop(), "scores":[25000]*4,
        })
        starts.append(elapsed)
        key = result["round_id"]
        for rev in range(10):
            cut = hand.pop(0)
            hand.append(wall.pop())
            elapsed, result = await invoke("append_round", {
                "round_id":key, "revision":rev, "my_river":cut, "draw":hand[-1],
                "opponents":{seat:{"river":wall.pop()} for seat in ("left","opposite","right")},
                "remaining_tiles":59 - rev * 4,
            })
            assert result["revision"] == rev + 1 and not result["replayed"]
            assert result["river_lengths"] == dict(me=rev+1,left=rev+2,opposite=rev+1,right=rev+2)
            assert result["analysis"]["status"] in ("complete_shape", "compare_discards")
            updates.append(elapsed)
        _, final = await invoke("get_round", {"round_id":key})
        assert final["state"]["seats"]["me"]["hand"] == hand
        _, done = await invoke("end_round", {"round_id":key,"revision":10})
        assert done["ended"]
    calls = []
    for i in range(60):
        pon = i%2 == 0
        source = "opposite" if pon else "left"
        _, start = await invoke("start_round", {
            "hand":"123m456p78s1155z9p" if pon else "34m345p456s66p239s",
            "opponents":{source:{"river":"5z" if pon else "5m"}},
            "seat":"2z", "round_wind":"1z", "last":True, "remaining_tiles":22,
        })
        elapsed, choice = await invoke("consider_call", dict(
            round_id=start["round_id"],revision=0,from_seat=source,river_index=0))
        assert choice["action"] == ("pon" if pon else "chi")
        calls.append(elapsed)
        _, updated = await invoke("append_round", choice["append_on_confirmation"])
        assert updated["analysis"]["claimed_discards"] == 1
        _, done = await invoke("end_round", {"round_id":start["round_id"],"revision":1})
        assert done["ended"]
    kans, daiminkan, routes, lookahead = [], [], [], []
    for i in range(60):
        kind,hand,melds = [
            ("ankan","1111z123456m78p22s",[]),
            ("kakan","123456m78p22s5z",["555z"]),
            ("daiminkan","555z123456m78p22s",[]),
        ][i%3]
        _, start = await invoke("start_round",dict(hand=hand, my_melds=melds,remaining_tiles=30,
            opponents={"left":{"river":"5z"}} if kind=="daiminkan" else {}))
        key = start["round_id"]
        args = dict(round_id=key,revision=0)
        if kind=="daiminkan":
            elapsed, response = await invoke("consider_call",dict(args,from_seat="left",river_index=0))
            daiminkan.append(elapsed)
        else:
            elapsed, response = await invoke("consider_kan",dict(args,drawn_tile="1z" if kind=="ankan" else "5z"))
            kans.append(elapsed)
        assert response["action"]==kind
        _, updated = await invoke("append_round",response["append_on_confirmation"])
        assert updated["analysis"]["status"]=="await_draw"
        _, updated = await invoke("append_round",dict(round_id=key,revision=1,draw="6p",remaining_tiles=29))
        assert updated["analysis"]["status"]=="complete_shape"
        await invoke("end_round",dict(round_id=key,revision=2))
    for i in range(30):
        hand,tile,route = [
            ("11234678m22z33z9p","1m","honitsu"),
            ("34m345p345s89m11z9p","5m","sanshoku_doujun"),
            ("12m456789m46p11z9s","3m","ittsu"),
        ][i%3]
        _, start = await invoke("start_round",dict(hand=hand,seat="1z",round_wind="1z",
                remaining_tiles=30,opponents={"left":{"river":tile}}))
        key = start["round_id"]
        elapsed, pick = await invoke("consider_call",dict(round_id=key,revision=0,
                                                          from_seat="left",river_index=0))
        assert route in pick["routes"]
        routes.append(elapsed)
        await invoke("end_round",dict(round_id=key,revision=0))
    samples = ["12356m456p78s1123z","12367m23488p4579s","34566m45678p2356s","3456m45678p11223s"]
    for hand in samples*10:
        elapsed, start = await invoke("start_round",dict(hand=hand,seat="2z",round_wind="1z",
                                                        remaining_tiles=40))
        assert "continuation_score" in start["analysis"]["candidates"][0]
        lookahead.append(elapsed)
        await invoke("end_round",dict(round_id=start["round_id"],revision=0))
    human_starts, human_updates = [], []
    for _ in range(30):
        wall = list(FACES) * 4
        rng.shuffle(wall)
        hand = [wall.pop() for _ in range(14)]
        elapsed, result = await invoke("start_round", dict(
            hand="".join(hand),seat="3z",round_wind="1z",strategy="human",
            dora_indicators=wall.pop(),scores=[25000]*4,remaining_tiles=67))
        key = result["round_id"]
        human_starts.append(elapsed)
        for rev in range(6):
            analysis = result["analysis"]
            if analysis["status"] == "complete_shape":
                break
            assert analysis["human_model"]["top"]
            cut = analysis["recommended_discard"]
            hand.remove(cut)
            hand.append(wall.pop())
            elapsed, result = await invoke("append_round",dict(
                round_id=key, revision=rev, my_river=cut, draw=hand[-1],
                opponents={s:dict(river=wall.pop()) for s in ("left","opposite","right")},
                remaining_tiles=63-4*rev))
            assert result["revision"] == rev+1
            human_updates.append(elapsed)
        await invoke("end_round",dict(round_id=key,revision=result["revision"]))
    return dict(start_round_human=human_starts, append_round_human=human_updates,
                start_round=starts, append_round=updates, consider_call=calls,
                consider_kan=kans, daiminkan=daiminkan, yaku_calls=routes,
                start_round_lookahead=lookahead)


async def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--registered", action="store_true", help="Use the installed Codex MCP entry")
    options = cli.parse_args()
    if options.registered:
        with (Path.home() / ".codex/config.toml").open("rb") as f:
            entry = tomllib.load(f)["mcp_servers"]["skydive-riichi"]
        params = StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"])
    else:
        params = StdioServerParameters(command=sys.executable,
                                       args=[str(Path(__file__).resolve().with_name("server.py"))])
    samples = list(cases(320))
    measurements = {}
    cold = []
    for hand in samples[:20]:
        start = perf_counter()
        async with connect(params) as client:
            await call(client, "analyze_hand", hand)
            cold.append(1000 * (perf_counter() - start))
    measurements["startup_init_list_first_hand"] = cold
    async with connect(params) as client:
        for size in (13, 14):
            measurements[f"hand_{size}"] = [
                await call(client, "analyze_hand", hand) for hand in samples[20:]
                if len(hand["hand"]) == size * 2]
        measurements["score"] = [
            await call(client, "score_hand", dict(hand="123m456p789s11222z", win_tile="2z",
                       method="ron", seat="2z", round_wind="1z")) for _ in range(60)]
        measurements["guide"] = [
            await call(client, "read_guide", {"topic": topic})
            for topic in ("rules", "strategy", "examples") * 10]
    # Never create test rounds in the user's own database.
    with tempfile.TemporaryDirectory() as folder:
        params.env = {**(params.env or {}), "RIICHI_STATE_DIR":folder}
        human_cold = []
        for i in range(20):
            params.env["RIICHI_STATE_DIR"] = str(Path(folder)/str(i))
            start = perf_counter()
            async with connect(params) as client:
                reply = await client.call_tool("start_round",dict(
                    hand="12356m456p78s1123z",strategy="human",seat="2z",round_wind="1z"))
                human_cold.append(1000*(perf_counter()-start))
                assert not reply.isError and reply.structuredContent["analysis"]["human_model"]["changed"]
        measurements["startup_init_list_first_human"] = human_cold
        params.env["RIICHI_STATE_DIR"] = folder
        async with connect(params) as client:
            measurements.update(await round_workload(client))
    print(json.dumps({k: stats(v) for k, v in measurements.items()}, indent=2))
    if any(stats(v)["p90_ms"] >= 1000 for v in measurements.values()):
        raise SystemExit("P90 must be strictly below 1000 ms for every workload")


if __name__ == "__main__":
    asyncio.run(main())

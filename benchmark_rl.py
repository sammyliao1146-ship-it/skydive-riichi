"""Matched local inference workloads. No writes to the ordinary MCP round database."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import random
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

from mcp import StdioServerParameters
from benchmark import connect, stats
from simulate import LABELS
from test_defense import FRAMES, request

MODES = ("human", "human_rl")


def workload():
    rng = random.Random(6780110)
    for i in range(30):
        wall = [LABELS[t] for t in rng.sample(range(136),136)]
        hold = [wall.pop() for _ in range(14)]
        initial = dict(hand="".join(hold), seat="1z", round_wind="1z",
                       dora_indicators=wall.pop(), scores=[25000]*4, remaining_tiles=69)
        steps = []
        for j in range(6):
            # Use the same scripted cuts on both arms, regardless of the recommendation.
            cut = hold.pop(rng.randrange(14))
            opponents = {k:dict(river=wall.pop()) for k in ("left","opposite","right")}
            if i%3 == 0 and j==4:
                opponents["opposite"]["riichi"] = True
            hold.append(wall.pop())
            steps.append(dict(my_river=cut, draw=hold[-1], opponents=opponents, remaining_tiles=65-4*j))
        yield initial, steps


async def timed(client, tool, args):
    started = perf_counter()
    response = await client.call_tool(tool, args)
    elapsed = 1000*(perf_counter()-started)
    if response.isError or not response.structuredContent:
        raise RuntimeError(str(response.content)[:500])
    return elapsed, response.structuredContent


def verify(mode, response):
    a = response["analysis"]
    if a["status"] == "complete_shape":
        return None
    assert a["status"] == "compare_discards" and a["human_model"]["top"]
    assert a["recommended_discard"] == a["candidates"][0]["discard"]
    assert ("rl_policy" in a) == (mode=="human_rl")
    if mode=="human_rl":
        assert a["rl_policy"]["id"] == "jade-throne-ppo-100000"
        assert a["recommended_discard"] == a["human_model"]["top"][0]["discard"]
    return a["recommended_discard"]


def direct():
    """Separate in-memory decision time and actor-only scoring, without SDK or disk I/O."""
    import human_policy
    import human_rl
    import rounds
    import server

    states = []
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,
            RIICHI_STATE_DIR=folder, RIICHI_CLIENT_SNAPSHOT="1"):
        for hand, steps in workload():
            initial = server.start_round(**hand, strategy="human")
            states.append(initial["state"])
            for rev,step in enumerate(steps):
                args = dict(step, opponents=rounds.Opponents(**step["opponents"]))
                states.append(server.append_round(initial["round_id"],rev,**args)["state"])

    result = {}
    for k, actor in zip(MODES, (human_policy,human_rl)):
        actor.model()
        score, total = [], []
        raw = actor.logits
        def measure(rows, params):
            start = perf_counter()
            logits = raw(rows, params)
            score.append(1000*(perf_counter()-start))
            return logits
        with patch.object(actor, "logits", measure):
            for state in states:
                start = perf_counter()
                r = rounds.response("snapshot",0,dict(state,strategy=k))
                total.append(1000*(perf_counter()-start))
                verify(k,r)
        result[k] = dict(decision=stats(total), scoring=stats(score))
    return result


async def check(server):
    samples = {k:{t:[] for t in ("cold","start","append","replay")} for k in MODES}
    first = dict(hand="147m258p369s12345z",seat="2z",round_wind="1z",remaining_tiles=52)
    changes = 0
    replay = {}
    with tempfile.TemporaryDirectory() as folder:
        def params(name):
            return StdioServerParameters(command=sys.executable,args=["-B",str(server)],
                    env={"RIICHI_STATE_DIR":str(Path(folder)/name)})
        for i in range(20):
            for k in MODES[::1 if i%2==0 else -1]:
                start = perf_counter()
                async with connect(params(k+str(i))) as client:
                    _, r = await timed(client,"start_round",dict(first,strategy=k))
                    samples[k]["cold"].append((perf_counter()-start)*1000)
                    verify(k, r)
                    if k=="human_rl":
                        assert r["analysis"]["rl_policy"]["choices"] > 1
        async with connect(params("warm")) as client:
            for i,(hand,steps) in enumerate(workload()):
                cuts = {}
                for k in MODES[::1 if i%2==0 else -1]:
                    elapsed, r = await timed(client, "start_round", dict(hand, strategy=k))
                    samples[k]["start"].append(elapsed)
                    cuts[k] = [verify(k,r)]
                    key = r["round_id"]
                    for rev, step in enumerate(steps):
                        elapsed, r = await timed(client,"append_round",dict(step, round_id=key, revision=rev))
                        samples[k]["append"].append(elapsed)
                        assert r["revision"] == rev+1
                        cuts[k].append(verify(k,r))
                    await timed(client,"end_round",dict(round_id=key, revision=len(steps)))
                changes += sum(a!=b for a,b in zip(*cuts.values(), strict=True))
            for i in range(30):
                for k in MODES[::1 if i%2==0 else -1]:
                    args = dict(request(FRAMES[i%3]), strategy=k)
                    elapsed, r = await timed(client, "start_round", args)
                    samples[k]["replay"].append(elapsed)
                    cut = verify(k,r)
                    item = replay.setdefault(str(i%3+2), {})
                    assert item.setdefault(k, cut) == cut
                    await timed(client,"end_round",dict(round_id=r["round_id"], revision=0))
    return dict(times={k:{name:stats(v) for name,v in s.items()} for k,s in samples.items()},
                in_process=direct(),
                different_recommendations=changes, common_inputs=210, replay_cuts=replay)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--server", type=Path, default=Path(__file__).with_name("server.py"))
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    result = asyncio.run(check(args.server.resolve()))
    print(json.dumps(result, indent=2))
    args.output.write_text(json.dumps(result,indent=2)+"\n")
    if any(x["p90_ms"] >= 1000 for arm in result["times"].values() for x in arm.values()):
        raise SystemExit("P90 >= 1s")

"""Paired audit of the human discard policy. Run from this folder with an optional shape table."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from math import sqrt
from pathlib import Path
import random
from statistics import mean, stdev
from unittest.mock import patch

from match_distribution import Match, configure, standings
from style_game import Table
from style_trials import jobs, play

VERSIONS = ("before", "after")


def baseline(job):
    # Same as the frozen version: human_policy.apply, stopping before the last adjustment.
    with patch("human_policy.adjust", lambda *args: None):
        return play(job)


def lead_hand(job):
    """Randomize an entire East 2 starting with the replay's 12000-point lead."""
    config, _ = job
    seed = config["seed"]
    wall = list(range(136))
    random.Random(f"{seed}/1/0").shuffle(wall)
    right, across, left = config["opponents"]
    sample = dict(seed=seed, name=config["name"])
    for version in VERSIONS:
        stats = [Counter() for _ in range(4)]
        match = Match(4, scores=[25000,37000,13000,25000], round_index=1)
        table = Table(match, [left,"human",right,across], wall.copy(), stats)
        if version == "before":
            with patch("human_policy.adjust", lambda *args: None):
                table.run()
        else:
            table.run()
        assert sum(match.scores) + 1000*match.pot == 100000
        me = stats[1]
        net = match.scores[1]-37000
        sample[version] = dict(win=me["ron"]+me["tsumo"], deal_in=me["deal_in"],
            paid=(-net-1000*me["riichi"]) if me["deal_in"] else 0,
            first=int(standings(match.scores)[0] == 1), net=net)
    return sample


def run(args):
    path = args.folder
    path.mkdir(parents=True, exist_ok=True)
    if args.run == "lead":
        schedule = (job for job in jobs(960, 63500000, [], expanded=True) if job[0]["length"] == 4)
        fn = lead_hand
    else:
        schedule = jobs(600, 62500000, ["human"], expanded=True)
        fn = baseline if args.run == "before" else play
    with ProcessPoolExecutor(args.workers, initializer=configure, initargs=(args.table,)) as pool:
        with gzip.open(path/(args.run+".jsonl.gz"), "wt") as sink:
            for i, row in enumerate(pool.map(fn, schedule, chunksize=4), 1):
                sink.write(json.dumps(row, separators=(",",":"))+"\n")
                if i % 1000 == 0:
                    print(i, args.run, flush=True)


def interval(deltas):
    center = mean(deltas)
    error = 1.96*stdev(deltas)/sqrt(len(deltas))
    return [round(x, 5) for x in (center, center-error, center+error)]


def rate_diff(rows, key):
    # Ratio-of-totals influence function. Keep both arms of a match in one cluster,
    # even when a changed dealer repeat changes the number of hands in only one arm.
    effects = []
    for version in VERSIONS:
        runs = [r[version] for r in rows]
        hands = sum(r["hands"] for r in runs)
        p = sum(r[key] for r in runs)/hands
        effects.append([100*(p + (r[key]-p*r["hands"])*len(runs)/hands) for r in runs])
    return interval([b-a for a,b in zip(*effects)])


def summarize(rows):
    report = dict(pairs=len(rows))
    for v in VERSIONS:
        runs = [r[v] for r in rows]
        hands = sum(r["hands"] for r in runs)
        ranks = [r["rank"] for r in runs]
        hits = sum(r["deal_in"] for r in runs)
        wins = sum(r["win"] for r in runs)
        counts = [ranks.count(i) for i in range(1,5)]
        report[v] = dict(hands=hands, deal_in=hits, wins=wins, deal_in_pct=round(100*hits/hands,5),
                         win_pct=round(100*wins/hands,5), counts=counts,
                         rank_pct=[round(100*n/len(rows),4) for n in counts],
                         avg_rank=round(mean(ranks),5), net=round(mean(r["net"] for r in runs),2))
    pairs = [(r["before"]["rank"],r["after"]["rank"]) for r in rows]
    report["paired"] = dict(deal_in_pp=rate_diff(rows,"deal_in"), win_pp=rate_diff(rows,"win"),
                            rank=interval([b-a for a,b in pairs]),
                            first_pp=interval([100*((b==1)-(a==1)) for a,b in pairs]),
                            fourth_pp=interval([100*((b==4)-(a==4)) for a,b in pairs]))
    return report


def read(folder, name):
    with gzip.open(folder/(name+".jsonl.gz"), "rt") as f:
        yield from map(json.loads, f)


def combine(folder):
    arms = [read(folder, v) for v in VERSIONS]
    schedule = jobs(600, 62500000, ["human"], expanded=True)
    for (config,_), old, new in zip(schedule, *arms, strict=True):
        row = dict(config)
        hero = row["hero"]
        for v, trial in zip(VERSIONS, (old, new)):
            assert {k:trial[k] for k in config} == dict(config, opponents=list(config["opponents"]))
            o = trial["outcomes"]["human"]
            assert sum(o["scores"]) == 100000 and o["rank"] == standings(o["scores"]).index(hero)+1
            stat = Counter(o["stats"][hero])
            row[v] = dict(rank=o["rank"], net=o["scores"][hero]-25000, hands=o["hands"],
                          win=stat["ron"]+stat["tsumo"], deal_in=stat["deal_in"])
        yield row


def report(folder, output):
    output.mkdir(exist_ok=True, parents=True)
    rows = list(combine(folder))
    assert len(rows) == len({r["seed"] for r in rows}) == 12000
    with gzip.open(output/"pairs.jsonl.gz","wt") as sink:
        for r in rows:
            sink.write(json.dumps(r, separators=(",",":"))+"\n")
    groups = dict(all=rows, east=[r for r in rows if r["length"]==4],
                  south=[r for r in rows if r["length"]==8])
    for name in dict.fromkeys(r["name"] for r in rows):
        groups[name] = [r for r in rows if r["name"]==name]
    result = {k:summarize(v) for k,v in groups.items()}
    lead = list(read(folder,"lead"))
    assert len(lead) == len({r["seed"] for r in lead}) == 9600
    assert not {r["seed"] for r in lead}.intersection(r["seed"] for r in rows)
    stats = dict(pairs=len(lead))
    for arm in VERSIONS:
        stats[arm] = {k:round(mean(r[arm][k] for r in lead),6) for k in lead[0][arm]}
    stats["paired"] = {k:interval([r["after"][k]-r["before"][k] for r in lead]) for k in lead[0]["before"]}
    result["lead"] = stats
    if (folder/"lead.jsonl.gz").resolve() != (output/"lead.jsonl.gz").resolve():
        (output/"lead.jsonl.gz").write_bytes((folder/"lead.jsonl.gz").read_bytes())
    (output/"summary.json").write_text(json.dumps(result, indent=2)+"\n")
    print(json.dumps({k:result[k] for k in ("all","lead")}, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", choices=["before","after","lead","report"])
    cli.add_argument("folder", type=Path)
    cli.add_argument("--output", type=Path, default=Path("simulation/defense"))
    cli.add_argument("--workers", type=int, default=6)
    cli.add_argument("--table", type=Path)
    args = cli.parse_args()
    if args.run == "report":
        report(args.folder, args.output)
    else:
        run(args)

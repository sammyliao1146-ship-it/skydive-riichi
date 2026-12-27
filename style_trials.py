"""Run matched full-game experiments. Each job is one independent shuffled match seed."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
from itertools import permutations
import json
import math
from pathlib import Path
from statistics import mean, stdev
import time

from match_distribution import configure
from style_game import LINEUPS, match_game

CHALLENGE = dict(LINEUPS, peers=("current",)*3, mixed_plus=("current","balanced","speed"))


def jobs(per, seed, variants, expanded=False, targets=False):
    tables = CHALLENGE if expanded else LINEUPS
    if targets:
        tables = {k:CHALLENGE[k] for k in ("speed","mixed_plus")}
    for i in range(per):
        for kind, length in enumerate((4, 8)):
            for j, (name, lineup) in enumerate(tables.items()):
                index = (2*i + kind)*len(tables)+j
                opponents = list(permutations(lineup))[i % 6] if name.startswith("mixed") else lineup
                yield dict(seed=seed+index, length=length, hero=(i+j+kind)%4,
                           name=name, opponents=opponents), variants


def play(job):
    config, variants = job
    args = {k:v for k,v in config.items() if k != "name"}
    return dict(**config, outcomes={v:match_game(**args, profile=v) for v in variants})


def interval(deltas):
    n = len(deltas)
    center = mean(deltas)
    error = 1.96*stdev(deltas)/math.sqrt(n) if n>1 else 0
    return [round(x,5) for x in (center,center-error,center+error)]


def metrics(rows, model, control):
    seats = [r["hero"] for r in rows]
    outcomes = [r["outcomes"][model] for r in rows]
    ranks = [o["rank"] for o in outcomes]
    baseline = [r["outcomes"][control]["rank"] for r in rows]
    n = len(ranks)
    hands = sum(o["hands"] for o in outcomes)
    net = [o["scores"][i]-25000 for o,i in zip(outcomes,seats)]
    stats = Counter()
    for o,i in zip(outcomes,seats):
        stats.update(o["stats"][i])
    return dict(games=n,hands=hands,rank_counts=[ranks.count(i) for i in range(1,5)],
                avg_rank=round(mean(ranks),5),net=round(mean(net),1),
                win_pct=round(100*(stats["ron"]+stats["tsumo"])/hands,3),
                deal_in_pct=round(100*stats["deal_in"]/hands,3),
                calls=stats["pon"]+stats["chi"],riichi=stats["riichi"],
                rank_delta=interval([x-y for x,y in zip(ranks,baseline)]),
                first_pp=interval([100*((x==1)-(y==1)) for x,y in zip(ranks,baseline)]),
                last_pp=interval([100*((x==4)-(y==4)) for x,y in zip(ranks,baseline)]))


def summarize(rows, variants):
    groups = {"all":rows,"east":[r for r in rows if r["length"]==4],
              "south":[r for r in rows if r["length"]==8]}
    for name in dict.fromkeys(r["name"] for r in rows):
        groups[name]=[r for r in rows if r["name"]==name]
    return {group:{model:metrics(sample,model,variants[0]) for model in variants}
            for group,sample in groups.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per",type=int,required=True,help="matches per format and lineup")
    parser.add_argument("--seed",type=int,required=True)
    parser.add_argument("--table",type=Path)
    parser.add_argument("--targets",action="store_true")
    parser.add_argument("--expanded",action="store_true",help="include self-play and stronger mixed table")
    parser.add_argument("--workers",type=int,default=8)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("variants",nargs="+")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    schedule = list(jobs(args.per,args.seed,args.variants,args.expanded,args.targets))
    start = time.monotonic()
    rows = []
    with ProcessPoolExecutor(args.workers,initializer=configure,initargs=(args.table,)) as pool:
        with gzip.open(args.output.with_suffix(".jsonl.gz"),"wt",encoding="utf-8") as log:
            for i,row in enumerate(pool.map(play,schedule,chunksize=2),1):
                rows.append(row)
                log.write(json.dumps(row,separators=(",",":"))+"\n")
                if i%128==0 or i==len(schedule):
                    print(i, len(schedule), round(time.monotonic()-start,1), flush=True)
    report = summarize(rows,args.variants)
    args.output.with_suffix(".json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report["all"],ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

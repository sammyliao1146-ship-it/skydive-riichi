"""Join the independently run arms on a predeclared schedule and compute paired match intervals."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from defense_trials import read, summarize
from match_distribution import standings
from style_trials import jobs

SEED = 67400000
PER = 1000
BC_PER = 120


def arm(row, game, variant):
    if any(row[k] != (list(v) if k == "opponents" else v) for k,v in game.items()):
        raise ValueError(f"mismatched seed, lineup or seat: {game['seed']}")
    o = row["outcomes"][variant]
    hero = game["hero"]
    if sum(o["scores"]) != 100000 or standings(o["scores"]).index(hero)+1 != o["rank"]:
        raise ValueError("invalid final points or rank")
    stats = Counter(o["stats"][hero])
    return dict(rank=o["rank"], net=o["scores"][hero]-25000, hands=o["hands"],
                win=stats["ron"]+stats["tsumo"], deal_in=stats["deal_in"])


def compare(folder, output):
    output.mkdir(parents=True, exist_ok=True)
    schedule = jobs(PER, SEED, [], expanded=True)
    bc = list(read(folder,"bc_control"))
    if len(bc) != BC_PER*20:
        raise ValueError("wrong size of the pretraining-only comparison")
    pairs, ablation = [], []
    with gzip.open(output/"pairs.jsonl.gz", "wt") as log:
        rows = zip(schedule, read(folder,"human"), read(folder,"ppo_control"), strict=True)
        for i, ((game,_), h, p) in enumerate(rows):
            old = arm(h,game,"human")
            new = arm(p,game,"human_rl")
            row = dict(game,before=old,after=new)
            pairs.append(row)
            if i < len(bc):
                row["pretrain"] = arm(bc[i],game,"human_rl")
                ablation.append(dict(before=row["pretrain"],after=new))
            log.write(json.dumps(row,separators=(",",":"))+"\n")
    if len({r["seed"] for r in pairs}) != PER*20:
        raise ValueError("missing or duplicated match")
    groups = dict(all=pairs, east=[r for r in pairs if r["length"]==4],
                  south=[r for r in pairs if r["length"]==8])
    for name in dict.fromkeys(r["name"] for r in pairs):
        groups[name] = [r for r in pairs if r["name"]==name]
    for sample in groups.values():
        if Counter(r["hero"] for r in sample) != {i:len(sample)//4 for i in range(4)}:
            raise ValueError("unbalanced seats")
    result = {k:summarize(v) for k,v in groups.items()}
    result["pretrain_vs_ppo"] = summarize(ablation)
    result["schedule"] = dict(seed=SEED, per_lineup_per_length=PER, before="human", after="human_rl",
        ablation_before="same mask and pretrained actor, zero PPO updates", ablation_pairs=len(ablation),
        changed_ranks=sum(r["before"]["rank"]!=r["after"]["rank"] for r in pairs))
    (output/"summary.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({k:result[k] for k in ("all","pretrain_vs_ppo","schedule")},indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("output", type=Path)
    opts = cli.parse_args()
    compare(opts.folder, opts.output)

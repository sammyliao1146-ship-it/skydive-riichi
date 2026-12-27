"""Compare exact discard labels. Confidence intervals cluster decisions by game."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
import hashlib
import json
import math
from pathlib import Path

import round_strategy
from human_policy import MODEL, model
from match_distribution import configure


def evaluate_game(line):
    counts = Counter()
    for state, known, actual in json.loads(line):
        for mode in ("draw", "snapshot"):
            if mode == "snapshot":
                state["last_draw"] = None
            state["strategy"] = "human"
            result = round_strategy.evaluate(state,known,set(),policy="focus")
            if result["status"] != "compare_discards" or len(result["candidates"]) < 2:
                break
            info = result["human_model"]
            raw = [r["discard"] for r in info["top"]]
            chosen = result["recommended_discard"]
            original = info["baseline"]
            if mode == "draw":
                counts["choices"] += 1
                counts["draw_known"] += state.get("last_draw") is not None
                counts["baseline"] += original == actual
            counts[mode+"_top1"] += raw[0]==actual
            counts[mode+"_top3"] += actual in raw
            counts[mode+"_guarded"] += chosen==actual
            counts[mode+"_changed"] += chosen!=original
            counts[mode+"_gains"] += chosen!=original and chosen==actual
            counts[mode+"_losses"] += chosen!=original and original==actual
    return counts


def summarize(rows):
    total = sum((r["choices"] for r in rows))
    games = len(rows)

    def estimate(key, delta=False):
        pairs = [(r[key]-(r["baseline"] if delta else 0),r["choices"]) for r in rows]
        rate = sum(x for x,_ in pairs)/total
        se = math.sqrt(games/(games-1)*sum((x-rate*n)**2 for x,n in pairs))/total
        return [round(100*v,4) for v in (rate,rate-1.96*se,rate+1.96*se)]

    report = dict(games=games,decisions=total,draw_known=sum(r["draw_known"] for r in rows),
                  baseline=estimate("baseline"))
    for mode in ("draw","snapshot"):
        data = {k:estimate(mode+"_"+k) for k in ("top1","top3","guarded")}
        data.update({k+"_delta_pp":estimate(mode+"_"+k,True) for k in ("top1","guarded")})
        data.update({k:sum(r[mode+"_"+k] for r in rows) for k in ("changed","gains","losses")})
        report[mode] = data
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cache",type=Path)
    cli.add_argument("--table",type=Path)
    cli.add_argument("--workers",type=int,default=8)
    cli.add_argument("--output",type=Path,required=True)
    args = cli.parse_args()
    report = dict(id=model()["id"],sha256=hashlib.sha256(MODEL.read_bytes()).hexdigest())
    for key in ("source","fit","ensemble_fit"):
        report[key] = json.loads((args.cache/(key+".json")).read_text())
    with ProcessPoolExecutor(args.workers,initializer=configure,initargs=(args.table,)) as pool:
        for split in ("validation","test","future"):
            with gzip.open(args.cache/(split+".jsonl.gz"),"rt") as fh:
                games = list(pool.map(evaluate_game,fh,chunksize=8))
            report[split] = summarize(games)
            print(split,report[split],flush=True)
    args.output.parent.mkdir(exist_ok=True,parents=True)
    args.output.write_text(json.dumps(report,indent=2)+"\n")


if __name__ == "__main__":
    main()

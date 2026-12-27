"""Validate the release experiments, replay selected matches and report kan/route usage."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from pathlib import Path

from match_distribution import configure, standings
from style_trials import jobs, metrics, play, summarize

RUNS = {
    "screen": (300, 14000000),
    "kancheck": (120, 15000000),
    "future": (300, 16000000),
    "confirm": (420, 17000000),
    "balanced": (300, 88300000),
    "targeted": (2400, 89400000),
}
ROOT = Path(__file__).parent / "simulation/routes"


def read_and_check(name, seen, *, root=ROOT, runs=RUNS):
    with gzip.open(root/f"{name}.jsonl.gz") as f:
        rows = [json.loads(s) for s in f]
    variants = list(rows[0]["outcomes"])
    assert summarize(rows, variants) == json.loads((root/f"{name}.json").read_text())
    per,base = runs[name]
    schedule = jobs(per,base,variants,expanded=name=="balanced",targets=name!="balanced")
    for r,(config,_) in zip(rows,schedule,strict=True):
        assert r["seed"] not in seen
        seen.add(r["seed"])
        for k,v in config.items():
            assert r[k] == (list(v) if k=="opponents" else v)
        for o in r["outcomes"].values():
            assert sum(o["scores"]) == 100000
            assert o["rank"] == standings(o["scores"]).index(r["hero"])+1
            assert o["hands"]>0 and len(o["stats"])==4
    return rows


def details(rows):
    action = Counter()
    for r in rows:
        action.update(r["outcomes"]["focus"]["stats"][r["hero"]])
    assert sum(n for k,n in action.items() if k.startswith("route_"))==action["chi"]+action["pon"]
    groups = {}
    for name in dict.fromkeys(r["name"] for r in rows):
        groups[name] = {}
        for length,mode in ((4,"east"),(8,"south")):
            selected = [r for r in rows if r["name"]==name and r["length"]==length]
            assert Counter(r["hero"] for r in selected)=={i:len(selected)//4 for i in range(4)}
            groups[name][mode] = {v:metrics(selected,v,"current") for v in ("current","focus")}
    return dict(actions=action, by_lineup_and_length=groups)


def replay(rows, table):
    tasks = [({k:v for k,v in r.items() if k!="outcomes"},list(r["outcomes"])) for r in rows]
    with ProcessPoolExecutor(5,initializer=configure,initargs=(table,)) as pool:
        for expected,actual in zip(rows,pool.map(play,tasks),strict=True):
            assert actual==expected, expected["seed"]
    print("Replayed",2*len(rows),"full matches,",sum(o["hands"] for r in rows
          for o in r["outcomes"].values()),"hands",flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table",type=Path,help="Optional offline accelerator for larger replay")
    parser.add_argument("--only",choices=RUNS)
    args = parser.parse_args()
    seen = set()
    samples = []
    for name in (RUNS if not args.only else [args.only]):
        rows = read_and_check(name,seen)
        print(name, len(rows), "matched seeds verified", flush=True)
        if name not in ("balanced","targeted"):
            continue
        report = details(rows)
        (ROOT/f"{name}-details.json").write_text(json.dumps(report,indent=2)+"\n")
        print(name, report["actions"], flush=True)
        if args.table:
            samples.extend(rows[:60]+rows[-60:])
        else:
            # Include both formats and ensure the sample exercises all three kan types.
            samples.extend(rows[:2] + rows[-2:])
            for k in ("ankan","daiminkan","kakan","rinshan","chankan"):
                sample = next((r for r in rows if r["outcomes"]["focus"]["stats"][r["hero"]].get(k)),None)
                if sample:
                    samples.append(sample)
    if samples:
        replay(list({s["seed"]:s for s in samples}.values()),args.table)


if __name__=="__main__":
    main()

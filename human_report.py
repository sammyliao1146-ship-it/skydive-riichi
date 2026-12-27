"""Audit paired samples and combine the two targeted lineups across disjoint schedules."""
import json
from pathlib import Path

from route_report import read_and_check, replay
from style_trials import summarize

ROOT = Path(__file__).parent/"simulation/human"
RUNS = dict(balanced=(300,51000000),targeted=(1200,52000000))


def main():
    seen, targets, samples = set(), [], []
    for name in RUNS:
        rows = read_and_check(name,seen,root=ROOT,runs=RUNS)
        assert all(list(r["outcomes"]) == ["focus","human"] for r in rows)
        print(name,len(rows),"pairs",sum(o["hands"] for r in rows for o in r["outcomes"].values()),
              "hands",flush=True)
        targets.extend(r for r in rows if r["name"] in ("speed","mixed_plus"))
        samples.extend(rows[:2]+rows[-2:])
        # Independently replay examples where decisions changed a placement.
        for length in (4,8):
            samples.append(next(r for r in rows if r["length"]==length and
                                r["outcomes"]["focus"]["rank"] != r["outcomes"]["human"]["rank"]))
    report = summarize(targets,["focus","human"])
    (ROOT/"targets-pooled.json").write_text(json.dumps(report,indent=2)+"\n")
    replay(list({r["seed"]:r for r in samples}.values()),None)


if __name__ == "__main__":
    main()

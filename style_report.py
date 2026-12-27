"""Additional breakdowns for a completed matched baseline/current run."""
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

from style_trials import metrics, summarize


def add_discard_only(path, rows):
    with gzip.open(path.with_suffix(".jsonl.gz")) as f:
        extra = [json.loads(line) for line in f]
    assert summarize(extra, ["discard_only"]) == json.loads(path.with_suffix(".json").read_text())
    for r, x in zip(rows, extra, strict=True):
        assert {k:v for k,v in r.items() if k!="outcomes"} == {
            k:v for k,v in x.items() if k!="outcomes"}
        result = x["outcomes"]["discard_only"]
        seat = result["stats"][r["hero"]]
        assert not seat.get("chi",0) and not seat.get("pon",0)
        assert sum(result["scores"]) == 100000
        ranking = sorted(range(4),key=lambda i:(-result["scores"][i],i))
        assert ranking[result["rank"]-1] == r["hero"]
        r["outcomes"]["discard_only"] = result
    return {
        "discard_vs_baseline":summarize(rows,["baseline","discard_only"]),
        "current_vs_discard":summarize(rows,["discard_only","current"]),
    }


def breakdown(path, extra=None):
    with gzip.open(path.with_suffix(".jsonl.gz")) as f:
        rows = [json.loads(line) for line in f]
    variants = ["baseline", "current"]
    report = summarize(rows, variants)
    assert report == json.loads(path.with_suffix(".json").read_text())
    comparisons = add_discard_only(extra, rows) if extra else {}
    if extra:
        variants.append("discard_only")
    detail = {}
    for length,mode in ((4,"east"), (8,"south")):
        detail[mode] = {}
        for name in dict.fromkeys(r["name"] for r in rows):
            group = [r for r in rows if r["length"] == length and r["name"] == name]
            detail[mode][name] = {v:metrics(group,v,"baseline") for v in variants}
    behavior = {}
    for r in rows:
        o = r["outcomes"]["current"]
        for offset,opponent in enumerate(r["opponents"],1):
            seat = (r["hero"]+offset)%4
            stats = behavior.setdefault(opponent,Counter())
            stats.update(o["stats"][seat])
            stats["hands"] += o["hands"]
    subsets = {"without_silent":[r for r in rows if r["name"]!="silent"],
               "both_mixed":[r for r in rows if r["name"].startswith("mixed")]}
    data = {"format_by_opponents":detail, "opponents_vs_current":behavior,
            "subsets":{k:{v:metrics(g,v,"baseline") for v in variants} for k,g in subsets.items()},
            **comparisons}
    path.with_name(path.stem+"-details.json").write_text(json.dumps(data,indent=2)+"\n")
    for k,group in report.items():
        a,b = group["baseline"],group["current"]
        pct = [round(100*x/b["games"],2) for x in b["rank_counts"]]
        print(k, a["avg_rank"],b["avg_rank"],pct,b["rank_delta"],b["win_pct"],b["deal_in_pct"])
    for model,stats in behavior.items():
        print(model,"riichi, calls, deal-ins per 100 hands:",
              [round(100*n/stats["hands"],2) for n in
               (stats["riichi"],stats["chi"]+stats["pon"],stats["deal_in"])])
    return data


if __name__=="__main__":
    breakdown(*(Path(s) for s in sys.argv[1:]))

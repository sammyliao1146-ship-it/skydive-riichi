"""Offline paired strategy comparison on old seeds or independent holdout deals."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import round_strategy
from simulate import play, policy, summarize

# Reuse the identical candidate calculations within a deal. Sorting mutates candidates.
_original = round_strategy.analyze


@lru_cache(maxsize=512)
def cached(hand, players, visible, melds):
    return _original(hand, players, visible, melds)


def reuse(hand, players, visible, melds):
    raw = cached(hand, players, visible, tuple(melds))
    return dict(raw, candidates=[c.copy() for c in raw["candidates"]])


def run_trial(job):
    base, index, mid, variants, reference = job
    import random
    round_strategy.analyze = reuse
    prefix = random.Random(base + index).randint(3, 8) if mid else 0
    seed = base + 1000 * index + int(mid) * 100000000
    skips = 0
    policy.cache_clear()
    cached.cache_clear()
    while True:
        old = play(seed, prefix, "legacy")
        if old is not None:
            break
        seed += 1
        skips += 1
    initial = old.pop("snapshot")
    row = dict(seed=seed, prefix=prefix, initial=initial, skips=skips, legacy=old)
    if reference:
        assert seed == reference["seed"] and initial == reference["initial"]
        assert json.loads(json.dumps(old)) == reference["auto"]
    for variant in variants:
        new = play(seed, prefix, variant)
        assert new.pop("snapshot") == initial
        row[variant] = new
    return row


def compare(rows, variant):
    normalized = [dict(prefix=r["prefix"], skips=r["skips"], auto=r[variant],
                       efficiency=r["legacy"]) for r in rows]
    stats = summarize(normalized)
    stats["candidate"] = stats.pop("auto")
    stats["legacy"] = stats.pop("efficiency")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--n", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=9)
    parser.add_argument("--variants", nargs="+", default=["auto"])
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    previous = [json.loads(s) for s in Path("simulation/trials.jsonl").read_text().splitlines()]
    old_seeds = {row["seed"] for row in previous}
    jobs = [(args.seed, i, mid, args.variants, previous[2*i+mid] if args.seed == 264031 else None)
            for i in range(args.n) for mid in (0, 1)]
    rows = []
    with (args.out / "trials.jsonl").open("w") as out, ProcessPoolExecutor(args.workers) as pool:
        for row in pool.map(run_trial, jobs, chunksize=2):
            assert args.seed == 264031 or row["seed"] not in old_seeds
            rows.append(row)
            print(json.dumps(row, separators=(",",":")), file=out)
            if len(rows) % 100 == 0:
                out.flush()
                print(len(rows), "paired deals", flush=True)
    assert len({r["seed"] for r in rows}) == len(rows)
    report = {"seed":args.seed, "variants":{}}
    for variant in args.variants:
        report["variants"][variant] = {k:compare(group, variant) for k, group in
                                       (("full", rows[::2]), ("mid", rows[1::2]), ("pooled", rows))}
        print(variant, report["variants"][variant]["pooled"])
    (args.out / "summary.json").write_text(json.dumps(report, indent=2)+"\n")

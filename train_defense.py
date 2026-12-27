"""Offline-only training. Reuse the verified MJAI archives and the original game split."""
import argparse
from array import array
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import itertools
import json
from pathlib import Path
import random

from calculator import INDEX, counts
from human_defense import FEATURES, OTHERS, loss_features, opponent, predict
from mjai_records import ARCHIVES, fingerprint, partition, records, replay
from round_strategy import dora, risk

SUBSAMPLE = 12


def payments(events, index):
    """Only immediate ron after this discard, including multiple winners. Exclude deposits."""
    payer = events[index]["actor"]
    losses = {}
    for event in events[index + 1:index + 4]:
        if event["type"] != "hora" or event["target"] != payer:
            break
        points = -event["deltas"][payer]
        if event["actor"] == payer or points <= 0 or points % 100:
            raise ValueError("invalid ron payment")
        losses[event["actor"]] = points
    return losses


def extract(job):
    import zstandard
    recent, data = job
    try:
        raw = zstandard.ZstdDecompressor().decompress(data, max_output_size=4000000)
        events = list(map(json.loads, raw.splitlines()))
        key = fingerprint(events)
        split = partition(key, recent)
        if not split:
            return None
        # Keep every ron event. Randomly subsample all other discards as clusters,
        # inverse-weighting these clusters for both estimation and validation.
        rng = random.Random(key)
        picks = {}
        for j, event in enumerate(events):
            if event["type"] == "dahai":
                paid = payments(events, j)
                if paid or rng.randrange(SUBSAMPLE) == 0:
                    picks[j] = paid
        rows = array("h")
        for index, (state, known, tile) in replay(events, picks, with_index=True):
            actor = events[index]["actor"]
            held = counts(state["seats"]["me"]["hand"])
            bonuses = [dora(INDEX[t], 4) for t in state["dora_indicators"]]
            for offset, name in enumerate(OTHERS, 1):
                enemy = state["seats"][name]
                river = [INDEX[t] for t in enemy["river"]]
                signal = risk(INDEX[tile], river, known)[0]
                paid = picks[index].get((actor-offset) % 4, 0)
                if signal == "genbutsu" or any(INDEX[t] == INDEX[tile] for t in enemy["passed"]):
                    if paid:
                        raise ValueError("ron on genbutsu")
                    continue
                view = opponent(state, name, bonuses)
                rows.extend(loss_features(view, tile, signal, known, held, bonuses))
                rows.extend((paid // 100, 1 if picks[index] else SUBSAMPLE))
        return key, split, rows.tobytes()
    except (ValueError, KeyError, IndexError, StopIteration, TypeError, zstandard.ZstdError):
        return None


def prepare(folder, cache, workers):
    cache.mkdir(parents=True, exist_ok=True)
    kept = set()
    games = Counter()
    from contextlib import ExitStack
    with ExitStack() as stack, ProcessPoolExecutor(workers) as pool:
        sinks = {k:stack.enter_context((cache/(k+".bin")).open("wb"))
                 for k in ("train", "validation", "test", "future")}
        for name, digest in ARCHIVES.items():
            with (folder/name).open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError(name)
            stream = records(folder/name)
            while batch := list(itertools.islice(stream, 512)):
                for result in pool.map(extract, batch, chunksize=8):
                    if result:
                        key, split, data = result
                        if key not in kept and data:
                            kept.add(key)
                            games[split] += 1
                            sinks[split].write(data)
            print(name, games, flush=True)
    (cache/"splits.json").write_text(json.dumps(games))


def portable(estimator):
    trees = [[[float(n["value"])] if n["is_leaf"] else
              [int(n["feature_idx"]), float(n["num_threshold"]), int(n["left"]), int(n["right"])]
              for n in t.nodes] for t, in estimator._predictors]
    return dict(bias=float(estimator._baseline_prediction.item()), trees=trees)


def train(cache, output):
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

    def load(split):
        rows = np.fromfile(cache/(split+".bin"), dtype=np.int16).reshape(-1, len(FEATURES)+2)
        return rows[:, :-2], rows[:, -2].astype(float)*100, rows[:, -1].astype(float)

    x, y, w = load("train")
    hit = y > 0
    options = dict(max_leaf_nodes=15, learning_rate=.15, max_bins=64, l2_regularization=2.,
                   early_stopping=False, random_state=12127)
    classifier = HistGradientBoostingClassifier(max_iter=48, min_samples_leaf=240, **options)
    classifier.fit(x, hit, sample_weight=w)
    cost = HistGradientBoostingRegressor(loss="poisson", max_iter=36, min_samples_leaf=90, **options)
    cost.fit(x[hit], y[hit], sample_weight=w[hit])
    params = dict(format="ron-loss-v1", features=FEATURES, hit=portable(classifier), points=portable(cost))
    report = dict(games=json.loads((cache/"splits.json").read_text()),
                  train_pairs=len(y), train_ron=int(hit.sum()), negative_stride=SUBSAMPLE)
    for split in ("validation", "test", "future"):
        x, y, w = load(split)
        p = classifier.predict_proba(x)[:, 1]
        points = cost.predict(x)
        check = np.asarray([predict(row, params) for row in x[:4096].tolist()])
        np.testing.assert_allclose(check, np.column_stack([p, points])[:len(check)], rtol=1e-9)

        def stats(mask):
            def avg(z):
                return round(float(np.average(z[mask], weights=w[mask])), 6)
            return dict(pairs=int(mask.sum()), ron=int(np.sum(y[mask] > 0)),
                        observed_pct=avg(100.*(y>0)), predicted_pct=avg(100*p),
                        observed_loss=avg(y), estimated_loss=avg(p*points),
                        brier=avg((p-(y>0))**2))
        report[split] = dict(all=stats(y >= 0), three_sets=stats(x[:,FEATURES.index("sets")] >= 3),
                             flush=stats(x[:,FEATURES.index("in_flush")] > 0))
    output.write_text(json.dumps(params, separators=(",",":"), allow_nan=False)+"\n")
    report["sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
    (cache/"fit.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("cache", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--workers", type=int, default=4)
    cli.add_argument("--reuse", action="store_true")
    args = cli.parse_args()
    if not args.reuse:
        prepare(args.folder, args.cache, args.workers)
    train(args.cache, args.output)

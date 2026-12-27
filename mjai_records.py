"""Offline MJAI replay. Only public snapshots + the acting player's concealed tiles leave replay."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
import gzip
import hashlib
import itertools
import json
from pathlib import Path
import random
import tarfile

from calculator import FACES, INDEX, validate, groups

ARCHIVES = {
    "majsoul-jade-2019.tar": "5d19704823e60ed4114c546137b71b9ff98fe84df6f91948697847f0baf234dd",
    "majsoul-throne-2019.tar": "c6e54d1b2cce000059573bb646201994986edf1bbf7d6b12d0726bad48dd9641",
    "majsoul-throne-2026.tar": "86319ea7d42ff9ec6d877567ad83d1788c5840a49abaf672e6330d6132501f02",
}
TILES = dict(zip("ESWNPFC", FACES[27:]))
TILES.update({v:v for v in FACES[:27]})
TILES.update({f"5{s}r":f"0{s}" for s in "mps"})
NAMES = ("me", "left", "opposite", "right")


def fingerprint(events):
    # Do not use names, account IDs, winner, final points, filenames or archive order.
    first = next(e for e in events if e["type"] == "start_kyoku")
    deal = [sorted(h) for h in first["tehais"]]
    # Some older records include the dealer's first draw in the opening deal.
    dealer = first["oya"]
    if len(deal[dealer]) == 13:
        opening = events[events.index(first)+1]
        if opening["type"] == "tsumo" and opening["actor"] == dealer:
            deal[dealer] = sorted(deal[dealer]+[opening["pai"]])
    return hashlib.sha256(json.dumps(deal).encode()).hexdigest()


def partition(key, recent):
    bucket = int(key[:12], 16) % 10
    if recent:
        return "future" if bucket == 9 else None
    return "train" if bucket < 8 else ("validation" if bucket == 8 else "test")


def replay(events, indices, *, with_index=False):
    if events[0]["type"] != "start_game" or events[-1]["type"] != "end_game":
        raise ValueError("incomplete game")
    active = False
    samples = []
    for index, e in enumerate(events[1:-1], 1):
        k = e["type"]
        a = e.get("actor")
        if k == "start_kyoku":
            hands = [[TILES[t] for t in h] for h in e["tehais"]]
            if active or len(hands) != 4 or any(
                    len(h) != 13 and (i != e["oya"] or len(h) != 14) for i,h in enumerate(hands)):
                raise ValueError("not a full four-player deal")
            active, finished, drawn, last_cut = True, False, None, None
            rivers, melds = ([[] for _ in range(4)] for _ in range(2))
            ready = [False]*4
            passed = [[] for _ in range(4)]
            scores, dealer, wind = e["scores"].copy(), e["oya"], TILES[e["bakaze"]]
            last_draw = None
            if len(hands[dealer]) == 14:
                drawn = dealer
            remaining = 70-int(drawn is not None)
            indicators = [TILES[e["dora_marker"]]]
            visible = indicators.copy()
            physical = sum(hands, []) + visible
        elif not active:
            raise ValueError("event outside hand")
        elif k == "tsumo":
            tile = TILES[e["pai"]]
            hands[a].append(tile)
            physical.append(tile)
            remaining -= 1
            drawn, last_draw = a, tile
            if len(hands[a])+3*len(melds[a]) != 14 or remaining < 0:
                raise ValueError("draw size")
        elif k == "dahai":
            tile = TILES[e["pai"]]
            # Do not use the tsumogiri flag or the declaration until the cut has been chosen.
            if index in indices and drawn == a and not ready[a] and len(set(hands[a])) > 1:
                order = [(a-j)%4 for j in range(4)]
                seats = {name:dict(hand=sorted(hands[a]) if i == a else [],
                                   river=rivers[i].copy(), riichi=ready[i],
                                   melds=[dict(tiles=m) for m in melds[i]])
                         for name,i in zip(NAMES,order)}
                state = dict(players=4, strategy="auto", seats=seats, last_draw=last_draw,
                             seat=FACES[27+(a-dealer)%4], round_wind=wind,
                             remaining_tiles=remaining, dora_indicators=indicators.copy(),
                             scores=[scores[i] for i in order])
                if with_index:
                    for name, who in zip(NAMES, order):
                        seats[name]["passed"] = passed[who].copy()
                sample = [state, validate(hands[a]+visible,4), tile]
                # Keep the label join key outside the pre-discard feature snapshot.
                samples.append((index, sample) if with_index else sample)
            hands[a].remove(tile)
            if len(hands[a])+3*len(melds[a]) != 13:
                raise ValueError("discard size")
            rivers[a].append(tile)
            if with_index:
                for who in range(4):
                    if ready[who] and who != a:
                        passed[who].append(tile)
            visible.append(tile)
            last_cut, drawn = (a,tile), None
        elif k in ("chi", "pon", "daiminkan", "ankan", "kakan"):
            # A claimed discard already appears in visible. Expose only the consumed tiles.
            if k == "kakan":
                tile = TILES[e["pai"]]
                taken = [tile]
                old = sorted(TILES[t] for t in e["consumed"])
                pos = next(j for j,m in enumerate(melds[a])
                           if sorted(m[n:n+2] for n in range(0,len(m),2)) == old)
                melds[a][pos] += tile
                groups([melds[a][pos]], 4)
            else:
                taken = [TILES[t] for t in e["consumed"]]
                if k == "ankan":
                    group = "ankan:"+"".join(taken)
                else:
                    tile = TILES[e["pai"]]
                    if (e["target"],tile) != last_cut:
                        raise ValueError("wrong claim")
                    group = tile+"".join(taken)
                groups([group], 4)
                melds[a].append(group)
            for tile in taken:
                hands[a].remove(tile)
            visible.extend(taken)
            drawn = last_cut = None
        elif k == "dora":
            tile = TILES[e["dora_marker"]]
            indicators.append(tile)
            visible.append(tile)
            physical.append(tile)
        elif k == "reach_accepted":
            ready[a] = True
            scores[a] -= 1000
        elif k in ("hora", "ryukyoku"):
            finished = True
        elif k == "end_kyoku":
            if not finished:
                raise ValueError("incomplete hand")
            # Integrity check only. Hidden hands and the full wall are never model features.
            validate(physical,4)
            active = False
        elif k != "reach":
            raise ValueError("unsupported event")
    if active:
        raise ValueError("missing end_kyoku")
    return samples


def convert(job):
    import zstandard
    recent, compressed = job
    try:
        raw = zstandard.ZstdDecompressor().decompress(compressed, max_output_size=4000000)
        events = list(map(json.loads, raw.splitlines()))
        key = fingerprint(events)
        split = partition(key, recent)
        if not split:
            return key, "unsampled", 0, None
        cuts = [j for j,e in enumerate(events) if e["type"] == "dahai"]
        limit = 24 if split == "train" else 16
        chosen = set(random.Random(key).sample(cuts, min(len(cuts),limit)))
        samples = replay(events, chosen)
        if not samples:
            return key, "empty", 0, None
        return key, split, len(samples), json.dumps(samples,separators=(",",":"))+"\n"
    except (ValueError, KeyError, IndexError, StopIteration, TypeError, zstandard.ZstdError) as exc:
        return None, "rejected_"+type(exc).__name__, 0, None


def records(path):
    with tarfile.open(path, mode="r:") as archive:
        for member in archive:
            if member.isfile() and member.name.endswith(".mjai.json.zst"):
                if member.size > 1000000:
                    raise ValueError("oversized record")
                yield ("2026" in path.name, archive.extractfile(member).read())


def prepare(folder, output, workers):
    output.mkdir(parents=True,exist_ok=True)
    kept = set()
    report = {}
    with ExitStack() as ctx, ProcessPoolExecutor(workers) as pool:
        files = {s:ctx.enter_context(gzip.open(output/(s+".jsonl.gz"),"wt",compresslevel=1))
                 for s in ("train","validation","test","future")}
        for name, digest in ARCHIVES.items():
            with (folder/name).open("rb") as fp:
                if hashlib.file_digest(fp,"sha256").hexdigest() != digest:
                    raise ValueError("archive digest mismatch for "+name)
            stats = Counter()
            stream = records(folder/name)
            while batch := list(itertools.islice(stream, 1024)):
                for key,split,count,line in pool.map(convert, batch, chunksize=16):
                    stats["records"] += 1
                    if key in kept:
                        stats["duplicate"] += 1
                        continue
                    if line:
                        kept.add(key)
                        files[split].write(line)
                        stats[split+"_draws"] += count
                    stats[split] += 1
            report[name] = dict(sha256=digest, **stats)
            print(name, stats, flush=True)
    (output/"source.json").write_text(json.dumps(report,indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives",type=Path)
    parser.add_argument("cache",type=Path)
    parser.add_argument("--workers",type=int,default=8)
    args = parser.parse_args()
    prepare(args.archives, args.cache, args.workers)

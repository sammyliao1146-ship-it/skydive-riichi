"""Optional local batch accelerator for offline four-player simulations only."""
import ctypes
import random
import sys
from concurrent.futures import ProcessPoolExecutor

from calculator import FACES, INDEX, analyze, counts, parse, groups
from simulate import labels


class ClosedHandTable:
    def __init__(self, path):
        self.evaluate = ctypes.CDLL(str(path)).analyze14
        self.evaluate.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                  ctypes.POINTER(ctypes.c_int8), ctypes.POINTER(ctypes.c_uint64)]
        self.evaluate.restype = ctypes.c_int

    def __call__(self, hand, players, visible, melds):
        assert players == 4
        tiles = parse(hand)
        fixed = [t for _, group, _ in groups(melds, players) for t in group]
        assert len(tiles) + 3*len(melds) == 14
        known = counts(tiles + parse(visible) + fixed)
        distances = (ctypes.c_int8 * 34)()
        masks = (ctypes.c_uint64 * 34)()
        current = self.evaluate(bytes(counts(tiles)), bytes(known), distances, masks)
        if current == -2:
            raise ValueError("Invalid concealed tile count or known copies")
        result = dict(players=4, strategy="efficiency", shanten=current,
                      basis="shape_only", unseen_is_not_live_wall=True)
        if current == -1:
            return dict(result, status="complete_shape", next_tool="score_hand")
        choices = []
        for tile in dict.fromkeys(tiles):
            i = INDEX[tile]
            draws = {}
            mask = masks[i]
            while mask:
                bit = mask & -mask
                j = bit.bit_length() - 1
                draws[FACES[j]] = 4 - known[j]
                mask -= bit
            choices.append(dict(discard=tile, genbutsu=False, shanten=distances[i],
                                improving=draws, ukeire=sum(draws.values())))
        choices.sort(key=lambda c: (c["shanten"], -c["ukeire"],
                                     c["discard"].startswith("0"), INDEX[c["discard"]]))
        return dict(result, status="compare_discards", recommended_discard=choices[0]["discard"],
                    defense_fallback=False, candidates=choices)


def verify(job):
    path, seed, count, opened = job
    table = ClosedHandTable(path)
    rng = random.Random(seed)
    mismatches = []
    for test in range(count):
        deck = list(range(136))
        rng.shuffle(deck)
        if test % 5 == 0:  # stress rare four-of-a-kind states
            face = rng.randrange(34)
            deck.sort(key=lambda t: t//4 != face)
        elif test % 5 == 1:
            # Many overlapping sequences, dense one-suit hands.
            deck.sort(key=lambda t: t//36 != 0)
        melds = []
        if opened:
            for _ in range(1 + test % 4):
                while True:
                    start = rng.randrange(34)
                    faces = ([start, start+1, start+2] if start<27 and start%9<=6
                             and rng.randrange(2) else [start]*3)
                    rest = deck.copy()
                    group = []
                    for face in faces:
                        tile = next((t for t in rest if t//4 == face), None)
                        if tile is None:
                            break
                        rest.remove(tile)
                        group.append(tile)
                    if len(group)==3:
                        melds.append("".join(labels(group)))
                        deck = rest
                        break
        hand = "".join(labels(deck[:14-3*len(melds)]))
        visible = "".join(labels(deck[14:rng.randrange(14, 78)]))
        actual = table(hand, 4, visible, melds)
        expected = analyze(hand, 4, visible, melds)
        if expected != actual:
            e = {c['discard']:c for c in expected.get('candidates', [])}
            a = {c['discard']:c for c in actual.get('candidates', [])}
            diff = next(((v,a.get(k)) for k,v in e.items() if a.get(k)!=v), None)
            mismatches.append([hand,melds,expected["shanten"],actual["shanten"],diff])
    return mismatches


if __name__ == "__main__":
    with ProcessPoolExecutor(8) as pool:
        tasks = [(sys.argv[1], 19080+i+8*opened, 300, opened)
                 for opened in (False,True) for i in range(8)]
        bad = sum(pool.map(verify, tasks), [])
    print(len(bad), "mismatches of 4800 cases",bad[:3])
    if bad:
        raise SystemExit(1)

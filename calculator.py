"""Deterministic hand analysis. No game client, screenshots or persistent state."""

import re
from collections import Counter

from mahjong.constants import AKA_DORAS
from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules
from mahjong.meld import Meld
from mahjong.shanten import Shanten

FACES = tuple(f"{n}{s}" for s in "mpsz" for n in range(1, 8 if s == "z" else 10))
INDEX = {v: i for i, v in enumerate(FACES)}
INDEX.update({f"0{s}": INDEX[f"5{s}"] for s in "mps"})
GROUP = re.compile(r"([0-9]+)([mpsz])")


def parse(text):
    if not isinstance(text, str) or len(text) > 512:
        raise ValueError("牌串须为不超过 512 字符的字符串")
    text = "".join(text.lower().split())
    tiles = []
    pos = 0
    while pos < len(text):
        match = GROUP.match(text, pos)
        if not match:
            raise ValueError("用数字加 m/p/s/z，例如 123m456p789s1122z")
        digits, suit = match.groups()
        for digit in digits:
            tile = digit + suit
            if tile not in INDEX:
                raise ValueError("字牌只能用 1z 到 7z")
            tiles.append(tile)
        pos = match.end()
    return tiles


def counts(tiles):
    result = [0] * 34
    for tile in tiles:
        result[INDEX[tile]] += 1
    return result


def validate(tiles, players):
    if players not in (3, 4):
        raise ValueError("players 只能是 3 或 4")
    known = counts(tiles)
    if players == 3 and any(known[1:8]):
        raise ValueError("三麻没有二至八万")
    for i, count in enumerate(known):
        if count > 4:
            raise ValueError(f"{FACES[i]} 合计超过四张，请检查重复录入")
    for tile, count in Counter(tiles).items():
        if tile.startswith("0") and count > 1:
            raise ValueError("同花色最多一枚赤五")
    return known


def groups(melds, players):
    if len(melds) > 4:
        raise ValueError("最多四组面子")
    result = []
    for raw in melds:
        concealed = raw.startswith("ankan:")
        tiles = parse(raw.removeprefix("ankan:"))
        indices = sorted(INDEX[t] for t in tiles)
        if len(tiles) == 4 and len(set(indices)) == 1:
            kind = Meld.KAN
        elif concealed or len(tiles) != 3:
            raise ValueError("面子须为顺子、刻子或杠，暗杠用 ankan:1111z")
        elif len(set(indices)) == 1:
            kind = Meld.PON
        elif (players == 4 and indices[-1] < 27 and indices[0] // 9 == indices[-1] // 9
              and indices == list(range(indices[0], indices[0] + 3))):
            kind = Meld.CHI
        else:
            raise ValueError("面子不合法，三麻不可吃")
        result.append((kind, tiles, not concealed))
    return result


def analyze(hand, players=4, visible="", melds=(), threat_river="", strategy="efficiency"):
    tiles = parse(hand)
    fixed = groups(melds, players)
    size = len(tiles) + 3 * len(fixed)
    if size not in (13, 14):
        raise ValueError("手牌加已声明面子须为 13 或 14 张，每组面子计 3 张")
    river = parse(threat_river)
    if strategy not in ("efficiency", "defense") or (strategy == "defense" and not river):
        raise ValueError("防守模式须提供一个目标对手的非空 threat_river")
    safe = {INDEX[t] for t in river}
    exposed = [t for _, group, _ in fixed for t in group]
    # Keep a proposed discard in the known tiles: it cannot be drawn again.
    known = validate(tiles + exposed + parse(visible) + river, players)
    remaining = {i: 4 - n for i, n in enumerate(known)
                 if n < 4 and not (players == 3 and 1 <= i <= 7)}
    base = counts(tiles)
    current = Shanten.calculate_shanten(base)
    result = dict(players=players, strategy=strategy, shanten=current,
                  basis="shape_only", unseen_is_not_live_wall=True)
    if current == -1:
        return dict(result, status="complete_shape", next_tool="score_hand" if players == 4 else None)

    def evaluate(shape):
        distance = Shanten.calculate_shanten(shape)
        draws = {}
        for i, left in remaining.items():
            shape[i] += 1
            if Shanten.calculate_shanten(shape) < distance:
                draws[FACES[i]] = left
            shape[i] -= 1
        return dict(shanten=distance, improving=draws, ukeire=sum(draws.values()))

    if size == 13:
        return dict(result, status="await_draw", **evaluate(base))

    choices = []
    for tile in dict.fromkeys(tiles):
        index = INDEX[tile]
        after = base.copy()
        after[index] -= 1
        choices.append(dict(discard=tile, genbutsu=index in safe, **evaluate(after)))

    def rank(choice):
        tile = choice["discard"]
        return (strategy == "defense" and not choice["genbutsu"],
                choice["shanten"], -choice["ukeire"], tile.startswith("0"), INDEX[tile])

    choices.sort(key=rank)
    best = choices[0]
    return dict(result, status="compare_discards", recommended_discard=best["discard"],
                defense_fallback=strategy == "defense" and not best["genbutsu"],
                candidates=choices)


def score(hand, win_tile, method, seat, round_wind, melds=(), riichi=False,
          dora_indicators="", ura_indicators="", honba=0, sticks=0, rinshan=False, chankan=False):
    """Map physical copies to the library's 136-tile IDs, retaining red identity."""
    tiles = parse(hand)
    winning = parse(win_tile)
    fixed = groups(melds, 4)
    if rinshan and (method != "tsumo" or not any(k == Meld.KAN for k,_,_ in fixed)):
        raise ValueError("岭上开花须自摸且已有杠")
    if chankan and method != "ron":
        raise ValueError("抢杠须荣和")
    if len(tiles) + 3 * len(fixed) != 14 or len(winning) != 1 or winning[0] not in tiles:
        raise ValueError("和牌须包含一张明确的和牌张，手牌与面子合计 14 张")
    dora, ura = parse(dora_indicators), parse(ura_indicators)
    if len(dora) > 5 or (ura and (not riichi or len(ura) != len(dora))):
        raise ValueError("最多五张宝牌指示牌，里宝牌须立直且与表指示牌等量")
    all_tiles = tiles + [t for _, group, _ in fixed for t in group] + dora + ura
    validate(all_tiles, 4)
    has_red = any(t.startswith("0") for t in all_tiles)
    used = Counter()

    def physical(tile):
        base = 4 * INDEX[tile]
        if tile.startswith("0"):
            return base
        offset = used[tile] + int(has_red and base in AKA_DORAS)
        if offset > 3:
            raise ValueError("赤牌规则下四枚同色五须标出赤五")
        used[tile] += 1
        return base + offset

    ids = [physical(t) for t in tiles]
    win_id = ids[tiles.index(winning[0])]
    sets = []
    for kind, group, opened in fixed:
        group_ids = [physical(t) for t in group]
        ids.extend(group_ids)
        sets.append(Meld(kind, group_ids, opened=opened))
    config = HandConfig(is_tsumo=method == "tsumo", is_riichi=riichi,
                        is_rinshan=rinshan, is_chankan=chankan,
                        player_wind=INDEX[seat], round_wind=INDEX[round_wind],
                        tsumi_number=honba, kyoutaku_number=sticks,
                        options=OptionalRules(has_open_tanyao=True, has_aka_dora=has_red))
    value = HandCalculator.estimate_hand_value(
        ids, win_id, melds=sets, config=config, dora_indicators=[physical(t) for t in dora],
        ura_dora_indicators=[physical(t) for t in ura])
    if value.error:
        if value.error in (HandCalculator.ERR_NO_YAKU, HandCalculator.ERR_HAND_NOT_WINNING):
            return dict(status=value.error, method=method, points=None)
        raise ValueError(value.error)
    return dict(status="scored", method=method, han=value.han, fu=value.fu,
                yaku=[str(y) for y in value.yaku], points=value.cost,
                furiten_checked=False)

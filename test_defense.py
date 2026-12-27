"""Anonymized decisions transcribed from the three replay frames. No game account or round ID."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from calculator import INDEX, analyze, groups, parse, score
from human_defense import MODEL, OTHERS, assess, flush_read
import rounds
from train_defense import payments

# Self first, then left, opposite, right. Rendered discards already omit claimed tiles.
FRAMES = [
    ("1z", 45, [37000,25000,25000,13000], "12356m4405p0668s6m", "7s",
     ["5z4z5z8p2s9s","9p1m1p8m0m3s1s","6z2p1m9s7m4m","9s6s1s7m7z"],
     [[],["777z"],["123p","333z"],[]]),
    ("4z", 27, [25000,37000,25000,13000], "34m1337799p1105s5m", "2m6s7z",
     ["3z7z3z4z2m7z8m2m0p","5z7z2z9m2p7m8s6s9p7m4s6p","5z6z3p7m7p2p2z2p4m","5z6z5s9s2z8p1p3z1s8p"],
     [[],["555p","678p","6666m"],["2222s"],["999m"]]),
    ("3z", 18, [23000,39000,25000,13000], "4677m2478p33557s4s", "3p",
     ["4z2z9m4z6z7z2s2z5z3m6p6p","3z3z2z9s1s6z2s3s9m6z5z8p9p1p",
      "4z2z1p9s9m3m2s5z7z1s9p6p7z3p","1s4z6z1m5z1m8m9p4s9p2p"],
     [[],[],["888s","550m","456s"],["111z"]])
]

# Used after the public decision to check immediate ron only.
REVEAL = [("left","1234567788s","4z"), ("left","34m33s","3z"), ("opposite","6m456p","1z")]


def request(frame):
    seat, remaining, scores, hand, dora, rivers, melds = frame
    return dict(hand=hand, my_river=rivers[0], opponents={
        who:dict(river=rivers[j], melds=melds[j]) for j, who in enumerate(OTHERS, 1)},
        strategy="human", seat=seat, round_wind="1z", last=seat=="3z",
        remaining_tiles=remaining, scores=scores, dora_indicators=dora)


def snapshot(index, draw=False):
    args = request(FRAMES[index])
    state = dict(players=4, dora_indicators=[], seats={
        k:dict(name=k, river=[], hand=[], melds=[], riichi=False, nuki=[]) for k in rounds.seats(4)})
    for key in ("seat","round_wind","last"):
        state[key] = args.pop(key)
    me = rounds.SeatInput(hand=args.pop("hand"), river=args.pop("my_river"))
    rounds.change(state, me, rounds.Opponents(**args.pop("opponents")), initial=True, **args)
    if draw:
        state["last_draw"] = state["seats"]["me"]["hand"][-1]
    return state


def backtest(index, draw=False):
    state = snapshot(index, draw)
    with patch("human_policy.adjust", lambda *args: None):
        old = rounds.response("offline", 0, state)["analysis"]
    new = rounds.response("offline", 0, state)["analysis"]
    who, hand, seat = REVEAL[index]
    fixed = [m["tiles"] for m in state["seats"][who]["melds"]]
    waits = analyze(hand, melds=fixed)["improving"]
    assert not set(waits).intersection(state["seats"][who]["river"])
    ron = {t:score(hand+t, t, "ron", seat, "1z", fixed,
                   dora_indicators="".join(state["dora_indicators"]))["points"]["main"] for t in waits}
    def info(a):
        cut = a["recommended_discard"]
        return dict(cut=cut, shanten=a["candidates"][0]["shanten"], ukeire=a["candidates"][0]["ukeire"],
                    expected_loss=new["defense"]["by_tile"][cut]["expected_loss"], vs_target=ron.get(cut, 0))
    return dict(east=index+2, target=who, waits=ron, before=info(old), after=info(new))


class Defense(unittest.TestCase):
    def test_export_matches_training_report(self):
        report = json.loads((Path(__file__).parent/"simulation/defense/fit.json").read_text())
        self.assertEqual(hashlib.sha256(MODEL.read_bytes()).hexdigest(), report["sha256"])

    def test_snapshots_and_known_draws(self):
        for shown in (False, True):
            for i, (old, new, hit) in enumerate([("8s","5m",12000),("4m","1p",0),("6m","8p",5800)]):
                a = backtest(i, shown)
                self.assertEqual((a["before"]["cut"], a["after"]["cut"]), (old, new))
                self.assertEqual((a["before"]["vs_target"], a["after"]["vs_target"]), (hit, 0))
                self.assertEqual(a["before"]["shanten"], a["after"]["shanten"])
                self.assertLess(a["after"]["expected_loss"], a["before"]["expected_loss"])
        self.assertEqual(backtest(1)["waits"], {"2m":2000,"5m":2000})

    def test_flush_signals_and_negative_controls(self):
        self.assertEqual(flush_read(parse("9p1m1p8m0m3s1s"), groups(["777z"],4)), ("s",1))
        self.assertEqual(flush_read(parse("1279p99s"), groups(["456m","789m"],4)), ("m",2))
        for river, melds in [("19m19p",["555z"]), ("19m19p9s",["777z"]),
                             ("19m19p9s", ["456s","123m"]), ("19m19p9p", ["ankan:6666s"])]:
            self.assertEqual(flush_read(parse(river), groups(melds,4)), (None,0))

    def test_direct_cost_and_unchanged_efficiency(self):
        for i in range(3):
            state = snapshot(i)
            a = rounds.response("offline", 0, state)["analysis"]
            b = rounds.response("offline", 0, dict(state, strategy="auto"))["analysis"]
            self.assertNotIn("defense", b)
            self.assertEqual(a["human_model"]["baseline"], b["recommended_discard"])
            self.assertEqual(a["decision"]["expected_loss"], a["candidates"][0]["expected_loss"])
            self.assertEqual(a["recommended_discard"], a["candidates"][0]["discard"])
            self.assertEqual(a["defense"]["protect_lead"], i == 0)
            for row in a["candidates"]:
                details = a["defense"]["by_tile"][row["discard"]]["by_seat"]
                total = sum(x["ron_probability"]*x["points_if_ron"] for x in details.values())
                self.assertAlmostEqual(total, row["expected_loss"], delta=.25)
                self.assertEqual(row["improving"], next(r["improving"] for r in b["candidates"]
                                                       if r["discard"] == row["discard"]))
        self.assertEqual(a["risk_by_tile"]["6m"]["opposite"], "suji")
        target = a["defense"]["by_tile"]["6m"]["by_seat"]["opposite"]
        self.assertTrue(target["tanki_alert"])
        self.assertGreater(target["expected_loss"], 0)
        self.assertTrue(a["defense"]["opponents"]["opposite"]["dealer"])

    def test_genbutsu_red_and_passed_are_zero(self):
        state = snapshot(0)
        a = rounds.response("offline", 0, state)["analysis"]
        self.assertIn("left", a["threats"])
        self.assertEqual(a["defense"]["by_tile"]["5m"]["by_seat"]["left"]["expected_loss"], 0)
        state["seats"]["right"].update(riichi=True, passed=["8s"])
        a = rounds.response("offline", 0, state)["analysis"]
        self.assertEqual(a["defense"]["by_tile"]["8s"]["by_seat"]["right"]["ron_probability"], 0.)

    def test_lead_changes_utility_not_predicted_price(self):
        # Counterfactual public position with just one threat.
        state = snapshot(0)
        state["seats"]["opposite"]["melds"] = []
        leading = rounds.response("offline", 0, state)["analysis"]
        state["scores"] = [25000]*4
        tied = rounds.response("offline", 0, state)["analysis"]
        self.assertEqual(leading["defense"]["by_tile"], tied["defense"]["by_tile"])
        self.assertEqual((tied["recommended_discard"], leading["recommended_discard"]), ("8s","5m"))
        self.assertTrue(leading["defense"]["protect_lead"])
        self.assertFalse(tied["defense"]["protect_lead"])

    def test_four_fixed_sets_need_an_unseen_copy(self):
        state = snapshot(0)
        state["seats"]["left"]["melds"] = [dict(tiles=g) for g in ("777z","123s","456s","999m")]
        known, _ = rounds.inspect(state)
        known[INDEX["8s"]] = 4
        loss = assess(state, known, {"8s":dict.fromkeys(OTHERS, "unknown")})
        self.assertEqual(loss["by_tile"]["8s"]["by_seat"]["left"]["expected_loss"], 0)

    def test_no_invented_lead_or_concealed_features(self):
        state = snapshot(2)
        state["scores"] = None
        a = rounds.response("offline", 0, state)["analysis"]
        self.assertFalse(a["defense"]["protect_lead"])
        known, _ = rounds.inspect(state)
        state["seats"]["opposite"]["hand"] = ["6m"]
        self.assertEqual(assess(state, known, a["risk_by_tile"]),
                         {k:a["defense"][k] for k in ("model","opponents","by_tile")})
        known[INDEX["6m"]] = 4
        self.assertFalse(assess(state, known, a["risk_by_tile"])["by_tile"]["6m"]
                         ["by_seat"]["opposite"]["tanki_alert"])

    def test_only_immediate_ron_and_payer_debits_are_labels(self):
        events = [dict(type="dahai",actor=1), dict(type="hora",actor=0,target=1,deltas=[9000,-8000,0,0]),
                  dict(type="hora",actor=3,target=1,deltas=[0,-2000,0,2000])]
        self.assertEqual(payments(events, 0), {0:8000,3:2000})
        events.insert(1,dict(type="tsumo"))
        self.assertEqual(payments(events, 0), {})


if __name__ == "__main__":
    print(json.dumps([backtest(i) for i in range(3)], indent=2))

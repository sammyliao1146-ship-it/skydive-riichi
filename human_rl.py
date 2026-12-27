"""Four-player discard actor. Only ordinary, legal discard choices go to the policy."""
from contextvars import ContextVar
from functools import lru_cache
import json
import math
from pathlib import Path

from calculator import INDEX, counts
from human_defense import adjust
from human_policy import FEATURES, features
from round_strategy import dora
from yaku_paths import context, directions, fixed_faces

MODEL = Path(__file__).with_name("human_rl.json")
EXTRA = ["focus_cut", "outs_delta", "loss_delta", "loss_when_ahead", "red_or_dora_lost"]
COLUMNS = FEATURES + EXTRA
# Only set inside an isolated simulation worker. No sampler is accepted by the MCP.
rollout = ContextVar("rl_rollout", default=None)


@lru_cache(maxsize=1)
def model():
    p = json.loads(MODEL.read_text())
    if p["format"] != "riichi-ppo-v1" or p["columns"] != COLUMNS:
        raise ValueError("human_rl 模型特征不一致")
    w, b, out, base = p["actor"]
    if (len(w) != len(COLUMNS) or len(out) != len(b) or len(base) != 1 or not b or
            any(len(row) != len(b) for row in w) or
            not all(math.isfinite(v) for row in [*w,b,out,base] for v in row)):
        raise ValueError("human_rl 网络参数无效")
    return p


def logits(rows, actor):
    """Runtime uses Python only. Train-time matrix operations are tested against this path."""
    w, b, out, base = actor
    scores = []
    for x in rows:
        h = b.copy()
        for v, column in zip(x, w, strict=True):
            if v:
                for j, a in enumerate(column):
                    h[j] += v*a
        scores.append(base[0] + sum(math.tanh(z)*a for z,a in zip(h,out)))
    return scores


def eligible(state, result):
    """The action mask is fixed before sampling, including protected ready and fold decisions."""
    choices = result["candidates"]
    first = choices[0]
    cut = first["discard"]
    dec = result["decision"]
    if dec["reason"] == "fold" or first["shanten"] == 0:
        return [0]
    bonuses = [dora(INDEX[t], 4) for t in state["dora_indicators"]]
    marks = result["risk_by_tile"]
    safe = [k for k in result["threats"] if marks[cut][k] == "genbutsu"]
    risk_limit = 45 if result["defense"]["protect_lead"] else 90
    route = dec.get("yaku_route")
    if route:
        me, raw, values = context(state)
        fixed = fixed_faces(raw)
        shape = counts(me["hand"])

    def lost(t):
        return bonuses.count(INDEX[t]) + t.startswith("0")

    valid = [0]
    for j, c in enumerate(choices[1:], 1):
        t = c["discard"]
        if (c["shanten"] != first["shanten"] or lost(t) > lost(cut)
                or c["ukeire"] < max(1, first["ukeire"]-min(6, first["ukeire"]//4))
                or c["expected_loss"] > first["expected_loss"] + risk_limit
                or any(marks[t][k] != "genbutsu" for k in safe)):
            continue
        if "continuation_score" in first and c.get("continuation_score", -math.inf) < .9*first["continuation_score"]:
            continue
        if route:
            rest = shape.copy()
            rest[INDEX[t]] -= 1
            if route not in directions(rest, fixed, values, c["shanten"]):
                continue
        valid.append(j)
    return valid


def observations(state, known, result, valid):
    choices = result["candidates"]
    base = choices[0]
    rows = features(state, known, choices)
    bonuses = [dora(INDEX[t], 4) for t in state["dora_indicators"]]
    x = []
    for j in valid:
        c = choices[j]
        delta = (c["expected_loss"]-base["expected_loss"])/100.
        t = c["discard"]
        x.append(rows[j] + (j == 0, (c["ukeire"]-base["ukeire"])/6, delta,
                            delta*result["defense"]["protect_lead"],
                            bonuses.count(INDEX[t])+t.startswith("0")))
    return x


def apply(state, known, result):
    choices = result["candidates"]
    original = choices[0]["discard"]
    sampling = rollout.get()
    identity = "training" if sampling else model()["id"]
    info = result["human_model"] = dict(id=identity, baseline=original, reason="agree", changed=False)
    # Use the existing safety model before defining the distribution, never override
    # an action after it was sampled by PPO.
    adjust(state, known, result)
    reference = choices[0]["discard"]
    valid = eligible(state, result)
    if len(valid) == 1:
        action = 0
        top = [{"discard":reference,"share":1.}]
    else:
        rows = observations(state, known, result, valid)
        if sampling:
            action = sampling(rows)
            top = []
        else:
            scores = logits(rows, model()["actor"])
            order = sorted(range(len(valid)), key=lambda j:(-scores[j], choices[valid[j]]["discard"]))
            action = order[0]
            unscaled = [math.exp(s-scores[action]) for s in scores]
            total = sum(unscaled)
            top = [dict(discard=choices[valid[j]]["discard"], share=round(unscaled[j]/total, 6))
                   for j in order[:3]]
    chosen = choices.pop(valid[action])
    choices.insert(0, chosen)
    tile = chosen["discard"]
    if action:
        decision = result["decision"]
        if "yaku_route" in decision:
            me, raw, values = context(state)
            rest = counts(me["hand"])
            rest[INDEX[tile]] -= 1
            decision["routes"] = directions(rest, fixed_faces(raw), values, chosen["shanten"])
        decision.update(selected_ukeire=chosen["ukeire"], expected_loss=chosen["expected_loss"])
    info.update(top=top, changed=tile != original, reason="ppo" if action else info["reason"])
    result["rl_policy"] = dict(id=identity, reference=reference, choices=len(valid),
                               mode="constrained" if len(valid)==1 else "sample" if sampling else "greedy")

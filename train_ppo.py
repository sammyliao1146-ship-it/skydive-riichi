"""On-policy, clipped PPO. Each counted hand goes from a complete deal through settlement."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import time

import numpy as np

from human_rl import COLUMNS, EXTRA, FEATURES, rollout
from match_distribution import Match, configure, standings
from rl_learning import Adam, backward, forward, log_probs, network, offsets
from style_game import Table
from style_trials import CHALLENGE

RANK_REWARD = (1., .3, -.3, -1.2)
CLIP = .2
GAMMA, LAMBDA = .997, .97
ACTOR_LR, CRITIC_LR = .00045, .002
EPOCHS, MINIBATCH = 4, 512
HANDS_PER_TASK = 100
TASKS_PER_UPDATE = 25
SEED = 772731


def load_bc(path):
    with np.load(path, allow_pickle=False) as raw:
        if raw["features"].tolist() != FEATURES:
            raise ValueError("pretrain features changed")
        actor = [raw[f"arr_{j}"] for j in range(4)]
    actor[0] = np.pad(actor[0], ((0,len(EXTRA)),(0,0)))
    return actor


def collect(job):
    """One frozen actor, independent RNG streams for shuffling, seating and sampling."""
    actor, task = job
    rng = random.Random(f"seats/{SEED}/{task}")
    actions = random.Random(f"actions/{SEED}/{task}")
    rows, sizes, labels, logp, rewards, done = [], [], [], [], [], []
    counts = Counter()
    def choose(options):
        x = np.asarray(options, dtype="f")
        z = forward(actor, x)[0]
        p = np.exp(z-z.max())
        p /= p.sum()
        a = min(len(p)-1, int(p.cumsum().searchsorted(actions.random(), side="right")))
        rows.append(x)
        sizes.append(len(x))
        labels.append(a)
        logp.append(float(np.log(p[a])))
        rewards.append(0.)
        done.append(False)
        return a

    token = rollout.set(choose)
    try:
        active = False
        name = list(CHALLENGE)[task % len(CHALLENGE)]
        for i in range(HANDS_PER_TASK):
            if not active:
                match = Match(4 if (task//len(CHALLENGE)) % 2 == 0 else 8)
                styles = list(CHALLENGE[name]) + ["human_rl"]
                rng.shuffle(styles)
                hero = styles.index("human_rl")
                begin = len(done)
                active = True
            wall = list(range(136))
            random.Random(f"ppo/{SEED}/{task}/{i}").shuffle(wall)
            stats = [Counter() for _ in range(4)]
            before = match.scores[hero]
            event, repeat = Table(match, styles, wall, stats).run()
            abort = event in ("four_riichi", "four_winds", "four_kans")
            end = match.advance(repeat, abort or event in ("draw","nagashi"), abort)
            counts.update(hands=1, eligible_turns=stats[hero]["turns"],
                          wins=stats[hero]["ron"]+stats[hero]["tsumo"], deal_in=stats[hero]["deal_in"])
            gain = (match.scores[hero]-before)/24000.
            if end:
                rank = standings(match.scores).index(hero)
                gain += RANK_REWARD[rank]
                counts["rank"+str(rank+1)] += 1
                counts["matches"] += 1
                active = False
            # Results of forced turns accrue to the last genuine policy decision.
            # Never carry a reward across a game reset or invent a rank at a cutoff.
            if len(done) > begin:
                rewards[-1] += gain
                done[-1] = bool(end) or i == HANDS_PER_TASK-1
        counts["truncated"] = int(active)
    finally:
        rollout.reset(token)
    counts["decisions"] = len(done)
    return (np.concatenate(rows), np.array(sizes), np.array(labels), np.array(logp, "f"),
            np.array(rewards, "f"), np.array(done), counts)


def advantages(reward, value, done):
    """GAE over decision time. The last state of a task has zero bootstrap."""
    adv = np.empty_like(value)
    last = nxt = 0.
    for t in range(len(reward)-1, -1, -1):
        if done[t]:
            last = nxt = 0.
        last = reward[t] + GAMMA*nxt - value[t] + GAMMA*LAMBDA*last
        adv[t] = last
        nxt = value[t]
    return adv


def policy_gradient(z, start, group, y, old, advantage):
    """Derivative of negative clipped surrogate plus entropy regularization."""
    logp = log_probs(z, start, group)
    p = np.exp(logp)
    delta = logp[y]-old
    ratio = np.exp(delta)
    clipped = ((advantage >= 0) & (ratio > 1+CLIP)) | ((advantage < 0) & (ratio < 1-CLIP))
    active = np.where(clipped, 0., ratio*advantage)
    entropy = -np.add.reduceat(p*logp, start)
    grad = p.copy()
    grad[y] -= 1.
    grad *= active[group]
    grad += .003*p*(logp+entropy[group])
    grad /= len(y)
    return grad, (float((ratio-1-delta).mean()), float((np.abs(ratio-1) > CLIP).mean()), float(entropy.mean()))


class Trainer:
    def __init__(self, bc):
        self.rng = np.random.default_rng(SEED)
        self.actor = load_bc(bc)
        self.critic = network(self.rng, len(COLUMNS))
        self.opt_a, self.opt_c = Adam(self.actor), Adam(self.critic)

    def update(self, chunks):
        x, sizes, labels, old, rewards, done = (
            np.concatenate([c[j] for c in chunks]) for j in range(6))
        starts, group = offsets(sizes)
        n = len(starts)
        # Permutation-invariant critic sees the public candidates, never the sampled action.
        state = np.add.reduceat(x, starts, axis=0)/sizes.astype("f")[:,None]
        value = forward(self.critic, state)[0]
        adv = advantages(rewards, value, done)
        target = adv + value
        adv = (adv-adv.mean())/(adv.std()+1e-6)
        # Detect stale trajectories and mask mismatches before a weight update.
        z = forward(self.actor, x)[0]
        logp = log_probs(z, starts, group)
        error = float(np.max(np.abs(logp[starts+labels]-old)))
        if error > 1e-4 or not np.isfinite(error):
            raise ValueError(f"off-policy data: {error}")
        trace = []
        for epoch in range(EPOCHS):
            order = self.rng.permutation(n)
            epoch_kl = []
            for j in range(0, n, MINIBATCH):
                take = order[j:j+MINIBATCH]
                s, g = offsets(sizes[take])
                inputs = x[(starts[take]-s)[g]+np.arange(len(g))]
                z, h = forward(self.actor, inputs)
                grad, stats = policy_gradient(z, s, g, s+labels[take], old[take], adv[take])
                self.opt_a.step(self.actor, backward(self.actor, inputs, h, grad), ACTOR_LR, .5)
                v, hidden = forward(self.critic, state[take])
                diff = v-target[take]
                self.opt_c.step(self.critic, backward(self.critic, state[take], hidden, diff/len(take)),
                                CRITIC_LR, .5)
                trace.append((*stats, float((diff*diff).mean())))
                epoch_kl.append(stats[0])
            if np.mean(epoch_kl) > .015:
                break
        return dict(steps=len(trace), max_logp_error=error, reward=float(rewards.sum()),
                    **dict(zip(("kl","clip_fraction","entropy","value_mse"), np.mean(trace,axis=0).tolist())))


def export(actor, hands):
    return dict(format="riichi-ppo-v1", id=f"jade-throne-ppo-{hands}", columns=COLUMNS,
                actor=[a.tolist() for a in actor], hands=hands)


def train(bc, output, table, workers, updates):
    started = time.monotonic()
    learner = Trainer(bc)
    initial = [a.copy() for a in learner.actor]
    output.mkdir(parents=True, exist_ok=True)
    if (output/"updates.jsonl").exists():
        raise FileExistsError("choose a fresh output directory")
    total = Counter()
    collected = optimized = 0.
    with (output/"updates.jsonl").open("x") as log, ProcessPoolExecutor(
            workers, initializer=configure, initargs=(table,)) as pool:
        for step in range(updates):
            tick = time.monotonic()
            jobs = [(learner.actor, step*TASKS_PER_UPDATE+j) for j in range(TASKS_PER_UPDATE)]
            chunks = list(pool.map(collect, jobs))
            elapsed = time.monotonic()-tick
            collected += elapsed
            counters = sum((c[-1] for c in chunks), Counter())
            assert counters["hands"] == TASKS_PER_UPDATE*HANDS_PER_TASK
            total.update(counters)
            tick = time.monotonic()
            info = learner.update(chunks)
            optimized += time.monotonic()-tick
            row = dict(update=step+1, total_hands=total["hands"], batch=counters, **info,
                       rollout_seconds=elapsed, seconds=time.monotonic()-started)
            log.write(json.dumps(row, allow_nan=False)+"\n")
            log.flush()
            # Checkpoints stay in the offline working folder, never replace a live policy.
            (output/"checkpoint.json").write_text(json.dumps(export(learner.actor, total["hands"])))
            print(step+1, total["hands"], counters["decisions"], round(info["kl"],6),
                  round(row["seconds"],2), flush=True)
    seconds = time.monotonic()-started
    assert total["hands"] == updates*TASKS_PER_UPDATE*HANDS_PER_TASK
    netpath = output/"human_rl.json"
    netpath.write_text(json.dumps(export(learner.actor, total["hands"]), separators=(",",":"), allow_nan=False)+"\n")
    report = dict(counts=total, seed=SEED, updates=updates, steps=learner.opt_a.t, workers=workers,
                  gamma=GAMMA, gae_lambda=LAMBDA, clip=CLIP, epochs=EPOCHS, minibatch=MINIBATCH,
                  actor_lr=ACTOR_LR, critic_lr=CRITIC_LR, rank_rewards=RANK_REWARD,
                  seconds=seconds, rollout_seconds=collected, optimize_seconds=optimized,
                  hands_per_second=total["hands"]/seconds,
                  actor_shift_l2=float(np.sqrt(sum(np.sum((a-b)**2) for a,b in zip(initial, learner.actor)))),
                  bc_sha256=hashlib.sha256(bc.read_bytes()).hexdigest(),
                  sha256=hashlib.sha256(netpath.read_bytes()).hexdigest())
    (output/"ppo.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("bc", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--table", type=Path)
    cli.add_argument("--workers", type=int, default=5)
    cli.add_argument("--updates", type=int, default=40)
    opts = cli.parse_args()
    train(opts.bc, opts.output, opts.table, opts.workers, opts.updates)

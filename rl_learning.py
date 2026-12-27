"""Offline NumPy training. Candidate-level MLP and variable-width softmax shared by BC and PPO."""
import argparse
import hashlib
import json
from pathlib import Path
import time

import numpy as np

from human_policy import FEATURES
from train_human import Dataset


def network(rng, inputs, width=32):
    w = rng.normal(0, np.sqrt(2/(inputs+width)), (inputs, width)).astype("f")
    out = rng.normal(0, 1/np.sqrt(width), width).astype("f")
    return [w, np.zeros(width, "f"), out, np.zeros(1, "f")]


def forward(net, x):
    w, b, out, base = net
    h = np.tanh(x @ w + b)
    return h @ out + base, h


def backward(net, x, h, derivative):
    dh = derivative[:, None] * net[2] * (1-h*h)
    return [x.T @ dh, dh.sum(axis=0), h.T @ derivative, derivative.sum(keepdims=True)]


class Adam:
    def __init__(self, net):
        self.m = [np.zeros_like(a) for a in net]
        self.v = [np.zeros_like(a) for a in net]
        self.t = 0

    def step(self, net, grad, lr, max_norm=1.):
        norm = np.sqrt(sum(float((g*g).sum()) for g in grad))
        if not np.isfinite(norm):
            raise ArithmeticError("nonfinite gradient")
        scale = min(1., max_norm/max(norm, 1e-12))
        self.t += 1
        factor = lr * np.sqrt(1-.999**self.t)/(1-.9**self.t)
        for w, m, v, g in zip(net, self.m, self.v, grad, strict=True):
            g *= scale
            m *= .9
            m += .1*g
            v *= .999
            v += .001*g*g
            w -= factor*m/(np.sqrt(v)+1e-8)


def offsets(size):
    starts = np.cumsum(size)-size
    return starts, np.repeat(np.arange(len(size)), size)


def log_probs(z, start, group):
    shifted = z - np.maximum.reduceat(z, start)[group]
    return shifted - np.log(np.add.reduceat(np.exp(shifted), start))[group]


def metrics(net, data):
    correct, loss = 0, 0.
    for a in range(0, len(data.size), 2048):
        size = data.size[a:a+2048]
        lo = data.start[a]
        y = data.y[a:a+len(size)]-lo
        x = data.x[lo:lo+size.sum()]
        start, group = offsets(size)
        z = forward(net, x)[0]
        best = np.maximum.reduceat(z, start)
        top = np.minimum.reduceat(np.where(z == best[group], np.arange(len(z)), len(z)), start)
        correct += int((top == y).sum())
        loss -= float(log_probs(z, start, group)[y].sum())
    n = len(data.size)
    return dict(games=data.games, decisions=n, nll=loss/n, top1=correct/n)


def pretrain(cache, output, epochs=14, seed=6713):
    started = time.monotonic()
    rng = np.random.default_rng(seed)
    train = Dataset(cache, "train")
    val = Dataset(cache, "validation")
    net = network(rng, len(FEATURES))
    optimizer = Adam(net)
    report = dict(seed=seed, games=train.games, decisions=len(train.size),
                  candidate_rows=len(train.x), history=[], source=json.loads((cache/"source.json").read_text()))
    best = float("inf")
    for epoch in range(epochs):
        # Each example is a complete set of discard choices, including red fives.
        for a in rng.permutation(np.arange(0, len(train.size), 512)):
            size = train.size[a:a+512]
            lo = train.start[a]
            y = train.y[a:a+len(size)]-lo
            x = train.x[lo:lo+size.sum()]
            start, group = offsets(size)
            z, h = forward(net, x)
            grad = np.exp(log_probs(z, start, group))
            grad[y] -= 1
            optimizer.step(net, backward(net, x, h, grad/len(y)), .004*(.2+.8*(1-epoch/epochs)))
        stats = metrics(net, val)
        report["history"].append(stats)
        if stats["nll"] < best:
            best = stats["nll"]
            report["selected_epoch"] = epoch+1
            selected = [a.copy() for a in net]
        print(epoch+1, stats, round(time.monotonic()-started, 2), flush=True)
    report["fit_seconds"] = time.monotonic()-started
    output.mkdir(exist_ok=True, parents=True)
    np.savez(output/"bc.npz", *selected, features=FEATURES)
    report["sha256"] = hashlib.sha256((output/"bc.npz").read_bytes()).hexdigest()
    for split in ("test", "future"):
        report[split] = metrics(selected, Dataset(cache, split))
    report["total_seconds"] = time.monotonic()-started
    (output/"pretrain.json").write_text(json.dumps(report, indent=2)+"\n")
    print(report["test"], report["future"], report["total_seconds"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("cache", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    pretrain(args.cache, args.output)

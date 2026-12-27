"""Offline grouped softmax. Every decision contributes once, regardless of the number of cuts."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import itertools
import json
from pathlib import Path
import time

from calculator import FACES, counts, groups
from human_policy import FEATURES, features
from match_distribution import configure
import round_strategy


def choices_for(state, known):
    me = state["seats"]["me"]
    hand = me["hand"]
    melds = [x["tiles"] for x in me["melds"]]
    own = counts(hand+[t for _,g,_ in groups(melds,4) for t in g])
    exposed = "".join(t*(n-m) for t,n,m in zip(FACES,known,own))
    result = round_strategy.analyze("".join(hand),4,exposed,melds)
    return sorted(result.get("candidates",[]),key=lambda c:c["discard"])


def matrix_chunk(job):
    batch,mask_draw = job
    import numpy as np
    rows, sizes, labels = [], [], []
    for line in batch:
        for j,(state,known,label) in enumerate(json.loads(line)):
            # start_round snapshots have no known last draw. Teach that case as well.
            if mask_draw and j%3 == 0:
                state["last_draw"] = None
            choices = choices_for(state,known)
            if len(choices) < 2:
                continue
            labels.append([c["discard"] for c in choices].index(label))
            sizes.append(len(choices))
            rows.extend(features(state,known,choices))
    return np.asarray(rows,dtype=np.float32), sizes, labels


def chunks(fp, count):
    while batch := list(itertools.islice(fp,count)):
        yield batch


def design(cache, split, workers, table):
    import numpy as np
    start = time.monotonic()
    sizes, labels, games = [], [], 0
    with gzip.open(cache/(split+".jsonl.gz"),"rt") as fp, (cache/(split+".f32")).open("wb") as dest:
        with ProcessPoolExecutor(workers,initializer=configure,initargs=(table,)) as pool:
            for block in chunks(fp,512):
                jobs = [(block[i:i+16],split=="train") for i in range(0,len(block),16)]
                for rows,n,y in pool.map(matrix_chunk,jobs):
                    if rows.size and rows.shape[1] != len(FEATURES):
                        raise ValueError("feature columns")
                    rows.tofile(dest)
                    sizes.extend(n)
                    labels.extend(y)
                games += len(block)
                if games%2048 == 0:
                    print(split,games,len(sizes),round(time.monotonic()-start,1),flush=True)
    np.savez(cache/(split+".npz"),games=games, sizes=sizes, labels=labels, columns=FEATURES)
    print(split,"games",games,"decisions",len(sizes),"candidates",sum(sizes),flush=True)


class Dataset:
    def __init__(self, cache, split):
        import numpy as np
        with np.load(cache/(split+".npz"),allow_pickle=False) as meta:
            if list(meta["columns"]) != FEATURES:
                raise ValueError("regenerate feature matrices")
            self.games = int(meta["games"])
            self.size = meta["sizes"]
            self.start = np.cumsum(self.size)-self.size
            self.y = self.start+meta["labels"]
        self.x = np.memmap(cache/(split+".f32"),dtype=np.float32,mode="r",
                           shape=(int(self.size.sum()),len(FEATURES)))
        self.group = np.repeat(np.arange(len(self.size),dtype=np.int32),self.size)

    def objective(self, beta, ridge=0):
        import numpy as np
        # Stabilize the log-sum-exp independently for each set of legal choices.
        z = self.x @ beta.astype(np.float32)
        z -= np.maximum.reduceat(z,self.start)[self.group]
        probs = np.exp(z)
        denom = np.add.reduceat(probs,self.start)
        loss = np.mean(np.log(denom)-z[self.y],dtype=np.float64)
        probs /= denom[self.group]
        probs[self.y] -= 1.
        grad = (self.x.T @ probs).astype(np.float64)/len(self.size)
        return loss+ridge*(beta@beta)/2, grad+ridge*beta


def fit(cache, output):
    import numpy as np
    from scipy.optimize import minimize
    train = Dataset(cache,"train")
    validation = Dataset(cache,"validation")
    history = []
    # Selection uses validation log loss only. Test years are not opened during fit.
    def record(beta):
        loss,_ = validation.objective(beta)
        history.append((loss,beta.copy()))
        if len(history)%10==0:
            print("iteration",len(history),"validation nll",round(float(loss),6),flush=True)

    result = minimize(train.objective, np.zeros(len(FEATURES)), args=(0.0001,),
                      method="L-BFGS-B", jac=True, callback=record,
                      options=dict(maxiter=100,ftol=1e-8,gtol=1e-6))
    if not history or not np.isfinite(result.fun):
        raise RuntimeError(str(result.message))
    selected = min(range(len(history)),key=lambda i:history[i][0])
    loss, beta = history[selected]
    model = dict(format="conditional-logit-v1", id="jade-throne-2019-v1",
                 games=train.games, decisions=len(train.size), features=FEATURES,
                 weights=beta.round(9).tolist())
    output.write_text(json.dumps(model,indent=2,allow_nan=False)+"\n")
    info = dict(train_games=train.games, train_decisions=len(train.size),
                candidate_rows=len(train.x), train_nll=train.objective(beta)[0],
                validation_games=validation.games,validation_decisions=len(validation.size),
                validation_nll=loss,ridge=0.0001,iterations=len(history),
                selected_iteration=selected+1,stop=str(result.message))
    (cache/"fit.json").write_text(json.dumps(info,indent=2)+"\n")
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cache",type=Path)
    cli.add_argument("--output",type=Path,required=True)
    cli.add_argument("--table",type=Path)
    cli.add_argument("--workers",type=int,default=8)
    cli.add_argument("--reuse-matrix",action="store_true")
    args = cli.parse_args()
    if not args.reuse_matrix:
        for split in ("train","validation"):
            design(args.cache,split,args.workers,args.table)
    fit(args.cache,args.output)

"""Fit an alternative tree score and calibrate its combination on held-out games."""
import argparse
import json
from pathlib import Path

from train_human import Dataset


def train(cache, output):
    import numpy as np
    from scipy.optimize import minimize
    from sklearn.ensemble import HistGradientBoostingClassifier

    data, val = (Dataset(cache,s) for s in ("train","validation"))
    y = np.zeros(len(data.x),dtype=np.uint8)
    y[data.y] = 1
    base = json.loads((cache/"logit.json").read_text())
    linear = val.x@np.array(base["weights"])

    def loss(z):
        mx = np.maximum.reduceat(z,val.start)
        return float((np.log(np.add.reduceat(np.exp(z-mx[val.group]),val.start))+mx-z[val.y]).mean())

    def metrics(z):
        mx = np.maximum.reduceat(z,val.start)
        ix = np.minimum.reduceat(np.where(z==mx[val.group],np.arange(len(z)),len(z)),val.start)
        return dict(nll=loss(z),top1=float((ix==val.y).mean()))

    clf = HistGradientBoostingClassifier(learning_rate=.14,max_iter=96,max_leaf_nodes=31,
                                         min_samples_leaf=120,max_bins=64,l2_regularization=1.,
                                         early_stopping=False,random_state=1226,verbose=1)
    clf.fit(data.x,y)
    z = clf.decision_function(val.x)
    best = minimize(lambda w:loss(linear*w[0]+z*w[1]),[.5,.5],bounds=((0,2),(0,2)))
    if not best.success:
        raise RuntimeError(str(best.message))
    combined = linear*best.x[0]+z*best.x[1]
    report = dict(linear=metrics(linear), trees=metrics(z), combined=metrics(combined),
                  mix=best.x.tolist())
    # Numeric split nodes only. The common intercept cancels in the grouped softmax.
    # Pin sklearn for this training-only export and check the portable implementation below.
    trees = []
    for t, in clf._predictors:
        trees.append([[round(float(n["value"]),10)] if n["is_leaf"] else
                      [int(n["feature_idx"]),float(n["num_threshold"]),int(n["left"]),int(n["right"])]
                      for n in t.nodes])
    base.update(format="logit-hist-v1",trees=trees,mix=best.x.tolist(),id="jade-throne-2019-v2")
    from human_policy import logits
    portable = np.array(logits(val.x[:8192],base))
    error = abs((portable-portable[0])-(combined[:8192]-combined[0])).max()
    if error > 1e-6:
        raise ValueError(f"tree export mismatch {error}")
    report["export_max_error"] = float(error)
    print(report,flush=True)
    (cache/"ensemble_fit.json").write_text(json.dumps(report,indent=2)+"\n")
    output.write_text(json.dumps(base,separators=(",",":"),allow_nan=False)+"\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cache",type=Path)
    cli.add_argument("--output",type=Path,required=True)
    args = cli.parse_args()
    train(args.cache,args.output)

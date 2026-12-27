"""Numerical tests run with requirements-training.txt, separately from the MCP runtime."""
import unittest
import numpy as np

from human_rl import COLUMNS, logits
from rl_learning import backward, forward, log_probs, network, offsets
from train_ppo import CLIP, GAMMA, LAMBDA, advantages, policy_gradient


class NumericalChecks(unittest.TestCase):
    def test_portable_actor_forward_and_gradient(self):
        rng = np.random.default_rng(401)
        net = [x.astype(float) for x in network(rng, len(COLUMNS))]
        x = rng.normal(size=(23,len(COLUMNS)))
        z,h = forward(net,x)
        np.testing.assert_allclose(logits(x.tolist(),[a.tolist() for a in net]),z,atol=1e-10)
        d = rng.normal(size=len(z))
        grad = backward(net,x,h,d)
        for a,g in zip(net,grad):
            direction = rng.normal(size=a.shape)
            a += direction*1e-6
            high = forward(net,x)[0]@d
            a -= direction*2e-6
            low = forward(net,x)[0]@d
            a += direction*1e-6
            self.assertAlmostEqual((high-low)/2e-6,float((direction*g).sum()),places=6)

    def test_both_sides_of_clip_against_finite_differences(self):
        z = np.array([.1,.8, -.5,.1,.3, .15,.4, -.7,.9,.3])
        start, group = offsets(np.array([2,3,2,3]))
        labels = start+np.array([0,1,0,0])
        old = log_probs(z,start,group)[labels]-np.log([1.4,.55,.97,1.15])
        adv = np.array([1.,-.5,1.2,-.3])
        def objective(z):
            lp = log_probs(z,start,group)
            ratio = np.exp(lp[labels]-old)
            return (-np.minimum(adv*ratio,adv*np.clip(ratio,1-CLIP,1+CLIP)).sum()
                    + .003*(np.exp(lp)*lp).sum())/len(start)
        grad, monitor = policy_gradient(z,start,group,labels,old,adv)
        self.assertAlmostEqual(monitor[1], .5)
        numeric = [(objective(z+e)-objective(z-e))/2e-6 for e in np.eye(len(z))*1e-6]
        np.testing.assert_allclose(grad,numeric,atol=1e-8)

    def test_gae_resets_at_episode_boundary(self):
        v = np.array([.3,.5,.1])
        a = advantages(np.array([0.,1.,-1.2]),v,np.array([False,True,True]))
        np.testing.assert_allclose(a,[GAMMA*.5-.3+GAMMA*LAMBDA*.5,.5,-1.3])
        changed = advantages(np.array([0.,1.,7.]),v,np.array([False,True,True]))
        np.testing.assert_allclose(a[:2],changed[:2])


if __name__=="__main__":
    unittest.main()

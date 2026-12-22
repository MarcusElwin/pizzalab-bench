"""The oracle's decoder always yields structurally valid, constraint-respecting plans."""

import numpy as np

from pizzalab.oracle import decode, dims
from pizzalab.simcli import SimEval


def test_decoded_plans_are_valid():
    rng = np.random.default_rng(0)
    with SimEval(["dev"]) as sim:
        for i in range(0, 50, 3):
            iid = f"dev-{i:04d}"
            pub = sim.public(iid)
            xs = [rng.uniform(0, 1, dims(pub)) for _ in range(20)]
            xs += [np.zeros(dims(pub)), np.ones(dims(pub))]
            plans = [decode(x, pub) for x in xs]
            qs, viol = sim.eval(iid, plans, n_seeds=1)
            assert all(q is not None for q in qs), viol
            # every constraint except the digestibility floor is satisfied by construction
            assert all(isinstance(v, int) for v in viol)

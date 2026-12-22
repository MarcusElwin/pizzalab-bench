"""M3: split generation and the KS stratification check, with throwaway secrets."""

import json
import secrets

import pytest

from pizzalab import generator
from pizzalab.paths import CANARY, DATA, split_spec


@pytest.fixture(scope="module")
def splits(tmp_path_factory):
    d = tmp_path_factory.mktemp("splits")
    out = {}
    split = "private-holdout"
    key = d / f"{split}.key"
    key.write_text(secrets.token_hex(32))
    generator.generate(split, 100, d / split, key)
    out[split] = (f"{split}={d / split / 'manifest.json'}:{key}", d / split / "manifest.json")
    out["dev"] = (split_spec("dev"), DATA / "dev" / "manifest.json")
    return out


def test_holdout_manifest_is_ids_only(splits):
    _, m = splits["private-holdout"]
    assert not (m.parent / "tasks").exists()
    man = json.loads(m.read_text())
    assert man["canary"] == CANARY
    assert set(man["instances"][0]) == {"instance_id", "index", "revision", "family"}


def test_same_stratification_and_ks(splits):
    a = generator.knob_table(*splits["dev"])
    b = generator.knob_table(*splits["private-holdout"])
    ca, cb = generator.strata_counts(a), generator.strata_counts(b)
    assert set(ca) == set(cb)
    assert all(abs(ca[k] / len(a) - cb[k] / len(b)) < 0.02 for k in ca)
    ood = sum(k["ood"] for k in b)
    assert 17 <= ood <= 20
    ps = generator.ks_check(a, b)
    assert all(p > generator.KS_MIN_P for p in ps.values()), ps

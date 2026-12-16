"""Validate scenario analyses: load-growth sweep and N-1 contingency, incl. that
they restore the base case exactly and compose with proposals."""
import os, importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = os.path.join(tol.FEEDERS_DIR, "13Bus", "IEEE13Nodeckt.dss")


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel3", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_load_growth_monotonic_and_restores():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    base = f.summary()["losses_kw"]
    sw = f.load_growth_sweep(1.0, 1.5, 0.1, 0.95)
    losses = [r["losses_kw"] for r in sw["rows"]]
    vmins = [r["vmin"] for r in sw["rows"]]
    assert losses == sorted(losses)                 # more load -> more losses
    assert vmins == sorted(vmins, reverse=True)     # more load -> lower voltage
    assert sw["first_violation"] is not None        # violates 0.95 within 150%
    assert abs(f.summary()["losses_kw"] - base) < 0.1   # base restored exactly


def test_n1_ranks_source_line_worst_and_restores():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    base = f.summary()["losses_kw"]
    res = f.n_minus_1(0.95)
    # the substation-side line 650632 islands the whole feeder -> most severe
    assert res[0]["line"] == "650632"
    assert res[0]["n_islanded"] >= 10
    assert abs(f.summary()["losses_kw"] - base) < 0.1   # all lines re-enabled


def test_scenarios_compose_with_proposals():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    base_viol = f.load_growth_sweep(1.0, 1.5, 0.1, 0.95)["first_violation"]
    f.cut_in("650632", "cb", (150, 275), 1000, 1400, tap_kw=600); f.solve()
    weak_viol = f.load_growth_sweep(1.0, 1.5, 0.1, 0.95)["first_violation"]
    assert weak_viol <= base_viol                   # cut-in reduces headroom

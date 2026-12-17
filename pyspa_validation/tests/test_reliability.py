"""Validate radial-feeder reliability indices (SAIFI/SAIDI/CAIDI): a series
component's failure interrupts every customer downstream, and the indices sum
those interruptions. Checks the defining relationships and scaling."""
import os
import importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_rel", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_indices_defining_relationships():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.reliability_indices(lambda_per_km=0.1, repair_hours=3.0)
    assert r["ok"] and r["n_customers"] == 15 and r["saifi"] > 0
    # uniform repair time -> SAIDI = SAIFI * r and CAIDI = r
    assert abs(r["saidi"] - r["saifi"] * 3.0) < 1e-9
    assert abs(r["caidi"] - 3.0) < 1e-6
    # the near-source component interrupts the whole feeder (all customers)
    assert max(row["customers_down"] for row in r["rows"]) == 15


def test_scaling_with_rate_and_repair():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    # isolate line scaling by zeroing transformer failures
    base = f.reliability_indices(lambda_per_km=0.1, repair_hours=3.0, transformer_lambda=0.0)
    dbl_lam = f.reliability_indices(lambda_per_km=0.2, repair_hours=3.0, transformer_lambda=0.0)
    assert abs(dbl_lam["saifi"] - 2 * base["saifi"]) < 1e-6   # λ doubles SAIFI
    dbl_r = f.reliability_indices(lambda_per_km=0.1, repair_hours=6.0, transformer_lambda=0.0)
    assert abs(dbl_r["saidi"] - 2 * base["saidi"]) < 1e-6     # repair doubles SAIDI
    assert abs(dbl_r["saifi"] - base["saifi"]) < 1e-9         # ... SAIFI unchanged


def test_customer_weighting():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r1 = f.reliability_indices()
    # weight one load as 100 customers -> total customers rises
    loads = list(f._loads_per_bus().items())  # noqa (just to confirm helper runs)
    import opendssdirect as dss
    dss.Loads.First(); first = dss.Loads.Name()
    r2 = f.reliability_indices(customers_per_load={first: 100.0})
    assert r2["n_customers"] > r1["n_customers"]


def test_transformer_failures_contribute():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    with_tx = f.reliability_indices(transformer_lambda=0.02)
    no_tx = f.reliability_indices(transformer_lambda=0.0)
    assert with_tx["saifi"] > no_tx["saifi"]   # transformers add interruptions

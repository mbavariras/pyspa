"""Validate load allocation (FR-2.15): distribute a known feeder-head demand
across loads, iterating so the solved head matches the target (head = loads +
losses, so a one-shot split would miss by the losses)."""
import os
import importlib.util
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_alloc", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_allocation_matches_head_within_tolerance():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.allocate_loads(4500.0)
    assert r["ok"] and r["converged"]
    f.solve()
    # the solved feeder head must match the target (not just the connected sum)
    assert abs(f._head_kw() - 4500.0) / 4500.0 < 0.005
    # and the head exceeds the connected load by the network losses
    assert r["total_connected_kw"] < 4500.0


def test_allocation_target_power_factor():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    f.allocate_loads(4000.0, pf=0.95); f.solve()
    # every load should now sit at pf 0.95
    i = dss.Loads.First()
    while i:
        kw, kvar = dss.Loads.kW(), dss.Loads.kvar()
        pf = kw / (kw ** 2 + kvar ** 2) ** 0.5 if kw else 1.0
        assert abs(pf - 0.95) < 1e-3, f"{dss.Loads.Name()} pf {pf:.4f}"
        i = dss.Loads.Next()


def test_allocation_honours_weights():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    loads = list(f._read_loads())
    weights = {n: (2.0 if k == 0 else 1.0) for k, n in enumerate(loads)}
    r = f.allocate_loads(4000.0, weights=weights)
    assert abs(r["per_load_kw"][loads[0]] / r["per_load_kw"][loads[1]] - 2.0) < 1e-6


def test_allocation_revertible_and_validates_input():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    base_head = f._head_kw()
    f.allocate_loads(5000.0); f.solve()
    assert f._head_kw() > base_head + 100
    f.revert(); f.solve()
    assert abs(f._head_kw() - base_head) < 1.0 and f.edits == []
    assert not f.allocate_loads(-1)["ok"]
    assert not f.allocate_loads(4000, weights={n: 0 for n in f._read_loads()})["ok"]

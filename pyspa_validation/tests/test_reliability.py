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


# ---- tie-switch restoration -------------------------------------------------
# Feeder: b0(source)-L1-b1 ; dead-end lateral b1-Llat-b2 ; b1-L2-b3 ;
# normally-open tie b0-b3. A lateral fault strands b2 (no tie reaches it, full
# repair); faults elsewhere are back-fed through the tie at switching time.
_TIE_DSS = """Clear
New Circuit.testtie basekv=11 phases=3 bus1=b0
New Line.L1   bus1=b0 bus2=b1 length=1 units=km r1=0.3 x1=0.3 c1=0
New Line.Llat bus1=b1 bus2=b2 length=1 units=km r1=0.3 x1=0.3 c1=0
New Line.L2   bus1=b1 bus2=b3 length=1 units=km r1=0.3 x1=0.3 c1=0
New Line.Tie  bus1=b0 bus2=b3 length=1 units=km r1=0.3 x1=0.3 c1=0 enabled=no
New Load.ld1 bus1=b1 phases=3 kv=11 kw=100 pf=0.95
New Load.ld2 bus1=b2 phases=3 kv=11 kw=100 pf=0.95
New Load.ld3 bus1=b3 phases=3 kv=11 kw=100 pf=0.95
Set voltagebases=[11]
CalcVoltageBases
"""


def _tie_feeder(tmp_path):
    p = tmp_path / "master.dss"
    p.write_text(_TIE_DSS)
    F = _Feeder(); f = F().load(str(p)); f.solve()
    return f


def test_tie_restoration_matches_hand_computation(tmp_path):
    f = _tie_feeder(tmp_path)
    base = f.reliability_indices(lambda_per_km=0.1, repair_hours=4.0)
    rst = f.reliability_indices(lambda_per_km=0.1, repair_hours=4.0, switching_hours=1.0)
    # the normally-open line is seen as a tie and the three live lines faultable
    assert rst["n_ties"] == 1 and rst["n_components"] == 3
    # interruption frequency is unchanged by restoration
    assert abs(base["saifi"] - 0.16667) < 1e-4
    assert abs(rst["saifi"] - base["saifi"]) < 1e-9
    # restoration shortens outage time: hand-computed SAIDI 0.6667 -> 0.2667
    assert abs(base["saidi"] - 0.66667) < 1e-4
    assert abs(rst["saidi"] - 0.26667) < 1e-4
    assert abs(rst["caidi"] - 1.6) < 1e-3
    assert rst["saidi"] < base["saidi"]


def test_tie_restoration_classifies_customers(tmp_path):
    f = _tie_feeder(tmp_path)
    rst = f.reliability_indices(switching_hours=1.0)
    by = {r["component"].lower(): r for r in rst["rows"]}
    # the dead-end lateral: its one customer cannot be back-fed
    assert by["line.llat"]["customers_restorable"] == 0
    assert by["line.llat"]["customers_sustained"] == 1
    # the far line: its customer is restorable via the tie
    assert by["line.l2"]["customers_restorable"] == 1
    assert by["line.l2"]["customers_sustained"] == 0


def test_no_switching_time_means_no_backfeed(tmp_path):
    f = _tie_feeder(tmp_path)
    # without a switching time, the tie earns no credit (conservative case)
    r = f.reliability_indices(repair_hours=4.0)
    assert r["n_ties"] == 0 and r["switching_hours"] is None
    assert all(row["customers_restorable"] == 0 for row in r["rows"])

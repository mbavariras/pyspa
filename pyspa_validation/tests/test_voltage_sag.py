"""Validate voltage-sag / fault ride-through. For a bolted fault the retained
voltage at each bus is a voltage divider across the network impedance, which is
hand-computable; a dead-end lateral retains its tap-point voltage; buses closer
to the fault sag deeper. The area of vulnerability is the set of fault locations
that drag a monitored bus below threshold."""
import os
import importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)

# src -(Zs)- [src] -L1- a -L2- b ; lateral a -Llat- c.  Zs=Z1=Z2=0.5+j1 .. 1+j2
_FEEDER = """Clear
New Circuit.sag basekv=11 phases=3 bus1=src r1=0.5 x1=1.0 r0=0.5 x0=1.0
New Line.L1 bus1=src bus2=a phases=3 r1=1.0 x1=2.0 r0=1.0 x0=2.0 c1=0 c0=0 length=1 units=km
New Line.L2 bus1=a bus2=b phases=3 r1=1.0 x1=2.0 r0=1.0 x0=2.0 c1=0 c0=0 length=1 units=km
New Line.Llat bus1=a bus2=c phases=3 r1=0.5 x1=1.0 c1=0 c0=0 length=1 units=km
New Load.ld bus1=b phases=3 kv=11 kw=50 pf=0.95
Set voltagebases=[11]
CalcVoltageBases
"""


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_sag", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def _feeder(tmp_path):
    p = tmp_path / "sag.dss"; p.write_text(_FEEDER)
    f = _Feeder()().load(str(p)); f.solve()
    return f


def test_retained_matches_voltage_divider(tmp_path):
    f = _feeder(tmp_path)
    ret = {x["bus"]: x["retained"] for x in f.voltage_sag("b")["rows"]}
    # V_a = |Z2/(Zs+Z1+Z2)| = |(1+2j)/(2.5+5j)| = 0.4 ; V_src = |(Z1+Z2)/(Zs+Z1+Z2)| = 0.8
    assert abs(ret["a"] - 0.4) < 1e-3
    assert abs(ret["src"] - 0.8) < 1e-3
    assert ret["b"] < 1e-3                      # bolted fault bus ~ 0


def test_lateral_retains_tap_voltage(tmp_path):
    f = _feeder(tmp_path)
    ret = {x["bus"]: x["retained"] for x in f.voltage_sag("b")["rows"]}
    # c hangs off a with no through-current, so it holds a's voltage
    assert abs(ret["c"] - ret["a"]) < 1e-6


def test_closer_bus_sags_deeper(tmp_path):
    f = _feeder(tmp_path)
    ret = {x["bus"]: x["retained"] for x in f.voltage_sag("b")["rows"]}
    # a (one line from the fault) sags below src (two lines + source away)
    assert ret["a"] < ret["src"]


def test_area_of_vulnerability(tmp_path):
    f = _feeder(tmp_path)
    av = f.sag_area_of_vulnerability("a", threshold=0.9)
    at = {r["fault_bus"]: r["retained_at_monitor"] for r in av["rows"]}
    # fault on the lateral at c: V_a = |Zlat/(Zs+Z1+Zlat)| = |(0.5+1j)/(2+4j)| = 0.25
    assert abs(at["c"] - 0.25) < 1e-3
    assert abs(at["b"] - 0.4) < 1e-3
    assert av["n_vulnerable"] == av["n_fault_locations"]    # small feeder: all vulnerable
    assert av["vulnerable_fraction"] == 1.0


def test_ieee13_sane_and_restores():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.voltage_sag("675")
    assert r["ok"]
    ret = {x["bus"]: x["retained"] for x in r["rows"]}
    assert ret["675"] < 0.05                     # fault bus collapses
    assert ret["650"] > 0.9                       # bus at the source barely moves
    # all retained voltages are physical; the upper end is the regulator's set boost
    assert all(0.0 <= x["retained"] <= 1.10 for x in r["rows"])
    assert min(x["retained"] for x in r["rows"]) == ret["675"]   # fault bus is deepest
    assert f.converged                            # feeder restored & re-solved


def test_slg_runs(tmp_path):
    f = _feeder(tmp_path)
    r = f.voltage_sag("b", phases=1)
    assert r["ok"] and 0.0 <= r["min_retained"] <= 1.05

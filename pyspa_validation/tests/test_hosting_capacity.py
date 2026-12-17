"""Validate DER hosting-capacity analysis: sweep PV at a bus and find the level at
which a limit binds. On a clean radial feeder the overvoltage capacity is
deterministic; on IEEE-13 the honest result (regulator holds voltage, default
ratings already overloaded) must not produce a spurious limit."""
import os
import importlib.util
import tempfile
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_hc", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


# a clean radial feeder with real ratings and no regulator: overvoltage-limited
_RADIAL = """Clear
New Circuit.hc bus1=src basekv=11 pu=1.0 phases=3 mvasc3=500 mvasc1=350 x1r1=4 x0r0=3
New Line.l1 bus1=src.1.2.3 bus2=mid.1.2.3 phases=3 r1=0.3 x1=0.35 r0=0.5 x0=0.5 length=5 units=km normamps=600
New Line.l2 bus1=mid.1.2.3 bus2=end.1.2.3 phases=3 r1=0.3 x1=0.35 r0=0.5 x0=0.5 length=5 units=km normamps=600
New Load.ld bus1=end.1.2.3 phases=3 conn=wye kv=11 kw=500 kvar=150 model=1
Set voltagebases=[11]
CalcVoltageBases
"""


def _radial_feeder():
    d = tempfile.mkdtemp(); p = os.path.join(d, "radial.dss")
    open(p, "w").write(_RADIAL)
    return _Feeder()().load(p)


def test_overvoltage_hosting_capacity_is_found_and_monotonic():
    f = _radial_feeder(); f.solve()
    r = f.hosting_capacity("end", vmax_limit=1.05, max_kw=4000, step_kw=100)
    assert r["ok"] and r["binding"] == "overvoltage"
    assert 1000 < r["capacity_kw"] < 4000
    # Vmax rises monotonically with PV until the regulator-free feeder binds
    vmaxes = [row["vmax"] for row in r["rows"]]
    assert vmaxes[-1] > vmaxes[0]
    # at the reported capacity, Vmax is at/above the limit
    atcap = [row for row in r["rows"] if abs(row["kw"] - r["capacity_kw"]) < 1e-6][0]
    assert atcap["vmax"] >= 1.05 - 1e-6


def test_reverse_flow_threshold_reported():
    f = _radial_feeder(); f.solve()
    r = f.hosting_capacity("end", vmax_limit=1.05, max_kw=4000, step_kw=100)
    # load is 500 kW; PV exceeding that exports -> reverse flow near 500-700 kW
    assert r["reverse_flow_kw"] is not None and 400 < r["reverse_flow_kw"] < 900


def test_ieee13_no_spurious_thermal_limit_and_restores():
    """IEEE-13's default 400 A ratings are already > 100 % at base, so thermal must
    NOT bind at 0 kW; and the sweep must restore the base case."""
    F = _Feeder(); f = F().load(MASTER); f.solve()
    base_head = f._head_kw()
    r = f.hosting_capacity("675", vmax_limit=1.06, max_kw=6000, step_kw=500)
    assert r["ok"]
    assert not r["thermal_meaningful"]          # base already overloaded
    assert r["thermal_kw"] is None              # so no spurious thermal limit
    f.solve()
    assert abs(f._head_kw() - base_head) < 1.0  # base restored


def test_bad_bus_rejected():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    assert not f.hosting_capacity("NOBUS")["ok"]

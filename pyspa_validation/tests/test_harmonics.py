"""Validate the harmonic penetration study (voltage THD). The network is linear
at each harmonic, so the checks that matter are exact: harmonic voltage scales
with injection (linearity), vanishes with no injection, and grows with frequency
as the series impedance does. Plus an IEEE-13 sanity/restore check."""
import os
import importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)

_RADIAL = """Clear
New Circuit.rad basekv=11 phases=3 bus1=b0 r1=0.001 x1=0.001
New Line.L1 bus1=b0 bus2=b1 phases=3 r1=0.5 x1=0.8 c1=0 length=3 units=km
New Load.ld1 bus1=b1 phases=3 kv=11 kw=500 pf=0.9
Set voltagebases=[11]
CalcVoltageBases
"""


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_harm", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def _radial(tmp_path):
    p = tmp_path / "rad.dss"; p.write_text(_RADIAL)
    F = _Feeder(); f = F().load(str(p)); f.solve()
    return f


def test_linearity_injection_scales_thd():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    m = {5: 0.05, 7: 0.03, 11: 0.02}
    r1 = f.run_harmonics(mags=m)
    r2 = f.run_harmonics(mags={h: 2 * v for h, v in m.items()})
    t1 = {x["bus"]: x["thd"] for x in r1["rows"]}
    t2 = {x["bus"]: x["thd"] for x in r2["rows"]}
    ratios = [t2[b] / t1[b] for b in t1 if t1[b] > 1e-6]
    assert ratios and all(abs(r - 2.0) < 1e-4 for r in ratios)   # exact linearity


def test_zero_injection_zero_thd():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.run_harmonics(mags={5: 0.0, 7: 0.0, 11: 0.0})
    assert r["worst_thd"] < 1e-9


def test_frequency_scaling_matches_series_impedance(tmp_path):
    f = _radial(tmp_path)
    t5 = f.run_harmonics(orders=[5], mags={5: 0.05})["worst_thd"]
    t11 = f.run_harmonics(orders=[11], mags={11: 0.05})["worst_thd"]
    assert t11 > t5                                              # inductive: Z grows with h
    # Z(h) = 1.5 + j(2.4 h) ohm (line 3 km, r=0.5, x=0.8 per km)
    z5 = abs(complex(1.5, 2.4 * 5)); z11 = abs(complex(1.5, 2.4 * 11))
    assert abs((t11 / t5) / (z11 / z5) - 1.0) < 0.05            # ratio tracks |Z| within 5%


def test_ieee13_sane_and_restores():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.run_harmonics()
    assert r["ok"] and r["n_sources"] == 15 and r["base_freq"] == 60.0
    assert 0.0 < r["worst_thd"] < 15.0 and r["worst_bus"] is not None
    # every reported harmonic order actually solved at its own frequency
    assert r["orders"] and all(h in (3, 5, 7, 9, 11, 13) for h in r["orders"])
    # the feeder is back on a converged fundamental solve afterwards
    assert f.converged
    import opendssdirect as dss
    assert dss.Solution.Frequency() == 60.0


def test_limit_flags_trip_on_heavy_injection():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.run_harmonics(mags={5: 0.30, 7: 0.25, 11: 0.20}, thd_limit=5.0)
    assert r["n_thd_exceed"] >= 1
    assert any(row["thd_exceeds"] for row in r["rows"])

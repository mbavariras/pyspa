"""Validate the what-if proposal mechanics the GUI exposes: cut-in line splitting
(the tricky one), proposed lines/loads, and composition. Uses the app's model."""
import os, importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = os.path.join(tol.FEEDERS_DIR, "13Bus", "IEEE13Nodeckt.dss")


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel2", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_cutin_degenerate_reproduces_original():
    """A cut-in whose segment lengths sum to the original (on-route) must
    reproduce the original power flow — validates the line-split mechanics."""
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    before = f.bus_voltages_pu()
    # line 650632 is 2000 ft; split 800 + 1200 = 2000, no tap load
    ok, _ = f.cut_in("650632", "xdeg", (150, 275), len_a=800, len_b=1200)
    assert ok
    f.solve()
    after = f.bus_voltages_pu()
    worst = max(abs(after[b][p] - before[b][p])
                for b in ["632", "671", "675", "680", "634"] for p in (1, 2, 3))
    assert worst < 1e-3, f"degenerate cut-in changed downstream by {worst:.2e} pu"


def test_cutin_longer_route_drops_downstream():
    """A longer routed cut-in (more impedance) must drop downstream voltage."""
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    v0 = f.bus_voltages_pu()["632"][1]
    f.cut_in("650632", "xlong", (150, 275), len_a=1200, len_b=1400)  # 2600 > 2000
    f.solve()
    v1 = f.bus_voltages_pu()["632"][1]
    assert v1 < v0 - 1e-4, f"longer route should drop 632 voltage: {v0:.5f}->{v1:.5f}"


def test_proposed_load_and_line_and_composition():
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    base = f.summary()["losses_kw"]
    ok, _ = f.add_line("675", "nb", length=500, units=5,
                       template_line="650632", to_xy=(100, 450))
    assert ok
    ok, _ = f.add_load("nb", kw=400); assert ok
    f.solve()
    assert "nb" in f.bus_voltages_pu()               # new bus energised
    assert f.summary()["losses_kw"] > base           # extra load -> more losses
    n_edits = len(f.edits)
    f.revert(); f.solve()
    assert abs(f.summary()["losses_kw"] - base) < 0.1 and f.edits == []


def test_bad_proposals_rejected():
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    assert not f.add_load("NOBUS", kw=100)[0]
    assert not f.cut_in("NOLINE", "x", (0, 0), 100, 100)[0]
    assert f.edits == []

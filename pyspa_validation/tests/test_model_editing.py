"""Validate the model-editing core the GUI exposes: edits change the solution,
bad edits are rejected, and revert restores the baseline exactly."""
import os
import importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = os.path.join(tol.FEEDERS_DIR, "13Bus", "IEEE13Nodeckt.dss")


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_edit_changes_solution_and_revert_restores():
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    base = f.summary()["losses_kw"]
    ok, _ = f.edit("Load.671 kW=2000"); assert ok
    f.solve()
    assert f.summary()["losses_kw"] > base + 20     # more load -> more losses
    assert f.edits == ["Edit Load.671 kW=2000"]
    f.revert(); f.solve()
    assert abs(f.summary()["losses_kw"] - base) < 0.1
    assert f.edits == []


def test_bad_edits_rejected():
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    for bad in ["Load.NONEXISTENT kW=100", "garbage", "Widget.foo x=1"]:
        ok, msg = f.edit(bad)
        assert not ok, f"should reject {bad!r}"
    assert f.edits == []                             # nothing recorded


def test_disable_line_islands_downstream():
    F = _Feeder()
    f = F().load(MASTER); f.solve()
    ok, _ = f.edit("Line.671692 enabled=no"); assert ok    # 675 fed via 692
    f.solve()
    v = f.bus_voltages_pu().get("675", {})
    assert all(x < 0.1 for x in v.values()), f"675 should be islanded, got {v}"

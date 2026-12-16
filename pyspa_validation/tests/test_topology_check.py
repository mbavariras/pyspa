"""Validate topology-issue detection (FR-1.5): healthy IEEE feeders report clean,
and genuine defects (disconnected buses, switch-islanding) are caught and
correctly distinguished from one another."""
import os
import importlib.util
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_topo", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_healthy_feeders_are_clean():
    """Every bundled IEEE feeder must be fully connected with no duplicate IDs —
    a diagnostic that flags healthy feeders is worse than none."""
    F = _Feeder()
    for fid, master in tol.discover_feeders():
        f = F().load(master); f.solve()
        t = f.topology_check()
        assert t["disconnected_buses"] == [], f"{fid}: {t['disconnected_buses']}"
        assert t["duplicate_element_names"] == {}, f"{fid}: dup names"
        assert t["clean"], f"{fid}: expected clean, got {t}"
        assert t["switch_islanded_buses"] == []        # nothing open in base state


def test_disconnected_bus_detected():
    """A line between two brand-new buses, wired to nothing on the feeder, must be
    reported as disconnected (never reachable, even all-enabled)."""
    F = _Feeder()
    f = F().load(next(m for fid, m in tol.discover_feeders() if "13" in fid))
    f.solve()
    dss.Text.Command("New Line.orphan bus1=ghost1 bus2=ghost2 phases=3 "
                     "r1=0.1 x1=0.1 length=1")
    dss.Text.Command("CalcVoltageBases")
    t = f.topology_check()
    assert "ghost1" in t["disconnected_buses"] and "ghost2" in t["disconnected_buses"]
    assert not t["clean"]


def test_open_switch_is_islanding_not_disconnection():
    """Disabling a line must island its downstream as *switch-islanded*
    (operational), NOT as *disconnected* (a model defect) — the two diagnoses
    must not be confused."""
    F = _Feeder()
    f = F().load(next(m for fid, m in tol.discover_feeders() if "13" in fid))
    f.solve()
    f.edit("Line.671692 enabled=no"); f.solve()
    t = f.topology_check()
    assert "675" in t["switch_islanded_buses"], t["switch_islanded_buses"]
    assert "692" in t["switch_islanded_buses"], t["switch_islanded_buses"]
    assert t["disconnected_buses"] == [], f"should not be disconnected: {t['disconnected_buses']}"

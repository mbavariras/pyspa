"""Validate arc-flash incident energy (IEEE 1584-2002). The equation chain is
explicit, so the reference case is hand-computed to tight tolerance; the arc-flash
boundary is checked for self-consistency (energy there equals the 5 J/cm^2
threshold), and the physical trends (time, distance, arcing-current cap) are
confirmed. Bolted fault current comes from the validated IEC 60909 engine."""
import os
import math
import importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)


def _mod(name, rel):
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", rel)
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location(name, fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _Feeder():
    return _mod("appmodel_arc", "model.py").Feeder


def test_matches_hand_computation():
    F = _Feeder()
    # 11 kV switchgear, 10 kA bolted, box, grounded, 0.2 s
    r = F.arc_flash(bolted_ka=10.0, voltage_kv=11.0, clearing_s=0.2,
                    equipment="mv_switchgear")
    assert r["ok"]
    assert abs(r["arcing_ka"] - 9.706) < 1e-3      # lg Ia = 0.00402 + 0.983 lg Ibf
    assert abs(r["incident_cal"] - 2.502) < 1e-3
    assert abs(r["incident_j"] - 4.184 * r["incident_cal"]) < 1e-9
    assert abs(r["arc_flash_boundary_mm"] - 1944.5) < 0.5
    assert r["ppe_category"] == "CAT 1"             # 2.5 cal/cm^2 -> category 1


def test_boundary_is_self_consistent():
    F = _Feeder()
    r = F.arc_flash(10.0, 11.0, clearing_s=0.2, equipment="mv_switchgear")
    # the incident energy evaluated AT the boundary distance must equal 5 J/cm^2
    at_b = F.arc_flash(10.0, 11.0, clearing_s=0.2, equipment="mv_switchgear",
                       working_dist_mm=r["arc_flash_boundary_mm"])
    assert abs(at_b["incident_j"] - 5.0) < 1e-3


def test_energy_scales_with_time():
    F = _Feeder()
    a = F.arc_flash(10.0, 11.0, clearing_s=0.2)
    b = F.arc_flash(10.0, 11.0, clearing_s=0.4)
    assert abs(b["incident_cal"] - 2 * a["incident_cal"]) < 1e-9     # E proportional to t


def test_energy_falls_with_distance():
    F = _Feeder()
    near = F.arc_flash(10.0, 11.0, clearing_s=0.2, working_dist_mm=600)
    far = F.arc_flash(10.0, 11.0, clearing_s=0.2, working_dist_mm=1200)
    assert near["incident_cal"] > far["incident_cal"]


def test_arcing_current_capped_and_reduced():
    F = _Feeder()
    r = F.arc_flash(10.0, 11.0, clearing_s=0.2)
    assert r["arcing_ka"] <= 10.0                   # never exceeds the bolted current
    assert 0.9 < r["arcing_ka"] / 10.0 < 1.0        # MV: Ia a little below Ibf


def test_device_timed_arcing_rewards_faster_clearing():
    F = _Feeder()
    slow = F.arc_flash(10.0, 11.0, device={"curve": "IEC-VI", "pickup": 400, "tds": 0.40})
    fast = F.arc_flash(10.0, 11.0, device={"curve": "IEC-VI", "pickup": 400, "tds": 0.10})
    assert slow["ok"] and fast["ok"]
    assert fast["clearing_s"] < slow["clearing_s"]
    assert fast["incident_cal"] < slow["incident_cal"]   # faster clearing -> less energy


def test_lv_branch_runs():
    F = _Feeder()
    # 400 V panel, 20 kA, box, grounded -> uses the <1 kV arcing equation
    r = F.arc_flash(20.0, 0.4, clearing_s=0.1, equipment="lv_panel")
    assert r["ok"] and r["arcing_ka"] < 20.0 and r["incident_cal"] > 0


def test_integration_with_fault_engine():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    faults = _mod("appfaults_arc", "faults.py")
    fr = faults.fault_study("675", master_path=f.path, edits=f.edits)
    f._restore_base()
    assert fr["ok"]
    r = f.arc_flash(bolted_ka=fr["i3ph_ka"], voltage_kv=4.16, clearing_s=0.3,
                    equipment="mv_switchgear")
    assert r["ok"] and r["incident_cal"] > 0 and r["arc_flash_boundary_mm"] > 0

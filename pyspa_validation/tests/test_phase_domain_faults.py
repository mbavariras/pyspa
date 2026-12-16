"""Validate the phase-domain fault calculator (LL/DLG/SLG, incl. laterals) that
the GUI exposes, against OpenDSS's own explicit faults."""
import os, sys
import opendssdirect as dss
from pyspa_val import tolerances as tol
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

MASTER = os.path.join(tol.FEEDERS_DIR, "13Bus", "IEEE13Nodeckt.dss")


def _pd(bus):
    # import the app's fault module by path (it lives in the pyspa app package)
    import importlib.util
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "faults.py")
    if not os.path.exists(fp):
        import pytest; pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appfaults", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return {r["type"]: r["ka"] for r in m.phase_domain_faults(MASTER, bus)}


def _explicit(bus, nph, b1, b2):
    dss.Text.Command("Clear"); dss.Text.Command(f'Redirect "{MASTER}"')
    i = dss.Loads.First()
    while i:
        dss.Text.Command(f"Load.{dss.Loads.Name()}.enabled=no"); i = dss.Loads.Next()
    i = dss.Capacitors.First()
    while i:
        dss.Text.Command(f"Capacitor.{dss.Capacitors.Name()}.enabled=no"); i = dss.Capacitors.Next()
    dss.Text.Command(f"New Fault.x phases={nph} bus1={bus}.{b1} bus2={bus}.{b2} r=0.0001")
    dss.Text.Command("Set mode=snap"); dss.Solution.Solve()
    dss.Circuit.SetActiveElement("Fault.x")
    c = dss.CktElement.CurrentsMagAng()
    return max(c[0:2 * nph:2]) / 1000.0


def test_phase_domain_matches_opendss_explicit():
    got = _pd("671")
    for label, nph, b1, b2 in [("3-phase", 3, "1.2.3", "0.0.0"),
                                ("LL-bc", 1, "2", "3"),
                                ("DLG-bc", 2, "2.3", "0.0"),
                                ("SLG-a", 1, "1", "0")]:
        ref = _explicit("671", nph, b1, b2)
        assert abs(got[label] - ref) / ref < 0.01, f"{label}: {got[label]} vs {ref}"


def test_single_phase_lateral_only_slg():
    got = _pd("611")          # phase C only
    assert set(got) == {"SLG-c"}, f"lateral 611 should offer only SLG-c, got {set(got)}"


def test_two_phase_bus_fault_set():
    got = _pd("645")          # phases B,C
    assert set(got) == {"SLG-b", "SLG-c", "LL-bc", "DLG-bc"}, set(got)

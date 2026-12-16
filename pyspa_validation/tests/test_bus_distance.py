"""Validate bus-distance tracing used for the voltage profile: matches OpenDSS's
EnergyMeter where line units are explicit, and is complete/source-anchored."""
import os, importlib.util
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_dist", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_distances_complete_and_source_anchored():
    F = _Feeder()
    for fid, master in tol.discover_feeders():
        f = F().load(master); f.solve()
        d = f.bus_distances()
        assert min(d.values()) == 0.0, f"{fid}: no source at distance 0"
        assert all(v >= 0 for v in d.values())
        assert len(d) >= len(f.buses()) - 1, f"{fid}: buses unreached"


def test_distance_matches_energymeter_when_units_explicit():
    """IEEE-13 (ft) and IEEE-34 (kFt) have explicit units; the trace must match
    OpenDSS's own EnergyMeter distance."""
    F = _Feeder()
    heads = {"13Bus": "Line.650632", "34Bus": "Line.l1"}
    for fid, master in tol.discover_feeders():
        if fid not in heads:
            continue
        f = F().load(master); f.solve()
        trace = f.bus_distances()
        dss.Text.Command(f"New EnergyMeter.mtr element={heads[fid]} terminal=1")
        dss.Text.Command("Solve")
        worst = 0.0
        for b in dss.Circuit.AllBusNames():
            dss.Circuit.SetActiveBus(b)
            md = dss.Bus.Distance()
            if md > 0 and b.lower() in trace:
                worst = max(worst, abs(trace[b.lower()] - md) / md)
        assert worst < 0.02, f"{fid}: trace vs meter worst rel err {worst:.3f}"

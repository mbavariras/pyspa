"""Validate %VUF (IEC negative-sequence unbalance) the tool reports, against an
independent symmetrical-component computation from the complex phase voltages."""
import os, cmath, math, importlib.util
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol

A = cmath.exp(2j * math.pi / 3)


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_vuf", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def _manual_vuf():
    """{bus: %VUF} from complex phase voltages via symmetrical components."""
    out = {}
    for bus in dss.Circuit.AllBusNames():
        dss.Circuit.SetActiveBus(bus)
        nodes = list(dss.Bus.Nodes()); V = dss.Bus.Voltages()
        ph = {nodes[k]: complex(V[2 * k], V[2 * k + 1])
              for k in range(len(nodes)) if nodes[k] in (1, 2, 3)}
        if {1, 2, 3} <= set(ph):
            v1 = (ph[1] + A * ph[2] + A * A * ph[3]) / 3
            v2 = (ph[1] + A * A * ph[2] + A * ph[3]) / 3
            if abs(v1) > 0:
                out[bus.lower()] = abs(v2) / abs(v1) * 100.0
    return out


def test_vuf_matches_symmetrical_components():
    F = _Feeder()
    for fid, master in tol.discover_feeders():
        f = F().load(master); assert f.solve()
        reported = f.voltage_unbalance()
        manual = _manual_vuf()
        assert set(reported) == set(manual), f"{fid}: 3-phase bus set mismatch"
        worst = max(abs(reported[b] - manual[b]) for b in manual)
        assert worst < 1e-6, f"{fid}: worst VUF error {worst:.2e}% exceeds 1e-6"


def test_vuf_only_three_phase_buses():
    F = _Feeder()
    f = F().load(next(m for fid, m in tol.discover_feeders() if "13" in fid))
    f.solve()
    vuf = f.voltage_unbalance()
    # 611 (phase C only) and 645/646 (two-phase) are not 3-phase -> no VUF
    for lateral in ("611", "645", "646", "652"):
        assert lateral not in vuf, f"{lateral} should have no VUF"

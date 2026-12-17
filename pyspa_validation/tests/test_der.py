"""Validate DER/PV import (rooftop solar what-if): local voltage rise, head demand
reduction, reverse power flow at high penetration, inverter PF effect, and an
exact match to a hand-written OpenDSS PVSystem."""
import os
import importlib.util
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_der", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def _v675():
    return min(v for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu())
               if n.split(".")[0].lower() == "675")


def test_der_raises_voltage_and_cuts_head():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    v0 = _v675(); head0 = f._head_kw()
    ok, _ = f.add_der("675", 1000.0, pf=1.0); assert ok
    f.solve()
    assert _v675() > v0 + 0.005, "PV should raise local voltage"
    assert f._head_kw() < head0 - 500, "PV should cut head demand"


def test_high_penetration_reverses_flow():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    f.add_der("675", 5000.0); f.solve()
    assert f._head_kw() < 0, "high PV penetration should export (negative head)"


def test_absorbing_pf_mitigates_rise():
    F = _Feeder()
    f1 = F().load(MASTER); f1.solve(); f1.add_der("675", 1000.0, pf=1.0); f1.solve()
    v_unity = _v675()
    f2 = F().load(MASTER); f2.solve(); f2.add_der("675", 1000.0, pf=-0.95); f2.solve()
    v_absorb = _v675()
    assert v_absorb < v_unity, "absorbing vars (pf<0) should mitigate the rise"


def test_der_matches_handwritten_and_reverts():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    ok, nm = f.add_der("675", 1000.0, pf=1.0); f.solve()
    imp = f.bus_voltages_pu()
    dss.Text.Command("Clear"); dss.Text.Command(f'Redirect "{MASTER}"')
    dss.Text.Command("Set ControlMode=Static")
    dss.Text.Command(f"New PVSystem.{nm} bus1=675 phases=3 kv=4.1600 kVA=1100.0000 "
                     "Pmpp=1000 irradiance=1 pf=1.0 %cutin=0 %cutout=0 vminpu=0.8 vmaxpu=1.2")
    dss.Text.Command("CalcVoltageBases"); dss.Solution.Solve()
    ref = {}
    for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
        b, ph = n.split("."); ref.setdefault(b.lower(), {})[int(ph)] = v
    worst = max(abs(imp[b][p] - ref[b][p]) for b in ref for p in ref[b] if b in imp)
    assert worst < 1e-6, f"DER != hand-written PVSystem: {worst:.2e}"

    base_head = F().load(MASTER).solve() or dss.Circuit.TotalPower()
    f.revert(); f.solve()
    assert f.edits == []
    assert not f.add_der("675", -5)[0] and not f.add_der("NOBUS", 100)[0]

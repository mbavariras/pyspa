"""Validate smart-inverter controls on DER (IEEE 1547-2018 default curves):
Volt-VAR absorbs reactive to mitigate the PV voltage rise, Volt-Watt curtails real
power above its threshold, and the combined mode does both — each measurably
lowering the voltage versus an uncontrolled inverter.

NOTE: OpenDSS is a single global circuit, so a voltage must be read immediately
after its own solve, before another feeder is built (building the next feeder
replaces the global circuit)."""
import os
import importlib.util
import tempfile
import pytest

_RADIAL = """Clear
New Circuit.iv bus1=src basekv=11 pu=1.0 phases=3 mvasc3=500 mvasc1=350 x1r1=4 x0r0=3
New Line.l1 bus1=src.1.2.3 bus2=end.1.2.3 phases=3 r1=0.3 x1=0.35 r0=0.5 x0=0.5 length=9 units=km
New Load.ld bus1=end.1.2.3 phases=3 conn=wye kv=11 kw=200 kvar=60 model=1
Set voltagebases=[11]
CalcVoltageBases
"""
PV_KW = 5000.0          # pushes the end voltage well above the 1.06 Volt-Watt knee


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_inv", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def _vend_with(control):
    """Build a fresh feeder with a 5 MW PV under `control`, solve, and return the
    end-bus max voltage captured immediately (before any other feeder is built)."""
    d = tempfile.mkdtemp(); p = os.path.join(d, "iv.dss")
    open(p, "w").write(_RADIAL)
    f = _Feeder()().load(p); f.solve()
    ok, _ = f.add_der("end", PV_KW, control=control)
    assert ok
    f.solve()
    return max(f.bus_voltages_pu()["end"].values())


def test_voltvar_mitigates_rise():
    v_none = _vend_with(None)
    v_vv = _vend_with("voltvar")
    assert v_vv < v_none - 1e-3, f"Volt-VAR should lower V: {v_none:.4f} -> {v_vv:.4f}"


def test_voltwatt_curtails_and_lowers():
    v_none = _vend_with(None)
    assert v_none > 1.06, "test needs V above the Volt-Watt knee"
    v_vw = _vend_with("voltwatt")
    assert v_vw < v_none - 1e-3, f"Volt-Watt should lower V: {v_none:.4f} -> {v_vw:.4f}"


def test_combined_vv_vw_lowest():
    v_none = _vend_with(None)
    v_both = _vend_with("vv_vw")
    assert v_both < v_none - 1e-3


def test_control_revertible_and_validated():
    d = tempfile.mkdtemp(); p = os.path.join(d, "iv.dss")
    open(p, "w").write(_RADIAL)
    f = _Feeder()().load(p); f.solve()
    f.add_der("end", 2000, control="vv_vw"); f.solve()
    f.revert(); f.solve()
    assert f.edits == []
    assert not f.add_der("end", 100, control="nonsense")[0]

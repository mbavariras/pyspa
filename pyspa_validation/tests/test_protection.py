"""Validate overcurrent protection coordination. The curve math (IEC 60255 /
IEEE C37.112) is explicit and hand-checkable; the coordination logic checks that
series devices keep the coordination time interval so the nearest device clears
first. Fault currents come from the validated IEC 60909 engine."""
import os
import math
import importlib.util
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)

# main b0-b1-b2 with a lateral b1-b3; a fault at b2 is fed through b0 and b1 only
_FEEDER = """Clear
New Circuit.prot basekv=11 phases=3 bus1=b0 r1=0.001 x1=0.001
New Line.L1   bus1=b0 bus2=b1 phases=3 r1=0.3 x1=0.5 c1=0 length=1 units=km
New Line.L2   bus1=b1 bus2=b2 phases=3 r1=0.3 x1=0.5 c1=0 length=1 units=km
New Line.Llat bus1=b1 bus2=b3 phases=3 r1=0.3 x1=0.5 c1=0 length=1 units=km
New Load.ld bus1=b2 phases=3 kv=11 kw=200 pf=0.95
Set voltagebases=[11]
CalcVoltageBases
"""


def _mod(name, rel):
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", rel)
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location(name, fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _Feeder():
    return _mod("appmodel_prot", "model.py").Feeder


def _feeder(tmp_path):
    p = tmp_path / "prot.dss"; p.write_text(_FEEDER)
    f = _Feeder()().load(str(p)); f.solve()
    return f


def test_curve_math_matches_standard():
    F = _Feeder()
    # IEC-SI: t = TDS * 0.14 / (M^0.02 - 1), M=5, TDS=0.5
    t = F.relay_operating_time("IEC-SI", 500, 100, 0.5)
    assert abs(t - 0.5 * 0.14 / (5 ** 0.02 - 1)) < 1e-9
    # IEEE-VI: t = TDS * (19.61/(M^2-1) + 0.491), M=4, TDS=1
    t2 = F.relay_operating_time("IEEE-VI", 400, 100, 1.0)
    assert abs(t2 - (19.61 / (16 - 1) + 0.491)) < 1e-9
    # TDS is a linear multiplier
    assert abs(F.relay_operating_time("IEC-VI", 1000, 100, 1.0)
               - 2 * F.relay_operating_time("IEC-VI", 1000, 100, 0.5)) < 1e-9
    # higher current trips faster (inverse)
    assert (F.relay_operating_time("IEC-VI", 2000, 100, 1.0)
            < F.relay_operating_time("IEC-VI", 1000, 100, 1.0))
    # at/below pickup the device never operates
    assert math.isinf(F.relay_operating_time("IEC-SI", 100, 100, 0.5))
    # definite time is a fixed delay above pickup
    assert F.relay_operating_time("DT", 500, 100, 0.3) == 0.3


def test_coordinated_pair(tmp_path):
    f = _feeder(tmp_path)
    devs = [
        {"name": "relay", "bus": "b0", "curve": "IEC-VI", "pickup": 600, "tds": 0.40},
        {"name": "recloser", "bus": "b1", "curve": "IEC-VI", "pickup": 300, "tds": 0.10},
    ]
    r = f.protection_coordination(devs, fault_current_a=3000, fault_bus="b2", cti=0.30)
    assert r["ok"] and r["n_devices"] == 2
    # hand values: recloser M=10 -> 0.15 s ; relay M=5 -> 1.35 s
    times = {d["name"]: d["time"] for d in r["devices"]}
    assert abs(times["recloser"] - 0.15) < 1e-9 and abs(times["relay"] - 1.35) < 1e-9
    assert r["primary"] == "recloser"                 # nearest device clears first
    assert r["n_miscoordinated"] == 0
    assert abs(r["pairs"][0]["margin"] - 1.20) < 1e-9


def test_miscoordination_flagged(tmp_path):
    f = _feeder(tmp_path)
    devs = [  # upstream relay made too fast -> it beats the recloser
        {"name": "relay", "bus": "b0", "curve": "IEC-VI", "pickup": 600, "tds": 0.01},
        {"name": "recloser", "bus": "b1", "curve": "IEC-VI", "pickup": 300, "tds": 0.10},
    ]
    r = f.protection_coordination(devs, fault_current_a=3000, fault_bus="b2")
    assert r["n_miscoordinated"] == 1
    assert r["miscoordinations"][0]["upstream"] == "relay"


def test_off_path_device_excluded(tmp_path):
    f = _feeder(tmp_path)
    devs = [
        {"name": "relay", "bus": "b0", "curve": "IEC-VI", "pickup": 600, "tds": 0.40},
        {"name": "lateral", "bus": "b3", "curve": "IEC-VI", "pickup": 300, "tds": 0.10},
    ]
    r = f.protection_coordination(devs, fault_current_a=3000, fault_bus="b2")
    # b3 is on a lateral, not between the source and the fault at b2
    assert r["n_devices"] == 1 and r["devices"][0]["name"] == "relay"


def test_underrated_duty_flagged(tmp_path):
    f = _feeder(tmp_path)
    devs = [{"name": "relay", "bus": "b0", "curve": "IEC-VI", "pickup": 600,
             "tds": 0.40, "interrupting_ka": 1.0}]
    r = f.protection_coordination(devs, fault_current_a=5000, fault_bus="b2")
    assert r["underrated_devices"] == ["relay"]        # 5 kA > 1 kA rating


def test_integration_with_fault_engine():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    faults = _mod("appfaults_prot", "faults.py")
    fr = faults.fault_study("675", master_path=f.path, edits=f.edits)
    f._restore_base()
    assert fr["ok"]
    If = fr["i3ph_ka"] * 1000.0
    devs = [
        {"name": "sub", "bus": "650", "curve": "IEC-VI", "pickup": 400, "tds": 0.40},
        {"name": "rec", "bus": "671", "curve": "IEC-VI", "pickup": 200, "tds": 0.10},
    ]
    r = f.protection_coordination(devs, fault_current_a=If, fault_bus="675", cti=0.30)
    # both devices lie on the source->675 path and see the same fault current
    assert r["n_devices"] == 2 and r["primary"] == "rec"
    assert f.converged                                 # feeder restored

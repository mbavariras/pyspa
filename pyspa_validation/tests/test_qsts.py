"""Validate the daily QSTS time-series: the peak-load step matches a snapshot at
that load multiplier, head energy integrates consistently, PV follows its
irradiance shape over the day, and the base case is restored afterwards."""
import os
import importlib.util
import tempfile
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol

MASTER = next(m for fid, m in tol.discover_feeders() if "13" in fid)


def _Feeder():
    fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "model.py")
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    spec = importlib.util.spec_from_file_location("appmodel_qsts", fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.Feeder


def test_qsts_peak_matches_snapshot_and_restores():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    base_head = f._head_kw()
    r = f.run_qsts()
    assert r["ok"] and len(r["rows"]) == 24
    # the peak step is the hour where the load shape is 1.0 -> equals LoadMult=1.0
    dss.Text.Command("Clear"); dss.Text.Command(f'Redirect "{MASTER}"')
    dss.Text.Command("Set mode=snap"); dss.Text.Command("Set LoadMult=1.0")
    dss.Solution.Solve()
    snap_head = -dss.Circuit.TotalPower()[0]
    assert abs(r["peak_head_kw"] - snap_head) < 1.0
    # base restored
    f.solve()
    assert abs(f._head_kw() - base_head) < 1.0


def test_qsts_energy_integrates_consistently():
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.run_qsts(step_h=1.0)
    hand = sum(row["head_kw"] * 1.0 for row in r["rows"])
    assert abs(r["head_energy_kwh"] - hand) < 1e-6
    # energy per step lies between min and max head * hours
    assert r["min_head_kw"] * 24 - 1 <= r["head_energy_kwh"] <= r["peak_head_kw"] * 24 + 1


def test_qsts_pv_follows_irradiance():
    io_fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "io_import.py")
    spec = importlib.util.spec_from_file_location("appio_qsts", io_fp)
    import sys
    pyspa_dir = os.path.dirname(io_fp)
    if pyspa_dir not in sys.path:
        sys.path.insert(0, pyspa_dir)
    io = importlib.util.module_from_spec(spec); spec.loader.exec_module(io)
    import openpyxl
    d = tempfile.mkdtemp(); xl = os.path.join(d, "pv.xlsx"); wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3"]); s.append(["src", 11, 500])
    L = wb.create_sheet("Lines"); L.append(["name", "bus1", "bus2", "length", "units", "r1", "x1"])
    L.append(["l1", "src", "end", 5, "km", 0.3, 0.35])
    Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw", "kvar"]); Ld.append(["ld", "end", 800, 250])
    De = wb.create_sheet("DER"); De.append(["name", "bus", "kw", "pf"]); De.append(["pv", "end", 1500, 1.0])
    wb.save(xl)
    f = io.import_feeder(xl); f.solve()
    r = f.run_qsts()
    assert r["has_pv"] and r["pv_energy_kwh"] > 0
    night = next(x for x in r["rows"] if x["hour"] == 0)
    mid = next(x for x in r["rows"] if x["hour"] == 12)
    assert night["pv_kw"] < 10 and mid["pv_kw"] > 1000      # follows the bell curve
    assert mid["head_kw"] < night["head_kw"]                # PV offsets midday demand


def test_qsts_regulator_operation_counts():
    """Over a day of widely varying load the regulators tap (asset wear); a flat
    load profile produces no tap operations."""
    F = _Feeder()
    varying = [0.4, 0.4, 0.45, 0.5, 0.6, 0.75, 0.9, 1.0, 1.1, 1.0, 0.9, 0.85,
               0.9, 0.95, 1.0, 1.05, 1.1, 1.15, 1.0, 0.85, 0.7, 0.6, 0.5, 0.45]
    f = F().load(MASTER); f.solve()
    r = f.run_qsts(load_shape=varying)
    assert r["regulator_ops"] > 0, "varying load should move regulator taps"
    f2 = F().load(MASTER); f2.solve()
    r2 = f2.run_qsts(load_shape=[0.8] * 24)
    assert r2["regulator_ops"] == 0, "flat load should not move taps"


def test_qsts_flexible_horizon():
    """Horizon follows shape length x step: sub-hourly and multi-day both work."""
    F = _Feeder()
    base = [0.4, 0.4, 0.45, 0.5, 0.6, 0.75, 0.9, 1.0, 1.1, 1.0, 0.9, 0.85,
            0.9, 0.95, 1.0, 1.05, 1.1, 1.15, 1.0, 0.85, 0.7, 0.6, 0.5, 0.45]
    f = F().load(MASTER); f.solve()
    r_half = f.run_qsts(load_shape=base * 2, step_h=0.5)      # 48 pts @ 0.5h = 24h
    assert len(r_half["rows"]) == 48 and abs(r_half["horizon_h"] - 24.0) < 1e-6
    f2 = F().load(MASTER); f2.solve()
    r_2day = f2.run_qsts(load_shape=base * 2, step_h=1.0)     # 48 pts @ 1h = 48h
    assert abs(r_2day["horizon_h"] - 48.0) < 1e-6


def test_read_profiles_csv():
    io_fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "io_import.py")
    spec = importlib.util.spec_from_file_location("appio_prof", io_fp)
    import sys
    pyspa_dir = os.path.dirname(io_fp)
    if pyspa_dir not in sys.path:
        sys.path.insert(0, pyspa_dir)
    io = importlib.util.module_from_spec(spec); spec.loader.exec_module(io)
    import csv as csvmod
    d = tempfile.mkdtemp(); cp = os.path.join(d, "p.csv")
    with open(cp, "w", newline="") as fh:
        w = csvmod.writer(fh); w.writerow(["load", "pv", "step_h"])
        for k in range(48):
            w.writerow([0.8, 0.3 if 12 <= k < 36 else 0.0, 0.5])
    prof = io.read_profiles_csv(cp)
    assert len(prof["load_shape"]) == 48 and len(prof["pv_shape"]) == 48
    assert abs(prof["step_h"] - 0.5) < 1e-9
    # a feeder run with these profiles honours the step
    F = _Feeder(); f = F().load(MASTER); f.solve()
    r = f.run_qsts(load_shape=prof["load_shape"], pv_shape=prof["pv_shape"],
                   step_h=prof["step_h"])
    assert len(r["rows"]) == 48 and abs(r["horizon_h"] - 24.0) < 1e-6


def test_imported_feeder_profiles_drive_qsts():
    """A feeder imported with a Profiles sheet carries its load/PV shapes; run_qsts
    with no arguments uses them, and explicit shapes still override."""
    io_fp = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "pyspa", "io_import.py")
    import sys
    pyspa_dir = os.path.dirname(io_fp)
    if pyspa_dir not in sys.path:
        sys.path.insert(0, pyspa_dir)
    spec = importlib.util.spec_from_file_location("appio_qprof", io_fp)
    io = importlib.util.module_from_spec(spec); spec.loader.exec_module(io)
    import openpyxl
    d = tempfile.mkdtemp(); xl = os.path.join(d, "f.xlsx"); wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3"]); s.append(["src", 11, 500])
    L = wb.create_sheet("Lines"); L.append(["name", "bus1", "bus2", "length", "units", "r1", "x1"])
    L.append(["l1", "src", "end", 5, "km", 0.3, 0.35])
    Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw", "kvar"]); Ld.append(["ld", "end", 600, 200])
    P = wb.create_sheet("Profiles"); P.append(["type", "value", "step_h"])
    for v in [0.5, 0.6, 0.8, 1.0, 0.9, 0.7, 0.8, 1.0, 0.95, 0.75, 0.6, 0.5]:
        P.append(["load", v, 2.0])
    wb.save(xl)
    f = io.import_feeder(xl); f.solve()
    assert f.qsts_profiles is not None and len(f.qsts_profiles["load_shape"]) == 12
    r = f.run_qsts()                              # no args -> carried profiles
    assert len(r["rows"]) == 12 and abs(r["horizon_h"] - 24.0) < 1e-6
    r2 = f.run_qsts(load_shape=[0.8] * 24, step_h=1.0)   # explicit override
    assert len(r2["rows"]) == 24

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

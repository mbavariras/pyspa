"""Validate structured-file import (FR-7.3): a feeder transpiled from Excel to
OpenDSS must reproduce the identical hand-written OpenDSS model, single-phase
laterals import correctly, and the ratings overlay updates an existing feeder."""
import os
import sys
import importlib.util
import tempfile
import opendssdirect as dss
import pytest
from pyspa_val import tolerances as tol

_PYSPA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "pyspa")


def _mod(fname, modname):
    fp = os.path.join(_PYSPA_DIR, fname)
    if not os.path.exists(fp):
        pytest.skip("pyspa app not colocated")
    # io_import imports its sibling `model`; make that resolvable by file-path load
    if _PYSPA_DIR not in sys.path:
        sys.path.insert(0, _PYSPA_DIR)
    spec = importlib.util.spec_from_file_location(modname, fp)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _io():
    return _mod("io_import.py", "appio")


def _Feeder():
    return _mod("model.py", "appmodel_io").Feeder


def test_template_imports_and_matches_handwritten_opendss():
    """The transpiler must be exact: a feeder built from the template workbook
    equals the same feeder written directly in OpenDSS (voltages identical)."""
    io = _io()
    d = tempfile.mkdtemp()
    xlsx = os.path.join(d, "demo.xlsx")
    io.write_excel_template(xlsx)
    f = io.import_excel_feeder(xlsx)
    assert f.solve()
    imp = f.bus_voltages_pu()

    for c in ["Clear",
              "New Circuit.ref bus1=src basekv=11.0 pu=1.0 phases=3 "
              "mvasc3=200 mvasc1=150 x1r1=4 x0r0=3",
              "New Line.l1 bus1=src.1.2.3 bus2=b1.1.2.3 phases=3 r1=0.164 x1=0.112 "
              "r0=0.46 x0=0.46 c1=0 c0=0 length=1.0 units=km normamps=300 emergamps=375",
              "New Line.l2 bus1=b1.1.2.3 bus2=b2.1.2.3 phases=3 r1=0.164 x1=0.112 "
              "r0=0.46 x0=0.46 c1=0 c0=0 length=0.8 units=km normamps=300 emergamps=375",
              "New Load.load_b1 bus1=b1.1.2.3 phases=3 conn=wye kv=11.0 kw=400 kvar=150 model=1",
              "New Load.load_b2 bus1=b2.1.2.3 phases=3 conn=wye kv=11.0 kw=600 kvar=250 model=1",
              "Set voltagebases=[11.0]", "CalcVoltageBases"]:
        dss.Text.Command(c)
    dss.Solution.Solve()
    ref = {}
    for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
        b, ph = n.split("."); ref.setdefault(b.lower(), {})[int(ph)] = v
    worst = max(abs(imp[b][p] - ref[b][p]) for b in ref for p in ref[b])
    assert worst < 1e-9, f"imported != hand-written OpenDSS: {worst:.2e} pu"


def test_single_phase_lateral_imports():
    io = _io()
    import openpyxl
    d = tempfile.mkdtemp(); xl = os.path.join(d, "lat.xlsx")
    wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3", "mvasc1"]); s.append(["src", 11, 200, 150])
    L = wb.create_sheet("Lines"); L.append(["name", "bus1", "bus2", "phases", "nodes", "length", "units", "r1", "x1"])
    L.append(["main", "src", "b1", 3, "1.2.3", 1, "km", 0.164, 0.112])
    L.append(["lat", "b1", "b2", 1, "3", 0.5, "km", 0.3, 0.3])
    Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "phases", "nodes", "kw", "kvar"])
    Ld.append(["ld_c", "b2", 1, "3", 80, 20])
    wb.save(xl)
    f = io.import_excel_feeder(xl); assert f.solve()
    b2 = f.bus_voltages_pu().get("b2", {})
    assert sorted(b2) == [3], f"lateral should be phase C only, got {sorted(b2)}"


def test_ratings_overlay_updates_existing_feeder():
    io = _io(); F = _Feeder()
    import openpyxl
    d = tempfile.mkdtemp(); rx = os.path.join(d, "r.xlsx")
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Ratings"
    ws.append(["line", "normamps", "emergamps"])
    ws.append(["650632", 600, 750]); ws.append(["nosuch", 100, 100])
    wb.save(rx)
    master = next(m for fid, m in tol.discover_feeders() if "13" in fid)
    f = F().load(master); f.solve()
    res = io.apply_ratings_excel(f, rx)
    assert "650632" in res["updated"] and "nosuch" in res["missing"]
    dss.Lines.Name("650632")
    assert abs(dss.Lines.NormAmps() - 600) < 1e-6

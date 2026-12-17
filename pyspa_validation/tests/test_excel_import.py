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


def test_transformer_import_matches_handwritten_and_infers_lv_kv():
    """A 2-voltage feeder (HV source -> substation transformer -> LV feeder) must
    reproduce the hand-written OpenDSS model exactly, and LV loads must get the
    correct base kV by propagation (not specified in the sheet)."""
    io = _io()
    import openpyxl
    d = tempfile.mkdtemp(); xl = os.path.join(d, "tx.xlsx")
    wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3", "mvasc1"]); s.append(["hv", 33.0, 500, 350])
    T = wb.create_sheet("Transformers")
    T.append(["name", "hv_bus", "lv_bus", "phases", "nodes", "kv_hv", "kv_lv",
              "kva", "xhl_pct", "loadloss_pct", "conn_hv", "conn_lv"])
    T.append(["sub", "hv", "head", 3, "1.2.3", 33.0, 11.0, 5000, 8.0, 0.6, "delta", "wye"])
    L = wb.create_sheet("Lines")
    L.append(["name", "bus1", "bus2", "phases", "nodes", "length", "units", "r1", "x1", "r0", "x0"])
    L.append(["l1", "head", "b1", 3, "1.2.3", 1.0, "km", 0.164, 0.112, 0.46, 0.46])
    Ld = wb.create_sheet("Loads")
    Ld.append(["name", "bus", "phases", "nodes", "kw", "kvar"])
    Ld.append(["ld1", "b1", 3, "1.2.3", 800, 300])     # no kv -> infer 11 kV LV base
    wb.save(xl)

    f = io.import_excel_feeder(xl); assert f.solve()
    imp = f.bus_voltages_pu()
    for c in ["Clear",
              "New Circuit.ref bus1=hv basekv=33.0 pu=1.0 phases=3 mvasc3=500 mvasc1=350 x1r1=4 x0r0=3",
              "New Transformer.sub phases=3 windings=2 xhl=8.0 %loadloss=0.6 "
              "buses=(hv.1.2.3 head.1.2.3) conns=(delta wye) kvs=(33.0 11.0) kvas=(5000 5000)",
              "New Line.l1 bus1=head.1.2.3 bus2=b1.1.2.3 phases=3 r1=0.164 x1=0.112 "
              "r0=0.46 x0=0.46 c1=0 c0=0 length=1.0 units=km",
              "New Load.ld1 bus1=b1.1.2.3 phases=3 conn=wye kv=11.0 kw=800 kvar=300 model=1",
              "Set voltagebases=[11.0,33.0]", "CalcVoltageBases"]:
        dss.Text.Command(c)
    dss.Solution.Solve()
    ref = {}
    for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
        b, ph = n.split("."); ref.setdefault(b.lower(), {})[int(ph)] = v
    worst = max(abs(imp[b][p] - ref[b][p]) for b in ref for p in ref[b])
    assert worst < 1e-9, f"transformer import != hand-written: {worst:.2e} pu"
    # LV load drew sensible voltage -> its kV base was correct (wrong base => absurd pu)
    assert all(0.9 < imp["b1"][p] < 1.05 for p in (1, 2, 3)), imp["b1"]


def test_transformer_impedance_from_z_and_xr():
    """%Z + X/R nameplate style must derive xhl and loadloss correctly."""
    io = _io()
    import openpyxl, math
    d = tempfile.mkdtemp(); xl = os.path.join(d, "z.xlsx")
    wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3"]); s.append(["hv", 33, 500])
    T = wb.create_sheet("Transformers"); T.append(["name", "hv_bus", "lv_bus", "kv_hv", "kv_lv", "kva", "z_pct", "xr_ratio"])
    T.append(["t1", "hv", "lv", 33, 11, 5000, 8.0, 5.0])
    Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw"]); Ld.append(["l", "lv", 500])
    wb.save(xl)
    t = io.read_excel_feeder(xl)["transformers"][0]
    assert abs(t["xhl"] - 8.0 * 5 / math.sqrt(26)) < 1e-6
    assert abs(t["loadloss"] - 8.0 / math.sqrt(26)) < 1e-6


def test_json_and_csv_match_excel():
    """The same feeder read from Excel, JSON and a CSV folder must produce an
    identical OpenDSS model (shared normalisers, one spec)."""
    io = _io()
    import json, csv as csvmod
    d = tempfile.mkdtemp()
    xl = os.path.join(d, "f.xlsx"); io.write_excel_template(xl)
    spec = io.read_excel_feeder(xl)
    f_xl = io.import_feeder(xl); assert f_xl.solve()
    v_xl = f_xl.bus_voltages_pu()

    # JSON mirror
    jd = {"name": "fj",
          "source": {"bus": "src", "kv": 11.0, "pu": 1.0, "mvasc3": 200, "mvasc1": 150},
          "lines": [{"name": l["name"], "bus1": l["bus1"], "bus2": l["bus2"],
                     "phases": 3, "length": l["length"], "units": l["units"],
                     "r1": l["r1"], "x1": l["x1"], "r0": l["r0"], "x0": l["x0"],
                     "normamps": l["normamps"]} for l in spec["lines"]],
          "loads": [{"name": l["name"], "bus": l["bus"], "phases": 3, "kv": 11.0,
                     "kw": l["kw"], "kvar": l["kvar"]} for l in spec["loads"]]}
    jp = os.path.join(d, "fj.json"); json.dump(jd, open(jp, "w"))
    f_js = io.import_feeder(jp); assert f_js.solve()
    v_js = f_js.bus_voltages_pu()

    # CSV folder mirror
    cd = os.path.join(d, "csvf"); os.makedirs(cd)
    with open(os.path.join(cd, "source.csv"), "w", newline="") as fh:
        w = csvmod.writer(fh); w.writerow(["bus", "kv", "pu", "mvasc3", "mvasc1"])
        w.writerow(["src", 11.0, 1.0, 200, 150])
    with open(os.path.join(cd, "lines.csv"), "w", newline="") as fh:
        w = csvmod.writer(fh)
        w.writerow(["name", "bus1", "bus2", "phases", "length", "units", "r1", "x1", "r0", "x0", "normamps"])
        for l in spec["lines"]:
            w.writerow([l["name"], l["bus1"], l["bus2"], 3, l["length"], l["units"],
                        l["r1"], l["x1"], l["r0"], l["x0"], l["normamps"]])
    with open(os.path.join(cd, "loads.csv"), "w", newline="") as fh:
        w = csvmod.writer(fh); w.writerow(["name", "bus", "phases", "kv", "kw", "kvar"])
        for l in spec["loads"]:
            w.writerow([l["name"], l["bus"], 3, 11.0, l["kw"], l["kvar"]])
    f_cs = io.import_feeder(cd); assert f_cs.solve()
    v_cs = f_cs.bus_voltages_pu()

    buses = set(v_xl) & set(v_js) & set(v_cs)
    assert buses
    dj = max(abs(v_xl[b][p] - v_js[b][p]) for b in buses for p in v_xl[b])
    dc = max(abs(v_xl[b][p] - v_cs[b][p]) for b in buses for p in v_xl[b])
    assert dj < 1e-9 and dc < 1e-9, f"JSON {dj:.2e} / CSV {dc:.2e}"


def test_read_feeder_dispatch_and_bad_type():
    io = _io()
    d = tempfile.mkdtemp()
    xl = os.path.join(d, "f.xlsx"); io.write_excel_template(xl)
    assert io.read_feeder(xl)["source"]["kv"] == 11.0     # dispatches by extension
    with pytest.raises(ValueError):
        io.read_feeder(os.path.join(d, "feeder.dwg"))     # unsupported type


def test_regulator_boosts_and_matches_handwritten():
    """A line voltage regulator must boost a sagging downstream voltage (tap moves)
    and reproduce the identical hand-written OpenDSS transformer+RegControl."""
    io = _io()
    import openpyxl
    d = tempfile.mkdtemp()

    def build(with_reg):
        xl = os.path.join(d, f"r{int(with_reg)}.xlsx"); wb = openpyxl.Workbook()
        s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3", "mvasc1"]); s.append(["src", 11, 300, 200])
        L = wb.create_sheet("Lines"); L.append(["name", "bus1", "bus2", "length", "units", "r1", "x1", "r0", "x0"])
        L.append(["feed", "src", "reg_in", 8, "km", 0.3, 0.35, 0.5, 0.5])
        L.append(["tail", "reg_out", "load_bus", 0.5, "km", 0.3, 0.35, 0.5, 0.5])
        if with_reg:
            R = wb.create_sheet("Regulators"); R.append(["name", "bus1", "bus2", "kv", "vreg", "band"])
            R.append(["reg", "reg_in", "reg_out", 11, 125, 2])
        else:
            L.append(["jump", "reg_in", "reg_out", 0.001, "km", 0.001, 0.001, 0.001, 0.001])
        Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw", "kvar"]); Ld.append(["ld", "load_bus", 1500, 600])
        wb.save(xl); return xl

    f0 = io.import_feeder(build(False)); f0.solve()
    v0 = min(min(p.values()) for p in f0.bus_voltages_pu().values())
    f1 = io.import_feeder(build(True)); f1.solve()
    imp = f1.bus_voltages_pu()
    v_regout = min(imp["reg_out"].values())
    assert v_regout > v0 + 0.02, f"regulator should boost: {v0:.4f} -> {v_regout:.4f}"
    assert f1.regulator_taps().get("reg", 0) != 0, "regulator tap should have moved"

    ptr = (11 * 1000 / 3 ** 0.5) / 120
    for c in ["Clear", "New Circuit.ref bus1=src basekv=11 pu=1.0 phases=3 mvasc3=300 mvasc1=200 x1r1=4 x0r0=3",
              "New Line.feed bus1=src.1.2.3 bus2=reg_in.1.2.3 phases=3 r1=0.3 x1=0.35 r0=0.5 x0=0.5 c1=0 c0=0 length=8 units=km",
              "New Transformer.reg phases=3 windings=2 xhl=0.01 buses=(reg_in.1.2.3 reg_out.1.2.3) conns=(wye wye) kvs=(11 11) kvas=(5000 5000)",
              f"New RegControl.reg transformer=reg winding=2 vreg=125 band=2 ptratio={ptr:.4f}",
              "New Line.tail bus1=reg_out.1.2.3 bus2=load_bus.1.2.3 phases=3 r1=0.3 x1=0.35 r0=0.5 x0=0.5 c1=0 c0=0 length=0.5 units=km",
              "New Load.ld bus1=load_bus.1.2.3 phases=3 conn=wye kv=11 kw=1500 kvar=600 model=1",
              "Set voltagebases=[11]", "CalcVoltageBases", "Set ControlMode=Static"]:
        dss.Text.Command(c)
    dss.Solution.Solve()
    ref = {}
    for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
        b, ph = n.split("."); ref.setdefault(b.lower(), {})[int(ph)] = v
    worst = max(abs(imp[b][p] - ref[b][p]) for b in ref for p in ref[b] if b in imp)
    assert worst < 1e-6, f"regulator import != hand-written: {worst:.2e} pu"


def test_der_sheet_imports_pv_and_control():
    """A DER sheet adds PV to the imported feeder (raising voltage), and a 'control'
    value attaches a smart-inverter control (mitigating the rise)."""
    io = _io()
    import openpyxl
    d = tempfile.mkdtemp()

    def build(control):
        xl = os.path.join(d, f"der_{control or 'none'}.xlsx"); wb = openpyxl.Workbook()
        s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3"]); s.append(["src", 11, 500])
        L = wb.create_sheet("Lines"); L.append(["name", "bus1", "bus2", "length", "units", "r1", "x1"])
        L.append(["l1", "src", "end", 8, "km", 0.3, 0.35])
        Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw", "kvar"]); Ld.append(["ld", "end", 200, 60])
        De = wb.create_sheet("DER"); De.append(["name", "bus", "kw", "pf", "control"])
        De.append(["pv1", "end", 3000, 1.0, control or ""])
        wb.save(xl); return xl

    # capture each voltage immediately after its own solve (single global circuit)
    f_none_load = io.import_feeder(build(""))
    f_none_load.solve()
    v_with = max(f_none_load.bus_voltages_pu()["end"].values())

    # no-DER baseline
    xl0 = os.path.join(d, "nodeer.xlsx"); wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3"]); s.append(["src", 11, 500])
    L = wb.create_sheet("Lines"); L.append(["name", "bus1", "bus2", "length", "units", "r1", "x1"])
    L.append(["l1", "src", "end", 8, "km", 0.3, 0.35])
    Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw", "kvar"]); Ld.append(["ld", "end", 200, 60])
    wb.save(xl0)
    f0 = io.import_feeder(xl0); f0.solve()
    v_without = max(f0.bus_voltages_pu()["end"].values())
    assert v_with > v_without + 1e-3, "DER sheet PV should raise the voltage"

    fc = io.import_feeder(build("voltvar")); fc.solve()
    v_ctrl = max(fc.bus_voltages_pu()["end"].values())
    assert v_ctrl < v_with - 1e-3, "voltvar control should mitigate the rise"


def test_line_geometry_impedance_matches_carson():
    """A line built from conductor + geometry must have an impedance that matches
    hand-computed modified Carson's equations (validates the geometry path)."""
    io = _io()
    import openpyxl, math
    import numpy as np
    import opendssdirect as dss
    d = tempfile.mkdtemp(); xl = os.path.join(d, "geo.xlsx"); wb = openpyxl.Workbook()
    s = wb.active; s.title = "Source"; s.append(["bus", "kv", "mvasc3"]); s.append(["src", 11, 500])
    C = wb.create_sheet("Conductors")
    C.append(["name", "gmr", "gmr_units", "rac", "rac_units", "diam", "diam_units", "normamps"])
    C.append(["acsr", 0.0244, "ft", 0.306, "mi", 0.721, "in", 400])
    G = wb.create_sheet("Geometry"); G.append(["name", "conductor", "phase", "x", "height", "units"])
    for ph, x in [(1, -1.0), (2, 0.0), (3, 1.0)]:
        G.append(["geo", "acsr", ph, x, 29, "ft"])
    Lg = wb.create_sheet("Lines"); Lg.append(["name", "bus1", "bus2", "geometry", "length", "units"])
    Lg.append(["l1", "src", "end", "geo", 1, "mi"])
    Ld = wb.create_sheet("Loads"); Ld.append(["name", "bus", "kw", "kvar"]); Ld.append(["ld", "end", 300, 100])
    wb.save(xl)
    f = io.import_feeder(xl); assert f.solve()

    dss.Lines.Name("l1"); n = dss.Lines.Phases()
    rm, xm = dss.Lines.RMatrix(), dss.Lines.XMatrix()
    Z = np.array([[complex(rm[i * n + j], xm[i * n + j]) for j in range(n)] for i in range(n)])
    a = np.exp(2j * math.pi / 3); A = np.array([[1, 1, 1], [1, a * a, a], [1, a, a * a]])
    Z1 = (np.linalg.inv(A) @ Z @ A)[1, 1]

    GMR, Rac = 0.0244, 0.306
    pos = {1: (-1.0, 29), 2: (0.0, 29), 3: (1.0, 29)}
    dd = lambda i, j: math.hypot(pos[i][0] - pos[j][0], pos[i][1] - pos[j][1])
    zii = complex(Rac + 0.0953, 0.12134 * (math.log(1 / GMR) + 7.93402))
    zij = lambda x: complex(0.0953, 0.12134 * (math.log(1 / x) + 7.93402))
    Zc = np.array([[zii if i == j else zij(dd(i, j)) for j in (1, 2, 3)] for i in (1, 2, 3)])
    Z1c = (np.linalg.inv(A) @ Zc @ A)[1, 1]

    assert abs(Z1.real - Z1c.real) < 0.02, f"R1 {Z1.real:.4f} vs Carson {Z1c.real:.4f}"
    assert abs(Z1.imag - Z1c.imag) < 0.02, f"X1 {Z1.imag:.4f} vs Carson {Z1c.imag:.4f}"
    # and the conductor's rating flows through to the line
    assert abs(dss.Lines.NormAmps() - 400) < 1e-6

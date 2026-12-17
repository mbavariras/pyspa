"""Structured-file import for PySPA.

Whole-feeder import: read a feeder described in a spreadsheet and *transpile it to
OpenDSS*, so the imported network is an ordinary OpenDSS model — Path 1 is
preserved (OpenDSS stays the one canonical model), and every downstream analysis
(faults, scenarios, proposals) works unchanged because the feeder has a real
`.dss` path.

Data overlay: apply supplementary data (e.g. conductor current ratings) from a
spreadsheet onto an already-loaded feeder.

Excel is the first format; the reader produces a plain `spec` dict, so CSV/JSON
readers can be added later by producing the same spec.

Excel schema (sheet names are case-insensitive; unknown columns are ignored):

  Source  (one row)  : bus, kv, [pu=1.0], [mvasc3], [mvasc1], [x1r1=4], [x0r0=3]
  Lines              : name, bus1, bus2, [phases=3], [nodes], length, [units=m],
                       r1, x1, [r0], [x0], [c1=0], [c0=0], [normamps], [emergamps]
  Loads              : name, bus, [phases=3], [nodes], [kv], kw, [kvar=0],
                       [conn=wye], [model=1]
  Buses   (optional) : name, [x], [y], [kv]
  Ratings (optional) : line, normamps, [emergamps]        # overlay data

`nodes` is an OpenDSS node spec like "1.2.3" or "3" (single-phase C); if omitted
it defaults to 1..phases. Impedances r1/x1/r0/x0 are per `units` length (ohms);
c1/c0 are nF per length. Base kV is line-to-line.
"""
from __future__ import annotations
import math
import os

try:                       # installed as a package
    from pyspa.model import Feeder
except ImportError:        # run in place
    from model import Feeder


# ---- low-level helpers ------------------------------------------------------
def _num(v, default=0.0):
    try:
        if v is None or v == "":
            return float(default)
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _str(v, default=""):
    return str(v).strip() if v is not None else default


def _sheet_rows(ws):
    """Yield each data row of a worksheet as a dict keyed by lowercased header."""
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return
    headers = [(_str(h).lower() if h is not None else "") for h in rows[0]]
    for r in rows[1:]:
        if r is None or all(c is None or _str(c) == "" for c in r):
            continue
        yield {headers[i]: r[i] for i in range(min(len(headers), len(r)))}


def _nodes(row, phases):
    n = _str(row.get("nodes"))
    if n:
        return n
    return ".".join(str(i) for i in range(1, int(phases) + 1))


# ---- Excel -> spec ----------------------------------------------------------
# ---- row normalisers (format-independent; shared by Excel/JSON/CSV) ----------
def _norm_source(r: dict) -> dict:
    s = {
        "bus": _str(r.get("bus")), "kv": _num(r.get("kv")),
        "pu": _num(r.get("pu"), 1.0),
        "mvasc3": _num(r.get("mvasc3"), 0.0), "mvasc1": _num(r.get("mvasc1"), 0.0),
        "x1r1": _num(r.get("x1r1"), 4.0), "x0r0": _num(r.get("x0r0"), 3.0),
    }
    if not s["bus"] or s["kv"] <= 0:
        raise ValueError("Source needs a bus name and a positive kv")
    return s


def _norm_line(r: dict) -> dict:
    ph = int(_num(r.get("phases"), 3))
    return {
        "name": _str(r.get("name")), "bus1": _str(r.get("bus1")),
        "bus2": _str(r.get("bus2")), "phases": ph, "nodes": _nodes(r, ph),
        "length": _num(r.get("length"), 1.0), "units": _str(r.get("units"), "m"),
        "geometry": _str(r.get("geometry")),      # if set, impedance comes from it
        "r1": _num(r.get("r1")), "x1": _num(r.get("x1")),
        "r0": _num(r.get("r0"), _num(r.get("r1"))),
        "x0": _num(r.get("x0"), _num(r.get("x1"))),
        "c1": _num(r.get("c1"), 0.0), "c0": _num(r.get("c0"), 0.0),
        "normamps": _num(r.get("normamps"), 0.0),
        "emergamps": _num(r.get("emergamps"), 0.0),
    }


def _norm_load(r: dict) -> dict:
    ph = int(_num(r.get("phases"), 3))
    return {
        "name": _str(r.get("name")), "bus": _str(r.get("bus")), "phases": ph,
        "nodes": _nodes(r, ph), "kv": _num(r.get("kv"), 0.0),
        "kw": _num(r.get("kw")), "kvar": _num(r.get("kvar"), 0.0),
        "conn": _str(r.get("conn"), "wye"), "model": int(_num(r.get("model"), 1)),
    }


def _norm_transformer(r: dict) -> dict:
    ph = int(_num(r.get("phases"), 3))
    # impedance: prefer explicit %X (xhl) and %R (loadloss); else derive from %Z
    # and X/R ratio (common on utility nameplates).
    xhl = _num(r.get("xhl_pct"), _num(r.get("x_pct")))
    rpct = _num(r.get("loadloss_pct"), _num(r.get("r_pct")))
    z = _num(r.get("z_pct"))
    xr = _num(r.get("xr_ratio"))
    if xhl <= 0 and z > 0:
        if xr > 0:
            xhl = z * xr / math.sqrt(1 + xr * xr)
            rpct = rpct or z / math.sqrt(1 + xr * xr)
        else:
            xhl = z            # treat %Z as reactance when X/R unknown
    return {
        "name": _str(r.get("name")), "hv_bus": _str(r.get("hv_bus")),
        "lv_bus": _str(r.get("lv_bus")), "phases": ph, "nodes": _nodes(r, ph),
        "kv_hv": _num(r.get("kv_hv")), "kv_lv": _num(r.get("kv_lv")),
        "kva": _num(r.get("kva")), "xhl": xhl, "loadloss": rpct,
        "conn_hv": _str(r.get("conn_hv"), "delta"),
        "conn_lv": _str(r.get("conn_lv"), "wye"),
    }


def _norm_regulator(r: dict) -> dict:
    """A line voltage regulator: a 1:1 transformer plus a tap control that holds
    `vreg` volts (on the 120 V base) within `band`. PT ratio defaults to the
    monitored winding's line-to-neutral voltage over 120 V."""
    ph = int(_num(r.get("phases"), 3))
    kv = _num(r.get("kv"))
    conn = _str(r.get("conn"), "wye")
    if conn.startswith("d"):                       # delta: L-L monitored
        ptr_default = kv * 1000 / 120 if kv > 0 else 1.0
    else:                                          # wye: L-N monitored
        ptr_default = (kv * 1000 / math.sqrt(3)) / 120 if kv > 0 else 1.0
    return {
        "name": _str(r.get("name")), "bus1": _str(r.get("bus1")),
        "bus2": _str(r.get("bus2")), "phases": ph, "nodes": _nodes(r, ph),
        "kv": kv, "kva": _num(r.get("kva"), 5000.0),
        "vreg": _num(r.get("vreg"), 122.0), "band": _num(r.get("band"), 2.0),
        "ptratio": _num(r.get("ptratio"), ptr_default),
        "xhl": _num(r.get("xhl"), 0.01), "conn": conn,
    }


def _norm_conductor(r: dict) -> dict:
    """A conductor (OpenDSS WireData): GMR, AC resistance and diameter with units.
    Defaults match common overhead practice (GMR ft, Rac per mile, diam inches)."""
    return {
        "name": _str(r.get("name")),
        "gmr": _num(r.get("gmr")), "gmr_units": _str(r.get("gmr_units"), "ft"),
        "rac": _num(r.get("rac")), "rac_units": _str(r.get("rac_units"), "mi"),
        "diam": _num(r.get("diam")), "diam_units": _str(r.get("diam_units"), "in"),
        "normamps": _num(r.get("normamps"), 0.0),
    }


def _norm_der(r: dict) -> dict:
    """A distributed-energy / PV inverter (rooftop solar etc.). control is one of
    '', 'voltvar', 'voltwatt', 'vv_vw' (IEEE 1547-2018 smart-inverter modes)."""
    ph = int(_num(r.get("phases"), 3))
    ctrl = _str(r.get("control")).lower()
    return {
        "name": _str(r.get("name")), "bus": _str(r.get("bus")), "phases": ph,
        "nodes": _nodes(r, ph), "kw": _num(r.get("kw")),
        "pf": _num(r.get("pf"), 1.0), "kv": _num(r.get("kv"), 0.0),
        "control": ctrl if ctrl in ("voltvar", "voltwatt", "vv_vw") else "",
    }


def _spec_from_tables(name: str, tables: dict) -> dict:
    """Build a feeder spec from format-independent tables: each of 'source',
    'lines', 'loads', 'transformers', 'buses', 'ratings' is a list of row-dicts
    keyed by lowercased column name. Shared by the Excel, JSON and CSV readers."""
    def t(key):
        return tables.get(key, []) or []

    src_rows = t("source")
    if not src_rows:
        raise ValueError("feeder has no 'source' (need bus, kv)")
    source = _norm_source(src_rows[0])

    lines = [_norm_line(r) for r in t("lines") if _str(r.get("name"))]
    loads = [_norm_load(r) for r in t("loads") if _str(r.get("name"))]
    transformers = [_norm_transformer(r) for r in t("transformers") if _str(r.get("name"))]
    regulators = [_norm_regulator(r) for r in t("regulators") if _str(r.get("name"))]
    ders = [_norm_der(r) for r in t("der") if _str(r.get("name"))]
    # QSTS profiles (long format): rows with type 'load' / 'pv' in time order
    prof_load, prof_pv, prof_step = [], [], None
    for r in t("profiles"):
        typ = _str(r.get("type")).lower()
        if typ == "load":
            prof_load.append(_num(r.get("value")))
        elif typ in ("pv", "solar"):
            prof_pv.append(_num(r.get("value")))
        if prof_step is None and _num(r.get("step_h")) > 0:
            prof_step = _num(r.get("step_h"))
    profiles = None
    if len(prof_load) >= 2:
        profiles = {"load_shape": prof_load, "pv_shape": (prof_pv or None),
                    "step_h": prof_step or (24.0 / len(prof_load))}
    conductors = [_norm_conductor(r) for r in t("conductors") if _str(r.get("name"))]
    # geometry: multiple rows per geometry name, one per conductor position
    import collections
    geometry = collections.OrderedDict()
    for r in t("geometry"):
        gname = _str(r.get("name"))
        if not gname or not _str(r.get("conductor")):
            continue
        geometry.setdefault(gname, []).append({
            "conductor": _str(r.get("conductor")),
            "phase": int(_num(r.get("phase"), 0)),      # 0 = sequential / neutral
            "x": _num(r.get("x")), "height": _num(r.get("height"), _num(r.get("h"))),
            "units": _str(r.get("units"), "ft"),
        })

    coords, bus_kv = {}, {}
    for r in t("buses"):
        nm = _str(r.get("name")).lower()
        if not nm:
            continue
        if r.get("x") is not None or r.get("y") is not None:
            coords[nm] = (_num(r.get("x")), _num(r.get("y")))
        if _num(r.get("kv")) > 0:
            bus_kv[nm] = _num(r.get("kv"))

    ratings = {}
    for r in t("ratings"):
        ln = _str(r.get("line"))
        if ln:
            ratings[ln.lower()] = (_num(r.get("normamps")), _num(r.get("emergamps")))

    name = "".join(c if c.isalnum() else "_" for c in name) or "imported"
    return {"name": name, "source": source, "lines": lines, "loads": loads,
            "transformers": transformers, "regulators": regulators, "ders": ders,
            "conductors": conductors, "geometry": geometry, "profiles": profiles,
            "coords": coords, "bus_kv": bus_kv, "ratings": ratings}


# ---- format readers (each produces the same spec) ---------------------------
_TABLES = ("source", "lines", "loads", "transformers", "regulators", "der",
           "conductors", "geometry", "profiles", "buses", "ratings")


def read_excel_feeder(path: str) -> dict:
    """Parse an .xlsx feeder workbook into a spec dict."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    sheets = {n.lower(): wb[n] for n in wb.sheetnames}
    tables = {k: list(_sheet_rows(sheets[k])) for k in _TABLES if k in sheets}
    if "source" not in tables:
        raise ValueError("workbook has no 'Source' sheet (need bus, kv)")
    name = os.path.splitext(os.path.basename(path))[0]
    return _spec_from_tables(name, tables)


def read_json_feeder(path: str) -> dict:
    """Parse a .json feeder (one file; arrays mirror the Excel sheets) into a spec.
    Each table is an array of objects; 'source' may be a single object or a
    one-element array. Keys are lowercased so they match the Excel column names."""
    import json
    with open(path) as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("JSON feeder must be an object with 'source'/'lines'/…")

    def lower_rows(v):
        if v is None:
            return []
        if isinstance(v, dict):               # a single object (e.g. source)
            v = [v]
        out = []
        for row in v:
            if isinstance(row, dict):
                out.append({str(k).lower(): val for k, val in row.items()})
        return out

    tables = {k: lower_rows(data.get(k)) for k in _TABLES}
    if not tables.get("source"):
        raise ValueError("JSON feeder has no 'source' (need bus, kv)")
    name = _str(data.get("name")) or os.path.splitext(os.path.basename(path))[0]
    return _spec_from_tables(name, tables)


def read_csv_feeder(path: str) -> dict:
    """Parse a feeder from a folder of CSVs (source.csv, lines.csv, loads.csv, and
    optionally transformers.csv, buses.csv, ratings.csv). `path` may be the folder
    or any one of those .csv files inside it. Headers are the Excel column names."""
    import csv
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    tables = {}
    for k in _TABLES:
        fp = os.path.join(folder, k + ".csv")
        if os.path.exists(fp):
            with open(fp, newline="") as fh:
                rows = []
                for row in csv.DictReader(fh):
                    rows.append({str(c).lower(): v for c, v in row.items() if c})
                tables[k] = rows
    if not tables.get("source"):
        raise ValueError(f"no source.csv found in {folder}")
    name = os.path.basename(os.path.normpath(folder))
    return _spec_from_tables(name, tables)


def read_profiles_csv(path: str) -> dict:
    """Read daily QSTS profiles from a CSV with a 'load' column and an optional
    'pv' column (one row per time step, multipliers in 0..~1.2+). An optional
    'step_h' column (or a single value in its first cell) sets the step length,
    default 24 h / n steps. Returns {'load_shape', 'pv_shape', 'step_h'} for
    Feeder.run_qsts()."""
    import csv
    load, pv, step = [], [], None
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            r = {str(k).lower(): v for k, v in row.items() if k}
            if "load" not in r:
                raise ValueError("profiles CSV needs a 'load' column")
            load.append(_num(r.get("load")))
            if "pv" in r:
                pv.append(_num(r.get("pv")))
            if step is None and _num(r.get("step_h")) > 0:
                step = _num(r.get("step_h"))
    if len(load) < 2:
        raise ValueError("profiles CSV needs at least 2 rows")
    if step is None:
        step = 24.0 / len(load)                 # default: profile spans one day
    return {"load_shape": load, "pv_shape": (pv or None), "step_h": step}


def read_feeder(path: str) -> dict:
    """Dispatch to the right reader by extension (or folder → CSV)."""
    if os.path.isdir(path):
        return read_csv_feeder(path)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        return read_excel_feeder(path)
    if ext == ".json":
        return read_json_feeder(path)
    if ext == ".csv":
        return read_csv_feeder(path)
    raise ValueError(f"unsupported feeder file type: {ext or path}")


def _bus_base_kv(spec: dict) -> dict:
    """Propagate line-to-line base kV to every bus from the source, over lines
    (same kV both ends) and transformers (HV↔LV kV change). Lets loads on the LV
    side of a transformer get the right kV at build time, which the single-voltage
    default cannot. Buses given an explicit kV in the Buses sheet keep it."""
    import collections
    adj = collections.defaultdict(list)          # bus -> [(bus, kv_at_that_bus)]
    for ln in spec["lines"]:
        b1, b2 = ln["bus1"].lower(), ln["bus2"].lower()
        adj[b1].append((b2, None)); adj[b2].append((b1, None))   # None = same kV
    for t in spec.get("transformers", []):
        hv, lv = t["hv_bus"].lower(), t["lv_bus"].lower()
        adj[hv].append((lv, t["kv_lv"])); adj[lv].append((hv, t["kv_hv"]))
    for rg in spec.get("regulators", []):          # 1:1 — same kV both ends
        b1, b2 = rg["bus1"].lower(), rg["bus2"].lower()
        adj[b1].append((b2, None)); adj[b2].append((b1, None))
    src = spec["source"]["bus"].lower()
    base = dict(spec.get("bus_kv", {}))          # explicit overrides win
    base.setdefault(src, spec["source"]["kv"])
    q = collections.deque([src])
    while q:
        u = q.popleft()
        for v, kv_change in adj[u]:
            kv = kv_change if kv_change is not None else base[u]
            if v not in base:
                base[v] = kv; q.append(v)
    return base


# ---- spec -> OpenDSS --------------------------------------------------------
def spec_to_dss(spec: dict, dss_path: str) -> str:
    """Write the spec as a self-contained .dss (plus a coords file if coords are
    given). Returns the .dss path."""
    src = spec["source"]
    cmds = [f"Clear", f"New Circuit.{spec['name']} bus1={src['bus']} "
            f"basekv={src['kv']} pu={src['pu']} phases=3"]
    if src["mvasc3"] > 0:
        cmds[-1] += f" mvasc3={src['mvasc3']}"
        cmds[-1] += (f" mvasc1={src['mvasc1']}" if src["mvasc1"] > 0
                     else f" mvasc1={src['mvasc3']}")
        cmds[-1] += f" x1r1={src['x1r1']} x0r0={src['x0r0']}"

    # conductors (WireData) and line geometries (LineGeometry) — OpenDSS then
    # computes the R/X/C matrices from the physical arrangement (Carson's eqns)
    for w in spec.get("conductors", []):
        c = (f"New WireData.{w['name']} GMRac={w['gmr']} GMRunits={w['gmr_units']} "
             f"Rac={w['rac']} Runits={w['rac_units']} "
             f"Diam={w['diam']} Radunits={w['diam_units']}")
        if w["normamps"] > 0:
            c += f" normamps={w['normamps']}"
        cmds.append(c)
    for gname, conds in spec.get("geometry", {}).items():
        nph = sum(1 for cc in conds if cc["phase"] != 0) or len(conds)
        cmds.append(f"New LineGeometry.{gname} nconds={len(conds)} nphases={nph} reduce=y")
        for i, cc in enumerate(conds, start=1):
            cmds.append(f"~ cond={i} wire={cc['conductor']} "
                        f"x={cc['x']} h={cc['height']} units={cc['units']}")

    for ln in spec["lines"]:
        head = (f"New Line.{ln['name']} bus1={ln['bus1']}.{ln['nodes']} "
                f"bus2={ln['bus2']}.{ln['nodes']} phases={ln['phases']} ")
        if ln.get("geometry"):
            c = head + f"geometry={ln['geometry']} length={ln['length']} units={ln['units']}"
        else:
            c = head + (f"r1={ln['r1']} x1={ln['x1']} r0={ln['r0']} x0={ln['x0']} "
                        f"c1={ln['c1']} c0={ln['c0']} "
                        f"length={ln['length']} units={ln['units']}")
        if ln["normamps"] > 0:
            c += f" normamps={ln['normamps']}"
            c += f" emergamps={ln['emergamps'] or ln['normamps'] * 1.25}"
        cmds.append(c)

    for t in spec.get("transformers", []):
        c = (f"New Transformer.{t['name']} phases={t['phases']} windings=2 "
             f"xhl={t['xhl']}")
        if t["loadloss"] > 0:
            c += f" %loadloss={t['loadloss']}"
        c += (f" buses=({t['hv_bus']}.{t['nodes']} {t['lv_bus']}.{t['nodes']}) "
              f"conns=({t['conn_hv']} {t['conn_lv']}) "
              f"kvs=({t['kv_hv']} {t['kv_lv']}) kvas=({t['kva']} {t['kva']})")
        cmds.append(c)

    for rg in spec.get("regulators", []):
        cmds.append(f"New Transformer.{rg['name']} phases={rg['phases']} windings=2 "
                    f"xhl={rg['xhl']} buses=({rg['bus1']}.{rg['nodes']} "
                    f"{rg['bus2']}.{rg['nodes']}) conns=({rg['conn']} {rg['conn']}) "
                    f"kvs=({rg['kv']} {rg['kv']}) kvas=({rg['kva']} {rg['kva']})")
        cmds.append(f"New RegControl.{rg['name']} transformer={rg['name']} winding=2 "
                    f"vreg={rg['vreg']} band={rg['band']} ptratio={rg['ptratio']:.4f}")

    base_kv = _bus_base_kv(spec)
    for ld in spec["loads"]:
        kv = ld["kv"]
        if kv <= 0:
            base = base_kv.get(ld["bus"].lower(), src["kv"])
            kv = base if ld["phases"] >= 3 else base / math.sqrt(3)
        cmds.append(f"New Load.{ld['name']} bus1={ld['bus']}.{ld['nodes']} "
                    f"phases={ld['phases']} conn={ld['conn']} kv={kv:.5f} "
                    f"kw={ld['kw']} kvar={ld['kvar']} model={ld['model']}")

    for d in spec.get("ders", []):
        kv = d["kv"]
        if kv <= 0:
            base = base_kv.get(d["bus"].lower(), src["kv"])
            kv = base if d["phases"] >= 3 else base / math.sqrt(3)
        ctrl, pf = d["control"], d["pf"]
        kva = (d["kw"] / abs(pf) if (pf and abs(pf) < 1 and not ctrl) else d["kw"] * 1.2)
        cmds.append(f"New PVSystem.{d['name']} bus1={d['bus']}.{d['nodes']} "
                    f"phases={d['phases']} kv={kv:.5f} kVA={kva:.4f} Pmpp={d['kw']} "
                    f"irradiance=1 pf={1.0 if ctrl else pf} %cutin=0 %cutout=0 "
                    f"vminpu=0.8 vmaxpu=1.2")
        if ctrl in ("voltvar", "vv_vw"):
            cmds.append(f"New XYcurve.{d['name']}_vv npts=4 "
                        "Xarray=(0.92,0.98,1.02,1.08) Yarray=(0.44,0,0,-0.44)")
        if ctrl in ("voltwatt", "vv_vw"):
            cmds.append(f"New XYcurve.{d['name']}_vw npts=2 Xarray=(1.06,1.10) Yarray=(1.0,0.2)")
        if ctrl:
            sel = ("combimode=VV_VW" if ctrl == "vv_vw"
                   else f"mode={'VOLTVAR' if ctrl == 'voltvar' else 'VOLTWATT'}")
            c = (f"New InvControl.{d['name']}_inv {sel} voltage_curvex_ref=rated "
                 f"DERList=[PVSystem.{d['name']}]")
            if ctrl in ("voltvar", "vv_vw"):
                c += f" vvc_curve1={d['name']}_vv"
            if ctrl in ("voltwatt", "vv_vw"):
                c += f" voltwatt_curve={d['name']}_vw"
            cmds.append(c)

    kvs = sorted({src["kv"], *base_kv.values()})
    cmds.append("Set voltagebases=[" + ",".join(f"{k}" for k in kvs) + "]")
    cmds.append("CalcVoltageBases")

    if spec["coords"]:
        coord_path = os.path.splitext(dss_path)[0] + "_coords.csv"
        with open(coord_path, "w") as fh:
            for bus, (x, y) in spec["coords"].items():
                fh.write(f"{bus},{x},{y}\n")
        cmds.append(f"BusCoords {os.path.basename(coord_path)}")

    with open(dss_path, "w") as fh:
        fh.write("\n".join(cmds) + "\n")
    return dss_path


def import_feeder(path: str, out_dss: str = None) -> Feeder:
    """Read a feeder from Excel (.xlsx), JSON (.json) or CSV (a folder, or any
    .csv in it), transpile it to OpenDSS, load and return the Feeder. The
    generated .dss is a reusable OpenDSS model in its own right."""
    spec = read_feeder(path)
    if out_dss is None:
        base = os.path.normpath(path)
        if os.path.isdir(base) or os.path.splitext(base)[1].lower() == ".csv":
            folder = base if os.path.isdir(base) else os.path.dirname(base)
            out_dss = os.path.join(folder, spec["name"] + ".dss")
        else:
            out_dss = os.path.splitext(base)[0] + ".dss"
    spec_to_dss(spec, out_dss)
    feeder = Feeder().load(out_dss)
    feeder.qsts_profiles = spec.get("profiles")   # carried into run_qsts()
    return feeder


def import_excel_feeder(xlsx_path: str, out_dss: str = None) -> Feeder:
    """Backward-compatible alias of import_feeder for .xlsx feeders."""
    return import_feeder(xlsx_path, out_dss)


# ---- data overlay -----------------------------------------------------------
def apply_ratings_excel(feeder: Feeder, path: str) -> dict:
    """Overlay conductor current ratings from a workbook's 'Ratings' sheet onto an
    already-loaded feeder (updates each line's normamps/emergamps). Returns
    {'updated': [...], 'missing': [...]}. Makes N-1 overload checks meaningful on
    feeders whose .dss carried only default ratings."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    sheets = {n.lower(): wb[n] for n in wb.sheetnames}
    if "ratings" not in sheets:
        raise ValueError("workbook has no 'Ratings' sheet (need line, normamps)")
    existing = {n.lower() for n in feeder.elements().get("Lines", [])}
    updated, missing = [], []
    for r in _sheet_rows(sheets["ratings"]):
        ln = _str(r.get("line"))
        if not ln:
            continue
        norm = _num(r.get("normamps"))
        emerg = _num(r.get("emergamps"), norm * 1.25)
        if ln.lower() in existing and norm > 0:
            ok, _ = feeder.edit(f"Line.{ln} normamps={norm} emergamps={emerg}")
            (updated if ok else missing).append(ln)
        else:
            missing.append(ln)
    return {"updated": updated, "missing": missing}


# ---- template ---------------------------------------------------------------
def write_excel_template(path: str) -> str:
    """Write a small, valid example workbook (a 3-bus feeder) that documents the
    schema and doubles as a starting point. Returns the path."""
    import openpyxl
    wb = openpyxl.Workbook()
    src = wb.active; src.title = "Source"
    src.append(["bus", "kv", "pu", "mvasc3", "mvasc1", "x1r1", "x0r0"])
    src.append(["src", 11.0, 1.0, 200, 150, 4, 3])

    ln = wb.create_sheet("Lines")
    ln.append(["name", "bus1", "bus2", "phases", "nodes", "length", "units",
               "r1", "x1", "r0", "x0", "c1", "c0", "normamps", "emergamps"])
    ln.append(["l1", "src", "b1", 3, "1.2.3", 1.0, "km", 0.164, 0.112, 0.46, 0.46, 0, 0, 300, 375])
    ln.append(["l2", "b1", "b2", 3, "1.2.3", 0.8, "km", 0.164, 0.112, 0.46, 0.46, 0, 0, 300, 375])

    ld = wb.create_sheet("Loads")
    ld.append(["name", "bus", "phases", "nodes", "kv", "kw", "kvar", "conn", "model"])
    ld.append(["load_b1", "b1", 3, "1.2.3", 11.0, 400, 150, "wye", 1])
    ld.append(["load_b2", "b2", 3, "1.2.3", 11.0, 600, 250, "wye", 1])

    bu = wb.create_sheet("Buses")
    bu.append(["name", "x", "y", "kv"])
    for nm, x, y in [("src", 0, 0), ("b1", 100, 0), ("b2", 200, 0)]:
        bu.append([nm, x, y, 11.0])

    rt = wb.create_sheet("Ratings")
    rt.append(["line", "normamps", "emergamps"])
    rt.append(["l1", 300, 375]); rt.append(["l2", 300, 375])

    # Transformers sheet: headers only (this sample feeder has no transformer, so
    # the source sits at the feeder head). Add a row to model a substation
    # transformer; the LV side's base kV then propagates to downstream loads.
    tx = wb.create_sheet("Transformers")
    tx.append(["name", "hv_bus", "lv_bus", "phases", "nodes", "kv_hv", "kv_lv",
               "kva", "xhl_pct", "loadloss_pct", "conn_hv", "conn_lv"])

    # Regulators sheet: headers only. Add a row to insert a line voltage regulator
    # (a 1:1 transformer with tap control holding `vreg` volts on the 120 V base).
    rg = wb.create_sheet("Regulators")
    rg.append(["name", "bus1", "bus2", "phases", "nodes", "kv", "kva",
               "vreg", "band", "ptratio", "conn"])

    # DER sheet: headers only. Add a row to place PV / distributed generation.
    # control is blank (fixed pf) or voltvar / voltwatt / vv_vw (smart inverter).
    de = wb.create_sheet("DER")
    de.append(["name", "bus", "kw", "pf", "phases", "nodes", "control"])

    # Conductors + Geometry: headers only. Define a conductor (WireData) and a
    # tower/pole arrangement (LineGeometry), then set a Lines row's `geometry`
    # column to that geometry name — OpenDSS computes the impedance from it.
    co = wb.create_sheet("Conductors")
    co.append(["name", "gmr", "gmr_units", "rac", "rac_units", "diam", "diam_units", "normamps"])
    ge = wb.create_sheet("Geometry")
    ge.append(["name", "conductor", "phase", "x", "height", "units"])

    # Profiles sheet (headers only): daily QSTS shapes. One row per time step;
    # type='load' rows (in order) form the load multiplier curve, type='pv' rows
    # the PV-irradiance curve. step_h sets the step length (default 24h / n steps).
    pr = wb.create_sheet("Profiles")
    pr.append(["type", "value", "step_h"])

    wb.save(path)
    return path

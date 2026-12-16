"""IEC 60909 short-circuit adapter (Path 1).

OpenDSS is the canonical model and does the power flow; pandapower performs the
IEC 60909 short-circuit calculation. This module translates the OpenDSS
three-phase backbone into a pandapower network, runs IEC 60909, and provides a
cross-engine equivalence check (FR-1.8).

Equivalence is tested on IMPEDANCE INCREMENTS between buses, which are free of
the IEC voltage factor c (pandapower applies c=1.1 for MV; OpenDSS does not), so
the check is convention-independent and tests faithful translation directly.
"""
from __future__ import annotations
import math
import opendssdirect as dss
import pandapower as pp
import pandapower.shortcircuit as sc

SQRT3 = math.sqrt(3.0)


# ----------------------------------------------------------------- OpenDSS side
def solve_faultstudy() -> None:
    """Populate OpenDSS's short-circuit (Thevenin) impedances at every bus.

    IEC 60909's equivalent-voltage-source method neglects non-rotating loads and
    shunt capacitors for the maximum short-circuit; disable them so the OpenDSS
    fault study is standard-compliant and directly comparable to pandapower
    (which already neglects them). Verified: with both off, the OpenDSS Thevenin
    increment across a line equals the line's own Z1 exactly (see
    VERIFICATION_seq_vs_phase.md).
    """
    i = dss.Loads.First()
    while i:
        dss.Text.Command(f"Load.{dss.Loads.Name()}.enabled=no")
        i = dss.Loads.Next()
    i = dss.Capacitors.First()
    while i:
        dss.Text.Command(f"Capacitor.{dss.Capacitors.Name()}.enabled=no")
        i = dss.Capacitors.Next()
    dss.Text.Command("Set mode=faultstudy")
    dss.Solution.Solve()


def zsc1(bus: str) -> complex:
    dss.Circuit.SetActiveBus(bus)
    r, x = dss.Bus.Zsc1()
    return complex(r, x)


def zsc0(bus: str) -> complex:
    dss.Circuit.SetActiveBus(bus)
    r, x = dss.Bus.Zsc0()
    return complex(r, x)


def bus_kv_ll(bus: str) -> float:
    dss.Circuit.SetActiveBus(bus)
    return dss.Bus.kVBase() * SQRT3        # kVBase is line-to-neutral


def source_bus() -> str:
    dss.Circuit.SetActiveElement("Vsource.source")
    names = dss.CktElement.BusNames()
    return names[0].split(".")[0].lower()


def _line_z1_ohms() -> complex:
    """Positive-sequence impedance of the ACTIVE line, in total ohms.

    For matrix-defined (untransposed) linecodes OpenDSS's Lines.R1()/X1() are
    unreliable, so derive Z1 = Zs - Zm from the phase impedance matrix
    (Zs = mean diagonal, Zm = mean off-diagonal). Falls back to R1/X1 when no
    matrix is available.
    """
    n = dss.Lines.Phases()
    length = dss.Lines.Length()
    rm = dss.Lines.RMatrix()
    xm = dss.Lines.XMatrix()
    if rm and len(rm) >= n * n and n >= 1:
        diag = [complex(rm[k * n + k], xm[k * n + k]) for k in range(n)]
        off = [complex(rm[k * n + j], xm[k * n + j])
               for k in range(n) for j in range(n) if k != j]
        zs = sum(diag) / len(diag)
        zm = sum(off) / len(off) if off else 0
        return (zs - zm) * length
    return complex(dss.Lines.R1() * length, dss.Lines.X1() * length)


def _line_z0_ohms() -> complex:
    """Zero-sequence impedance of the ACTIVE line, total ohms: Z0 = Zs + 2*Zm
    from the phase matrix (verified exact vs the OpenDSS Zsc0 increment)."""
    n = dss.Lines.Phases()
    length = dss.Lines.Length()
    rm = dss.Lines.RMatrix()
    xm = dss.Lines.XMatrix()
    if rm and len(rm) >= n * n and n >= 1:
        diag = [complex(rm[k * n + k], xm[k * n + k]) for k in range(n)]
        off = [complex(rm[k * n + j], xm[k * n + j])
               for k in range(n) for j in range(n) if k != j]
        zs = sum(diag) / len(diag)
        zm = sum(off) / len(off) if off else 0
        return (zs + 2 * zm) * length
    return complex(dss.Lines.R0() * length, dss.Lines.X0() * length)


# ----------------------------------------------------------------- translation
def build_pandapower(loaded_feeder=None):
    """Translate the OpenDSS 3-phase backbone into a pandapower net.

    Returns (net, bus_map, coverage). Only 3-phase lines and 2-winding
    transformers are mapped; 1-/2-phase laterals are recorded as unmapped.
    Requires the OpenDSS circuit to be loaded and power-flow solved first.
    """
    solve_faultstudy()
    net = pp.create_empty_network()
    bus_map = {}
    for b in dss.Circuit.AllBusNames():
        bus_map[b.lower()] = pp.create_bus(net, vn_kv=bus_kv_ll(b), name=b.lower())

    # upstream source equivalent, derived from OpenDSS's own Thevenin at the source bus
    src = source_bus()
    zs = zsc1(src)
    z0 = zsc0(src)
    vn = bus_kv_ll(src)
    s_sc = vn * vn / abs(zs) if abs(zs) > 0 else 1e6
    rx = (zs.real / zs.imag) if zs.imag else 0.1
    # zero-sequence ratios for the 1ph (SLG) fault path
    x0x = (z0.imag / zs.imag) if zs.imag else 1.0
    r0x0 = (z0.real / z0.imag) if z0.imag else 0.1
    pp.create_ext_grid(net, bus_map[src], s_sc_max_mva=s_sc, rx_max=rx,
                       x0x_max=x0x, r0x0_max=r0x0)

    coverage = {"buses": len(bus_map), "lines_3ph": 0, "lines_1_2ph": 0,
                "transformers": 0, "unmapped": []}

    # 3-phase lines
    i = dss.Lines.First()
    while i:
        ph = dss.Lines.Phases()
        b1 = dss.Lines.Bus1().split(".")[0].lower()
        b2 = dss.Lines.Bus2().split(".")[0].lower()
        if ph == 3 and b1 in bus_map and b2 in bus_map:
            z1 = _line_z1_ohms()          # positive sequence (matrix-correct)
            z0 = _line_z0_ohms()          # zero sequence, for SLG faults
            pp.create_line_from_parameters(
                net, bus_map[b1], bus_map[b2], length_km=1.0,
                r_ohm_per_km=max(z1.real, 1e-6), x_ohm_per_km=max(z1.imag, 1e-6),
                c_nf_per_km=0.0,
                r0_ohm_per_km=max(z0.real, 1e-6), x0_ohm_per_km=max(z0.imag, 1e-6),
                c0_nf_per_km=0.0, max_i_ka=1.0, name=dss.Lines.Name())
            coverage["lines_3ph"] += 1
        else:
            coverage["lines_1_2ph"] += 1
            coverage["unmapped"].append(f"line {dss.Lines.Name()} ({ph}ph)")
        i = dss.Lines.Next()

    # Transformers: genuine 3-phase 2-winding -> pp trafo (true impedance);
    # single-phase / same-kV regulators -> one near-ideal jumper per bus pair.
    reg_pairs = set()
    i = dss.Transformers.First()
    while i:
        name = dss.Transformers.Name()
        dss.Circuit.SetActiveElement("Transformer." + name)
        nph = dss.CktElement.NumPhases()
        buses = [b.split(".")[0].lower() for b in dss.CktElement.BusNames()]
        if dss.Transformers.NumWindings() == 2 and buses[0] in bus_map and buses[1] in bus_map:
            dss.Transformers.Wdg(1); kv_hv = dss.Transformers.kV(); sn = dss.Transformers.kVA() / 1000.0; r1 = dss.Transformers.R(); d1 = dss.Transformers.IsDelta()
            dss.Transformers.Wdg(2); kv_lv = dss.Transformers.kV(); r2 = dss.Transformers.R(); d2 = dss.Transformers.IsDelta()
            xhl = dss.Transformers.Xhl()                    # % reactance (true value)
            if nph == 3 and abs(kv_hv - kv_lv) > 1e-6:
                vkr = max(r1 + r2, 1e-4)                    # total series %R
                vk = max((vkr ** 2 + xhl ** 2) ** 0.5, vkr + 1e-4)   # magnitude, >= vkr
                if kv_hv >= kv_lv:
                    hv, lv, hv_d, lv_d = buses[0], buses[1], d1, d2
                else:
                    hv, lv, hv_d, lv_d = buses[1], buses[0], d2, d1
                # vector group from winding connections (wye assumed grounded, the
                # IEEE-13 convention); sets the zero-sequence path for SLG faults
                vg = {(True, False): "Dyn", (False, False): "YNyn",
                      (False, True): "YNd", (True, True): "Dd"}[(hv_d, lv_d)]
                try:
                    pp.create_transformer_from_parameters(
                        net, bus_map[hv], bus_map[lv], sn_mva=max(sn, 1e-3),
                        vn_hv_kv=max(kv_hv, kv_lv), vn_lv_kv=min(kv_hv, kv_lv),
                        vk_percent=vk, vkr_percent=vkr, pfe_kw=0.0, i0_percent=0.0,
                        vector_group=vg, vk0_percent=vk, vkr0_percent=vkr,
                        mag0_percent=1e8, mag0_rx=0.0, si0_hv_partial=0.9,
                        name=name)
                    coverage["transformers"] += 1
                except Exception as e:  # noqa
                    coverage["unmapped"].append(f"xfmr {name} ({type(e).__name__})")
            else:
                # single-phase or same-kV regulator: near-ideal pass-through
                reg_pairs.add(tuple(sorted((buses[0], buses[1]))))
        else:
            coverage["unmapped"].append(f"xfmr {name} (windings/bus)")
        i = dss.Transformers.Next()

    for a, b in reg_pairs:
        pp.create_line_from_parameters(
            net, bus_map[a], bus_map[b], length_km=1.0,
            r_ohm_per_km=1e-4, x_ohm_per_km=1e-4, c_nf_per_km=0.0,
            r0_ohm_per_km=1e-4, x0_ohm_per_km=1e-4, c0_nf_per_km=0.0,
            max_i_ka=10.0, name=f"reg_{a}_{b}")
        coverage["regulators_as_jumper"] = coverage.get("regulators_as_jumper", 0) + 1

    return net, bus_map, coverage


def calc_iec60909(net, fault="3ph", case="max"):
    sc.calc_sc(net, fault=fault, case=case)
    return net.res_bus_sc


def opendss_slg_ka(bus):
    """Phase-domain single-line-to-ground fault current per faulted phase (kA),
    from the full phase Thevenin matrix: I = Vln / Z[ph,ph]. This is the exact
    phase-domain reference against which the decoupled-sequence IEC 60909 SLG is
    compared; validated against OpenDSS's own explicit fault."""
    import numpy as np
    dss.Circuit.SetActiveBus(bus)
    zf = dss.Bus.ZscMatrix()
    Z = np.array([[complex(zf[2 * (i * 3 + j)], zf[2 * (i * 3 + j) + 1])
                   for j in range(3)] for i in range(3)])
    vln = bus_kv_ll(bus) / SQRT3
    return [abs(vln / Z[i, i]) for i in range(3)]


# ----------------------------------------------------------------- equivalence
def pp_zthev(net, bus_idx) -> complex:
    row = net.res_bus_sc.loc[bus_idx]
    return complex(row["rk_ohm"], row["xk_ohm"])


def line_impedance_equivalence(net, bus_map):
    """For each mapped 3-phase line, compare the OpenDSS vs pandapower Thevenin
    impedance INCREMENT across it (= the line impedance, c-factor-free).

    Returns list of per-line dicts and the worst relative error.
    """
    solve_faultstudy()
    results = []
    worst = 0.0
    for _, line in net.line.iterrows():
        b1 = net.bus.loc[line.from_bus, "name"]
        b2 = net.bus.loc[line.to_bus, "name"]
        inc_dss = zsc1(b2) - zsc1(b1)
        inc_pp = pp_zthev(net, line.to_bus) - pp_zthev(net, line.from_bus)
        mag = abs(inc_dss)
        near_zero = mag < 1e-3          # switches / jumpers: ~0 impedance
        rel = abs(inc_dss - inc_pp) / mag if not near_zero else 0.0
        if not near_zero:
            worst = max(worst, rel)
        results.append({"line": line["name"], "from": b1, "to": b2,
                        "dZ_opendss": inc_dss, "dZ_pandapower": inc_pp,
                        "rel_error": rel, "near_zero": near_zero})
    return results, worst


def source_c_ratio(net, bus_map) -> float:
    """pandapower Thevenin / OpenDSS Zsc1 at the source bus ~= IEC c-factor."""
    solve_faultstudy()
    src = source_bus()
    z_dss = zsc1(src)
    z_pp = pp_zthev(net, bus_map[src])
    return abs(z_pp) / abs(z_dss) if abs(z_dss) > 0 else float("nan")


# ---- GUI-facing convenience --------------------------------------------------
PHASE_LABEL = {1: "a", 2: "b", 3: "c"}


def _fault_specs(nodes):
    """Applicable fault types for a bus with the given phase nodes.
    Returns list of (label, nph, bus1_suffix, bus2_suffix)."""
    ph = [p for p in nodes if p in (1, 2, 3)]
    L = PHASE_LABEL
    specs = []
    if set(ph) >= {1, 2, 3}:
        specs.append(("3-phase", 3, "1.2.3", "0.0.0"))
    for p in ph:                                   # single-line-to-ground
        specs.append((f"SLG-{L[p]}", 1, f"{p}", "0"))
    for i in range(len(ph)):                        # LL and DLG per phase pair
        for j in range(i + 1, len(ph)):
            p, q = ph[i], ph[j]
            specs.append((f"LL-{L[p]}{L[q]}", 1, f"{p}", f"{q}"))
            specs.append((f"DLG-{L[p]}{L[q]}", 2, f"{p}.{q}", "0.0"))
    return specs


def phase_domain_faults(master_path: str, bus: str, edits=()) -> list:
    """Phase-frame fault currents at `bus` for every applicable fault type, via
    OpenDSS explicit faults with loads and shunt capacitors neglected (IEC 60909
    convention). Works for any phasing, including single-phase laterals.
    Any `edits` (OpenDSS Edit commands) are re-applied after each reload so the
    fault study reflects the edited model.

    Returns list of dicts: {'type', 'phases', 'ka'}. This is OpenDSS's own
    phase-domain fault calculation (the reference the sequence adapter is checked
    against), so it is exact by construction.
    """
    def _fresh():
        dss.Text.Command("Clear")
        dss.Text.Command(f'Redirect "{master_path}"')
        for c in edits:
            dss.Text.Command(c)

    _fresh()
    dss.Circuit.SetActiveBus(bus)
    nodes = list(dss.Bus.Nodes())
    results = []
    for label, nph, b1, b2 in _fault_specs(nodes):
        _fresh()
        i = dss.Loads.First()
        while i:
            dss.Text.Command(f"Load.{dss.Loads.Name()}.enabled=no"); i = dss.Loads.Next()
        i = dss.Capacitors.First()
        while i:
            dss.Text.Command(f"Capacitor.{dss.Capacitors.Name()}.enabled=no"); i = dss.Capacitors.Next()
        dss.Text.Command(f"New Fault.pf phases={nph} bus1={bus}.{b1} bus2={bus}.{b2} r=0.0001")
        dss.Text.Command("Set mode=snap")
        dss.Solution.Solve()
        dss.Circuit.SetActiveElement("Fault.pf")
        cur = dss.CktElement.CurrentsMagAng()
        ka = max(cur[0:2 * nph:2]) / 1000.0 if cur else float("nan")
        results.append({"type": label, "phases": b1.replace(".", ""), "ka": ka})
    return results


def fault_study(bus: str, master_path: str = None, edits=()) -> dict:
    """Run 3-phase and SLG IEC 60909 faults at `bus` on the loaded circuit.

    Returns {'ok':bool, 'bus':str, 'i3ph_ka':float, 'islg_ka':float, 'note':str}.
    Uses the validated adapter; the caller should reload+solve the feeder
    afterwards to restore the power-flow display state (this routine switches
    OpenDSS into fault-study mode and neglects loads/caps per IEC 60909). If
    `master_path` is given the circuit is reloaded and `edits` re-applied first,
    so the IEC 60909 result reflects the edited model.
    """
    try:
        if master_path:
            dss.Text.Command("Clear")
            dss.Text.Command(f'Redirect "{master_path}"')
            for c in edits:
                dss.Text.Command(c)
            dss.Solution.Solve()
        net, bus_map, cov = build_pandapower()
        if bus not in bus_map:
            return {"ok": False, "bus": bus,
                    "note": "bus not in 3-phase backbone (single-phase lateral?)"}
        r3 = calc_iec60909(net, fault="3ph")
        i3 = float(r3.loc[bus_map[bus], "ikss_ka"])
        try:
            r1 = calc_iec60909(net, fault="1ph")
            i1 = float(r1.loc[bus_map[bus], "ikss_ka"])
        except Exception:
            i1 = float("nan")
        return {"ok": True, "bus": bus, "i3ph_ka": i3, "islg_ka": i1,
                "note": "IEC 60909 (c=1.1 MV); loads/caps neglected per standard"}
    except Exception as e:  # noqa
        return {"ok": False, "bus": bus, "note": f"{type(e).__name__}: {e}"}

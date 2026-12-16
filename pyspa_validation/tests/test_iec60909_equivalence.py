"""Validated core: IEC 60909 cross-engine equivalence on a controlled network.

A radial source -> line -> line network whose impedances we set explicitly, so
both engines can be checked against known values and each other. This is the
asserted validation; the IEEE-13 run (see demo_iec60909_ieee13.py) is an
indicative coverage demonstration, not asserted.
"""
import math
import opendssdirect as dss
import pandapower.shortcircuit as sc
from pyspa_val import iec60909 as adp
from pyspa_val import tolerances as tol

SQRT3 = math.sqrt(3.0)


def _build_controlled():
    dss.Text.Command("Clear")
    dss.Text.Command("New Circuit.ctl bus1=src basekv=12.47 pu=1.0 phases=3 "
                     "MVAsc3=500 x1r1=10")
    dss.Text.Command("New Line.l1 bus1=src bus2=m phases=3 r1=0.30 x1=0.60 length=1")
    dss.Text.Command("New Line.l2 bus1=m bus2=end phases=3 r1=0.50 x1=0.80 length=1")
    dss.Text.Command("Set voltagebases=[12.47]")
    dss.Text.Command("CalcVoltageBases")
    dss.Solution.Solve()


def test_line_impedance_increments_agree():
    """FR-1.8: the line impedances OpenDSS holds and pandapower receives match."""
    _build_controlled()
    net, bus_map, cov = adp.build_pandapower()
    adp.calc_iec60909(net)
    results, worst = adp.line_impedance_equivalence(net, bus_map)
    assert cov["lines_3ph"] == 2
    assert worst < 0.01, f"worst line-impedance mismatch {worst:.3%}\n{results}"
    # and the increments equal the impedances we set (0.3+0.6j, 0.5+0.8j)
    by_name = {r["line"]: r for r in results}
    assert abs(by_name["l1"]["dZ_opendss"] - complex(0.3, 0.6)) < 1e-3
    assert abs(by_name["l2"]["dZ_opendss"] - complex(0.5, 0.8)) < 1e-3


def test_source_bus_fault_current_matches():
    """At the source bus the IEC c-factor cancels, so both engines must agree."""
    _build_controlled()
    net, bus_map, _ = adp.build_pandapower()
    res = adp.calc_iec60909(net)
    src = adp.source_bus()
    ikss_pp = res.loc[bus_map[src], "ikss_ka"]
    # OpenDSS: I = Vn_LN / |Zsc1|  (per phase), == Ssc/(sqrt3*Vn_LL)
    adp.solve_faultstudy()
    z = abs(adp.zsc1(src))
    vn_ll = adp.bus_kv_ll(src)
    ikss_dss = (vn_ll / SQRT3) / z            # kA (kV/ohm)
    rel = abs(ikss_pp - ikss_dss) / ikss_dss
    assert rel < tol.FAULT_REL, f"source ikss pp={ikss_pp:.3f} dss={ikss_dss:.3f} ({rel:.2%})"


def test_source_c_factor_is_iec_value():
    """Documents the convention: pandapower's source term is c=1.1 x OpenDSS's."""
    _build_controlled()
    net, bus_map, _ = adp.build_pandapower()
    adp.calc_iec60909(net)
    c = adp.source_c_ratio(net, bus_map)
    assert abs(c - 1.1) < 0.02, f"source c-ratio {c:.3f} (expected ~1.1 for MV)"


def test_fault_current_decreases_downstream():
    """Physical sanity: fault level drops with distance from the source."""
    _build_controlled()
    net, bus_map, _ = adp.build_pandapower()
    res = adp.calc_iec60909(net)
    i_src = res.loc[bus_map["src"], "ikss_ka"]
    i_mid = res.loc[bus_map["m"], "ikss_ka"]
    i_end = res.loc[bus_map["end"], "ikss_ka"]
    assert i_src > i_mid > i_end, (i_src, i_mid, i_end)


def _build_with_transformer():
    dss.Text.Command("Clear")
    dss.Text.Command("New Circuit.tx bus1=hv basekv=12.47 pu=1.0 phases=3 "
                     "MVAsc3=500 x1r1=10")
    dss.Text.Command("New Transformer.t1 phases=3 windings=2 xhl=6")
    dss.Text.Command("~ wdg=1 bus=hv conn=wye kv=12.47 kva=5000 %r=0.5")
    dss.Text.Command("~ wdg=2 bus=lv conn=wye kv=4.16  kva=5000 %r=0.5")
    dss.Text.Command("Set voltagebases=[12.47,4.16]")
    dss.Text.Command("CalcVoltageBases")
    dss.Solution.Solve()


def test_transformer_fault_agreement():
    """A correctly-translated transformer makes the two engines agree at the LV
    bus (within the IEC c-factor). This would fail if transformer %Z were
    mis-read (e.g. the earlier over-floor bug)."""
    _build_with_transformer()
    net, bus_map, cov = adp.build_pandapower()
    res = adp.calc_iec60909(net)
    assert cov["transformers"] == 1
    adp.solve_faultstudy()
    isc_dss = (adp.bus_kv_ll("lv") / SQRT3) / abs(adp.zsc1("lv"))   # OpenDSS, c=1.0
    ik_pp = res.loc[bus_map["lv"], "ikss_ka"]                        # pandapower, c=1.1
    ratio = ik_pp / isc_dss
    assert 1.0 < ratio < 1.2, f"LV fault ratio {ratio:.3f} -> transformer %Z mis-translated"


# -------- single-line-to-ground (SLG) faults, zero sequence --------
def _build_grounded(untransposed=True):
    if untransposed:
        rm = "(0.10|0.04 0.13|0.03 0.05 0.16)"; xm = "(0.30|0.10 0.34|0.08 0.12 0.38)"
    else:  # transposed: equal diagonals, equal off-diagonals
        rm = "(0.13|0.05 0.13|0.05 0.05 0.13)"; xm = "(0.34|0.12 0.34|0.12 0.12 0.34)"
    dss.Text.Command("Clear")
    dss.Text.Command("New Circuit.g bus1=s basekv=12.47 pu=1.0 phases=3 "
                     "MVAsc3=500 MVAsc1=400 x1r1=10 x0r0=4")
    dss.Text.Command(f"New Linecode.lc nphases=3 units=none rmatrix={rm} "
                     f"xmatrix={xm} cmatrix=(0|0 0|0 0 0)")
    dss.Text.Command("New Line.l bus1=s bus2=b phases=3 linecode=lc length=1")
    dss.Text.Command("Set voltagebases=[12.47]")
    dss.Text.Command("CalcVoltageBases")
    dss.Solution.Solve()


def test_slg_zero_sequence_translation():
    """pandapower's SLG at the source (where the c-factor cancels) must match the
    decoupled-sequence result from OpenDSS's own Zsc0/Zsc1 -> the zero-sequence
    network was translated faithfully."""
    _build_grounded()
    net, bus_map, _ = adp.build_pandapower()
    res = adp.calc_iec60909(net, fault="1ph")
    adp.solve_faultstudy()
    z1 = adp.zsc1("s"); z0 = adp.zsc0("s")
    vln = adp.bus_kv_ll("s") / SQRT3
    slg_ref = 3 * vln / abs(2 * z1 + z0)          # decoupled sequence, c=1.0
    ik_pp = res.loc[bus_map["s"], "ikss_ka"]
    assert abs(ik_pp - slg_ref) / slg_ref < 0.02, f"SLG pp={ik_pp:.3f} ref={slg_ref:.3f}"


def test_slg_lands_within_phase_domain_spread():
    """The single IEC 60909 SLG value should sit within the per-phase spread the
    phase-domain gives for an untransposed line (with c-factor headroom)."""
    _build_grounded(untransposed=True)
    net, bus_map, _ = adp.build_pandapower()
    res = adp.calc_iec60909(net, fault="1ph")
    adp.solve_faultstudy()
    ik_pp = res.loc[bus_map["b"], "ikss_ka"]
    per_phase = adp.opendss_slg_ka("b")           # phase-domain, per faulted phase
    assert min(per_phase) * 0.98 <= ik_pp <= max(per_phase) * 1.15, (ik_pp, per_phase)


def test_slg_untransposition_gap_is_real_but_absent_when_transposed():
    """Evidence for FR-5.6: unsymmetrical (SLG) faults DO see untransposition
    (decoupled-sequence differs from phase-domain), unlike the 3-phase fault.
    Transposed -> ~0; untransposed -> non-zero."""
    import numpy as np
    a = np.exp(2j * np.pi / 3); A = np.array([[1, 1, 1], [1, a**2, a], [1, a, a**2]])
    Ai = np.linalg.inv(A)

    def slg_gap():
        dss.Circuit.SetActiveBus("b"); zf = dss.Bus.ZscMatrix()
        Z = np.array([[complex(zf[2*(i*3+j)], zf[2*(i*3+j)+1]) for j in range(3)]
                      for i in range(3)])
        Z012 = Ai @ Z @ A; seq = Z012[0, 0] + Z012[1, 1] + Z012[2, 2]
        return max(abs(seq / (3 * Z[i, i]) - 1) for i in range(3))

    _build_grounded(untransposed=False); adp.solve_faultstudy(); g_t = slg_gap()
    _build_grounded(untransposed=True);  adp.solve_faultstudy(); g_u = slg_gap()
    assert g_t < 0.005, f"transposed line should show ~0 SLG gap, got {g_t:.2%}"
    assert g_u > 0.02, f"untransposed line should show a real SLG gap, got {g_u:.2%}"


def test_slg_ieee13_matches_phase_domain():
    """Full IEEE-13 SLG (through the delta-wye substation transformer) agrees with
    the phase-domain reference at the IEC c-factor once the zero-sequence
    magnetizing branch is neglected (mag0 large, per IEC 60909). Would fail with
    the earlier mag0_percent=100 (which shorted the zero sequence, ~35% high)."""
    import os
    from pyspa_val.feeder import Feeder
    master = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "feeders", "13Bus", "IEEE13Nodeckt.dss")
    Feeder().load(master).solve()
    net, bus_map, _ = adp.build_pandapower()
    res1 = adp.calc_iec60909(net, fault="1ph")
    adp.solve_faultstudy()
    for name in ["632", "671", "680", "675"]:
        ref = sum(adp.opendss_slg_ka(name)) / 3          # phase-domain (c=1)
        ik = res1.loc[bus_map[name], "ikss_ka"]           # pandapower (c=1.1)
        assert 1.05 < ik / ref < 1.15, f"{name}: SLG ratio {ik/ref:.3f} (expect ~c=1.1)"

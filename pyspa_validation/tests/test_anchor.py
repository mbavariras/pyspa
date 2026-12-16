"""Tier 1 - independent correctness anchors (no external reference needed).

A perfectly balanced, symmetric 3-phase network must produce equal per-phase
voltages 120 deg apart, and must conserve power. These catch real bugs (an
unbalanced-handling error breaks symmetry; a modelling error breaks power
balance) without depending on any published values.
"""
import math
import opendssdirect as dss
from pyspa_val import tolerances as tol


def _build_symmetric_balanced():
    dss.Text.Command("Clear")
    dss.Text.Command("New Circuit.anchor bus1=src basekv=12.47 pu=1.0 phases=3 "
                     "MVAsc3=1e6 MVAsc1=1e6")   # stiff (near-ideal) source
    # symmetric line built from sequence impedances -> internally balanced
    dss.Text.Command("New Line.l1 bus1=src bus2=b2 phases=3 "
                     "r1=0.3 x1=0.6 r0=0.5 x0=1.5 length=1")
    dss.Text.Command("New Load.ld bus1=b2 phases=3 conn=wye model=1 "
                     "kv=12.47 kw=1200 kvar=400")
    dss.Text.Command("Set voltagebases=[12.47]")
    dss.Text.Command("CalcVoltageBases")
    dss.Text.Command("Set ControlMode=Static")
    dss.Solution.Solve()
    assert dss.Solution.Converged()


def test_balanced_network_is_phase_symmetric():
    _build_symmetric_balanced()
    dss.Circuit.SetActiveBus("b2")
    vmag = dss.Bus.VMagAngle()[0::2]          # magnitudes (V), phases a,b,c
    ang = dss.Bus.VMagAngle()[1::2]           # angles (deg)
    assert len(vmag) == 3
    # magnitudes equal
    spread = (max(vmag) - min(vmag)) / max(vmag)
    assert spread < tol.SYMMETRY_ABS, f"phase magnitude spread {spread:.2e}"
    # angles ~120 deg apart
    diffs = sorted((a - ang[0]) % 360 for a in ang)
    assert abs(diffs[1] - 120) < 0.05 and abs(diffs[2] - 240) < 0.05, diffs


def test_power_balance_holds():
    _build_symmetric_balanced()
    src = -dss.Circuit.TotalPower()[0]        # kW supplied
    loss = dss.Circuit.Losses()[0] / 1000.0
    load = 1200.0
    err = abs(src - (load + loss)) / abs(src)
    assert err < tol.POWER_BALANCE_REL, f"power balance error {err:.3%}"


def test_perunit_reference_bus_near_nominal():
    """Source bus is held at 1.0 pu by construction."""
    _build_symmetric_balanced()
    dss.Circuit.SetActiveBus("src")
    vpu = [v for v in dss.Bus.puVmagAngle()[0::2]]
    assert all(abs(v - 1.0) < 5e-4 for v in vpu), vpu

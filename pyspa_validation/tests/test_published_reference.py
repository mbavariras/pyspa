"""Tier 3 (strict) — cross-check against the published IEEE-13 solution.

Validates that the tool reproduces the authoritative published node voltages,
not just its own regression snapshot. Provenance and the transcription caveat
are in references/published/IEEE13Nodeckt.json.

Two checks, because the published solution is defined at specific regulator taps:
  1. At the published taps (10/8/11), our power-flow solution must match the
     published voltages to <0.5% — this validates the engine against published.
  2. Free-running, the model's regulator control settles at taps that must be
     within a step or two of the published ones — this catches gross regulator
     errors while documenting that this .dss model settles at 9/6/9 (a ~1.3%
     systematic offset from the published 10/8/11).
"""
import json
import os
import opendssdirect as dss
import pytest
from pyspa_val.feeder import Feeder
from pyspa_val import tolerances as tol

MASTER = os.path.join(tol.FEEDERS_DIR, "13Bus", "IEEE13Nodeckt.dss")
PUB_PATH = os.path.join(tol.REF_DIR, "published", "IEEE13Nodeckt.json")
STEP = 0.00625          # 5/8% regulator step


def _published():
    if not os.path.exists(PUB_PATH):
        pytest.skip("no published reference file")
    with open(PUB_PATH) as fh:
        return json.load(fh)


def _solve_with_taps(taps):
    """Load IEEE-13, force the given regulator tap positions, solve."""
    dss.Text.Command("Clear")
    dss.Text.Command(f'Redirect "{MASTER}"')
    for reg, pos in taps.items():
        dss.Text.Command(f"RegControl.{reg}.maxtapchange=0")
        dss.Text.Command(f"Transformer.{reg}.wdg=2 tap={1 + pos * STEP}")
    dss.Text.Command("Set controlmode=off")
    dss.Solution.Solve()
    out = {}
    for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
        b, ph = n.split(".")
        out.setdefault(b.lower(), {})[ph] = v
    return out


def test_matches_published_voltages_at_published_taps():
    pub = _published()
    taps = pub["provenance"]["regulator_taps_published"]
    got = _solve_with_taps(taps)
    worst, where = 0.0, None
    for bus, phs in pub["voltages_pu"].items():
        for ph, vref in phs.items():
            vgot = got.get(bus, {}).get(ph)
            assert vgot is not None, f"missing {bus}.{ph}"
            d = abs(vgot - vref) / vref
            if d > worst:
                worst, where = d, f"{bus}.{ph}"
    assert worst < 0.005, f"worst deviation {worst:.2%} at {where} (published cross-check)"


def test_regulator_taps_close_to_published():
    """Free-running control should land within 2 steps of the published taps."""
    pub = _published()
    ref = pub["provenance"]["regulator_taps_published"]
    f = Feeder().load(MASTER); f.solve()
    taps = f.regulator_taps()
    for reg, pos in ref.items():
        assert abs(taps.get(reg, 0) - pos) <= 2, \
            f"{reg} tap {taps.get(reg)} vs published {pos} (>2 steps off)"

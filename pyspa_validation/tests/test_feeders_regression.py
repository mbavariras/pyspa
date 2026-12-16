"""Tier 2 - regression against golden snapshots, and Tier 3 - published-behaviour
spot checks for IEEE-13.

Regression pins OpenDSS's per-phase solution within the PRD voltage tolerance so
any change that moves the numbers is flagged. The IEEE-13 spot checks assert
well-established qualitative behaviour (regulator operates; strong unbalance).
"""
import json
import os
import pytest
from pyspa_val.feeder import Feeder
from pyspa_val import tolerances as tol

FEEDERS = tol.discover_feeders()
IDS = [fid for fid, _ in FEEDERS]


def _reference(fid):
    path = os.path.join(tol.REF_DIR, f"{fid}.json")
    if not os.path.exists(path):
        pytest.skip(f"no golden reference for {fid} (run generate_references.py)")
    with open(path) as fh:
        return json.load(fh)


@pytest.mark.parametrize("fid,master", FEEDERS, ids=IDS)
def test_matches_golden_snapshot(fid, master):
    ref = _reference(fid)
    f = Feeder().load(master)
    assert f.solve()
    got = f.bus_voltages_pu()
    worst = 0.0
    worst_where = None
    for bus, phs in ref["voltages_pu"].items():
        for ph, vref in phs.items():
            vgot = got.get(bus, {}).get(int(ph))
            assert vgot is not None, f"{fid}: missing {bus}.{ph}"
            d = abs(vgot - vref)
            if d > worst:
                worst, worst_where = d, f"{bus}.{ph}"
    assert worst < tol.V_PU_ABS, \
        f"{fid}: worst |dV|={worst:.2e} p.u. at {worst_where} exceeds {tol.V_PU_ABS}"


# ---- Tier 3: IEEE-13 published-behaviour spot checks -----------------------
IEEE13 = next((m for fid, m in FEEDERS if "13" in fid), None)


@pytest.mark.skipif(IEEE13 is None, reason="IEEE-13 not present")
def test_ieee13_regulator_operates():
    f = Feeder().load(IEEE13)
    assert f.solve()
    taps = f.regulator_taps()
    assert taps, "IEEE-13 should have voltage regulators"
    assert any(t != 0 for t in taps.values()), f"expected non-zero taps, got {taps}"


@pytest.mark.skipif(IEEE13 is None, reason="IEEE-13 not present")
def test_ieee13_has_strong_unbalance():
    f = Feeder().load(IEEE13)
    assert f.solve()
    # at a loaded 3-phase bus, phases should differ noticeably (IEEE-13 is unbalanced)
    v = f.bus_voltages_pu()
    three_ph = [phs for phs in v.values() if len(phs) == 3]
    spreads = [max(p.values()) - min(p.values()) for p in three_ph]
    assert max(spreads) > 0.02, f"expected >2% phase spread somewhere, got {max(spreads):.3f}"

"""Tier 1 - physical invariants on each discovered feeder (reference-free).

Convergence, voltages within a physical band, and power balance are true of any
correct solution regardless of the published numbers, so they are genuine
correctness checks, not regression.
"""
import pytest
from pyspa_val.feeder import Feeder
from pyspa_val import tolerances as tol

FEEDERS = tol.discover_feeders()
IDS = [fid for fid, _ in FEEDERS]


@pytest.fixture(scope="module", params=FEEDERS, ids=IDS)
def solved(request):
    fid, master = request.param
    f = Feeder().load(master)
    ok = f.solve()
    return fid, f, ok


def test_converges(solved):
    fid, f, ok = solved
    assert ok, f"{fid} did not converge"


def test_voltages_in_physical_band(solved):
    fid, f, ok = solved
    assert ok
    vals = [v for phs in f.bus_voltages_pu().values() for v in phs.values()]
    lo, hi = min(vals), max(vals)
    assert tol.V_BAND[0] <= lo and hi <= tol.V_BAND[1], \
        f"{fid} voltages {lo:.4f}-{hi:.4f} p.u. outside {tol.V_BAND}"


def test_power_balances(solved):
    fid, f, ok = solved
    assert ok
    err = f.power_balance_error()
    assert err < tol.POWER_BALANCE_REL, f"{fid} power balance error {err:.3%}"


def test_no_dead_nodes(solved):
    fid, f, ok = solved
    assert ok
    vals = f.all_voltages_pu()
    assert all(v == v for v in vals), f"{fid} has NaN voltages"      # NaN check
    assert min(vals) > 0.0, f"{fid} has a zero-voltage (unsolved) node"

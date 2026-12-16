"""(Re)generate golden per-phase voltage snapshots for every discovered feeder.

These snapshots pin OpenDSS's solution so future changes that alter results are
caught (regression / Tier 2). OpenDSS is the reference implementation for the
IEEE test feeders; a strict cross-check against the published IEEE PES tables is
a documented follow-up (see README).
"""
from __future__ import annotations
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pyspa_val.feeder import Feeder
from pyspa_val import tolerances as tol


def snapshot(feeder_id: str, master: str) -> dict:
    f = Feeder().load(master)
    if not f.solve():
        raise RuntimeError(f"{feeder_id} did not converge")
    v = f.bus_voltages_pu()
    return {
        "feeder_id": feeder_id,
        "circuit": f.name,
        "n_buses": len(v),
        "regulator_taps": f.regulator_taps(),
        "voltages_pu": {b: {str(ph): round(val, 6) for ph, val in phs.items()}
                        for b, phs in v.items()},
    }


def main():
    os.makedirs(tol.REF_DIR, exist_ok=True)
    feeders = tol.discover_feeders()
    if not feeders:
        print("No feeders found in", tol.FEEDERS_DIR)
        return
    for fid, master in feeders:
        snap = snapshot(fid, master)
        out = os.path.join(tol.REF_DIR, f"{fid}.json")
        with open(out, "w") as fh:
            json.dump(snap, fh, indent=2, sort_keys=True)
        print(f"wrote {out}  ({snap['n_buses']} buses, taps={snap['regulator_taps']})")


if __name__ == "__main__":
    main()

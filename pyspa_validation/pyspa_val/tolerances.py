"""Validation tolerances (PRD v0.9 section 10) and feeder discovery."""
from __future__ import annotations
import os
import glob

# --- PRD section 10 quantified tolerances ---
V_PU_ABS = 1.0e-3        # per-phase voltage magnitude, ~0.1% (0.001 p.u.)
ANGLE_DEG = 0.1          # voltage angle, ~0.1 deg
FLOW_REL = 5.0e-3        # branch flows, ~0.5%
FAULT_REL = 5.0e-2       # fault currents, ~5%

# --- physical-invariant thresholds (independent of any external reference) ---
V_BAND = (0.90, 1.10)    # every energised phase should sit in this band on a healthy feeder
POWER_BALANCE_REL = 1.0e-2   # source == load + losses within 1%
SYMMETRY_ABS = 1.0e-4        # balanced test: |Va|=|Vb|=|Vc| within this

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FEEDERS_DIR = os.path.join(ROOT, "feeders")
REF_DIR = os.path.join(ROOT, "references")


def discover_feeders() -> list:
    """Return (feeder_id, master_dss_path) for every feeder present.

    A feeder is a subfolder of feeders/ containing exactly one master .dss
    (heuristic: the .dss whose name matches the folder or contains 'master'/
    'ckt'/'node'), else the largest .dss.
    """
    found = []
    if not os.path.isdir(FEEDERS_DIR):
        return found
    for name in sorted(os.listdir(FEEDERS_DIR)):
        sub = os.path.join(FEEDERS_DIR, name)
        if not os.path.isdir(sub):
            continue
        dss_files = glob.glob(os.path.join(sub, "*.dss"))
        if not dss_files:
            continue
        master = _pick_master(name, dss_files)
        found.append((name, master))
    return found


def _pick_master(folder: str, dss_files: list) -> str:
    low = folder.lower()
    for f in dss_files:
        b = os.path.basename(f).lower()
        if any(k in b for k in (low, "master", "ckt", "nodeckt")):
            return f
    return max(dss_files, key=os.path.getsize)  # fallback: largest file

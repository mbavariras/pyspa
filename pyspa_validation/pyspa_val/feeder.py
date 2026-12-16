"""OpenDSS-native canonical feeder model (Path 1) with helpers the harness needs.

Kept deliberately thin: the OpenDSS circuit is the model; this exposes solve,
per-phase voltages, and the physical quantities used for invariant checks.
"""
from __future__ import annotations
import opendssdirect as dss


class Feeder:
    def __init__(self) -> None:
        self.path: str | None = None
        self.name: str = ""
        self.converged: bool = False

    def load(self, dss_path: str) -> "Feeder":
        dss.Text.Command("Clear")
        dss.Text.Command(f'Redirect "{dss_path}"')
        dss.Text.Command("Set ControlMode=Static")
        self.path = dss_path
        self.name = dss.Circuit.Name()
        return self

    def solve(self) -> bool:
        dss.Solution.Solve()
        self.converged = dss.Solution.Converged()
        return self.converged

    # ---- results -------------------------------------------------------
    def bus_voltages_pu(self) -> dict:
        """{bus: {phase:int -> Vpu}} on each bus's own kV base."""
        out: dict = {}
        for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
            bus, ph = n.split(".")
            out.setdefault(bus.lower(), {})[int(ph)] = v
        return out

    def all_voltages_pu(self) -> list:
        return list(dss.Circuit.AllBusMagPu())

    def regulator_taps(self) -> dict:
        out: dict = {}
        i = dss.RegControls.First()
        while i:
            out[dss.RegControls.Name()] = dss.RegControls.TapNumber()
            i = dss.RegControls.Next()
        return out

    # ---- power balance (physical invariant) ----------------------------
    def source_power_kw(self) -> float:
        # TotalPower is power into the circuit from sources (negative convention)
        return -dss.Circuit.TotalPower()[0]

    def losses_kw(self) -> float:
        return dss.Circuit.Losses()[0] / 1000.0

    def total_load_kw(self) -> float:
        tot = 0.0
        i = dss.Loads.First()
        while i:
            tot += dss.Loads.kW()
            i = dss.Loads.Next()
        return tot

    def power_balance_error(self) -> float:
        """Relative mismatch: |source - (load + losses)| / source."""
        src = self.source_power_kw()
        if abs(src) < 1e-9:
            return 0.0
        return abs(src - (self.total_load_kw() + self.losses_kw())) / abs(src)

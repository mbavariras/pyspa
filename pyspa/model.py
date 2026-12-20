"""PySPA prototype — OpenDSS-native canonical model.

Per the Phase-0 finding, the OpenDSS circuit IS the canonical model (it is
natively phase-explicit). This thin wrapper exposes the feeder to the rest of
the application without inventing a second, lossy data model.
"""
from __future__ import annotations
import math
import opendssdirect as dss


class Feeder:
    """A loaded, solved OpenDSS feeder, queried in phase-frame detail."""

    def __init__(self) -> None:
        self.path: str | None = None
        self.name: str = ""
        self.converged: bool = False
        self.edits: list[str] = []          # OpenDSS Edit commands applied since load
        self.proposed_coords: dict = {}     # new-bus name -> (x, y) for the schematic
        self.qsts_profiles: dict | None = None  # daily load/PV shapes carried by import

    # ---- lifecycle -------------------------------------------------------
    def load(self, dss_path: str) -> "Feeder":
        dss.Text.Command("Clear")
        dss.Text.Command(f'Redirect "{dss_path}"')
        dss.Text.Command("Set ControlMode=Static")
        dss.Text.Command("Set MaxControlIter=50")
        self.path = dss_path
        self.name = dss.Circuit.Name()
        self.edits = []
        self.proposed_coords = {}
        self.qsts_profiles = None
        return self

    def edit(self, cmd: str):
        """Apply an OpenDSS Edit command to the live circuit and record it.

        Returns (ok, message). The command is validated by OpenDSS; on error the
        edit is not recorded. Marks the model unsolved (re-solve to see effects).
        """
        cmd = cmd.strip()
        if not cmd:
            return False, "empty command"
        if not cmd.lower().startswith("edit "):
            cmd = "Edit " + cmd
        target = cmd[5:].strip().split()[0] if len(cmd) > 5 else ""
        if "." not in target:
            return False, f"expected 'Type.name property=value', got: {cmd[5:]}"
        if dss.Circuit.SetActiveElement(target) < 0:
            return False, f"element not found: {target}"
        try:
            dss.Text.Command(cmd)
            err = dss.Error.Description()
            if err:
                return False, err
            self.edits.append(cmd)
            self.converged = False
            return True, "ok"
        except Exception as e:                  # noqa
            return False, str(e)

    def reapply_edits(self) -> None:
        """Re-apply the recorded edits to the current circuit (used after an
        internal reload, e.g. a fault study, so edits are preserved)."""
        for cmd in self.edits:
            dss.Text.Command(cmd)
        if self.edits:
            dss.Text.Command("CalcVoltageBases")

    def revert(self) -> "Feeder":
        """Reload the original feeder, discarding all edits."""
        if self.path:
            self.load(self.path)
        return self

    # ---- proposals (what-if planning) -----------------------------------
    def _bus_kv_ll(self, bus: str) -> float:
        dss.Circuit.SetActiveBus(bus)
        return dss.Bus.kVBase() * (3 ** 0.5)

    def _apply_coords(self) -> None:
        for b, (x, y) in self.proposed_coords.items():
            if dss.Circuit.SetActiveBus(b) >= 0:
                dss.Bus.X(x); dss.Bus.Y(y)

    def _finalise(self) -> None:
        """After a structural change: recompute bases, restore coords, mark unsolved."""
        dss.Text.Command("CalcVoltageBases")
        self.converged = False

    def _next_name(self, prefix: str) -> str:
        n = sum(1 for c in self.edits if prefix in c) + 1
        return f"{prefix}{n}"

    def add_load(self, bus: str, kw: float, kvar: float = 0.0, phase: int | None = None):
        """Propose a load at an existing bus. phase=None -> 3-phase wye; else 1-phase."""
        if dss.Circuit.SetActiveBus(bus) < 0:
            return False, f"bus not found: {bus}"
        name = self._next_name("prop_load_")
        if phase:
            kv = self._bus_kv_ll(bus) / (3 ** 0.5)
            cmd = (f"New Load.{name} bus1={bus}.{phase} phases=1 conn=wye "
                   f"kV={kv:.4f} kW={kw} kvar={kvar} model=1")
        else:
            cmd = (f"New Load.{name} bus1={bus} phases=3 conn=wye "
                   f"kV={self._bus_kv_ll(bus):.4f} kW={kw} kvar={kvar} model=1")
        try:
            dss.Text.Command(cmd)
        except Exception as e:  # noqa
            return False, str(e)
        self.edits.append(cmd); self._finalise()
        return True, name

    def add_der(self, bus: str, kw: float, pf: float = 1.0, phase: int | None = None,
                control: str | None = None):
        """Propose a distributed-energy / PV inverter at an existing bus (rooftop
        solar etc.), as a snapshot nameplate injection (irradiance = 1). Modelled
        as an OpenDSS PVSystem.

        pf uses the OpenDSS sign convention: pf = 1 injects real power only;
        pf > 0 (<1) also *injects* reactive, raising voltage further; pf < 0
        *absorbs* reactive, mitigating the voltage rise. phase=None → 3-phase.

        control adds a smart-inverter mode (IEEE 1547-2018 default curves):
          'voltvar'  — absorb vars when voltage is high, inject when low;
          'voltwatt' — curtail real power when voltage is high;
          'vv_vw'    — both. These override a fixed pf < 1."""
        if dss.Circuit.SetActiveBus(bus) < 0:
            return False, f"bus not found: {bus}"
        if kw <= 0:
            return False, "DER kW must be positive"
        control = (control or "").lower() or None
        if control and control not in ("voltvar", "voltwatt", "vv_vw"):
            return False, f"unknown inverter control: {control}"
        name = self._next_name("prop_der_")
        # a smart inverter needs reactive headroom; use pf for a fixed-pf unit
        kva = (kw / abs(pf) if (pf and abs(pf) < 1 and not control) else kw * 1.2)
        if phase:
            kv = self._bus_kv_ll(bus) / (3 ** 0.5)
            conn = f"{bus}.{phase}"; nph = 1
        else:
            kv = self._bus_kv_ll(bus); conn = bus; nph = 3
        cmds = [f"New PVSystem.{name} bus1={conn} phases={nph} kv={kv:.4f} "
                f"kVA={kva:.4f} Pmpp={kw} irradiance=1 pf={1.0 if control else pf} "
                f"%cutin=0 %cutout=0 vminpu=0.8 vmaxpu=1.2"]
        if control in ("voltvar", "vv_vw"):
            cmds.append(f"New XYcurve.{name}_vv npts=4 "
                        "Xarray=(0.92,0.98,1.02,1.08) Yarray=(0.44,0,0,-0.44)")
        if control in ("voltwatt", "vv_vw"):
            cmds.append(f"New XYcurve.{name}_vw npts=2 Xarray=(1.06,1.10) Yarray=(1.0,0.2)")
        if control:
            # a single function uses `mode`; the combined one uses `combimode`
            sel = ("combimode=VV_VW" if control == "vv_vw"
                   else f"mode={'VOLTVAR' if control == 'voltvar' else 'VOLTWATT'}")
            c = (f"New InvControl.{name}_inv {sel} voltage_curvex_ref=rated "
                 f"DERList=[PVSystem.{name}]")
            if control in ("voltvar", "vv_vw"):
                c += f" vvc_curve1={name}_vv"
            if control in ("voltwatt", "vv_vw"):
                c += f" voltwatt_curve={name}_vw"
            cmds.append(c)
        try:
            for c in cmds:
                dss.Text.Command(c)
        except Exception as e:  # noqa
            return False, str(e)
        self.edits.extend(cmds); self._finalise()
        return True, name

    def _line_spec(self, line_name: str):
        """Effective per-length R/X/C matrices (unit-correct), units, phases, buses."""
        try:
            dss.Lines.Name(line_name)
        except Exception:  # noqa
            return None
        if dss.Lines.Name().lower() != line_name.lower():
            return None
        n = dss.Lines.Phases()

        def m(flat):
            return "(" + " | ".join(" ".join(f"{flat[i * n + j]:.8f}"
                    for j in range(i + 1)) for i in range(n)) + ")"
        return dict(R=m(dss.Lines.RMatrix()), X=m(dss.Lines.XMatrix()),
                    C=m(dss.Lines.CMatrix()), units=dss.Lines.Units(),
                    phases=n, bus1=dss.Lines.Bus1(), bus2=dss.Lines.Bus2(),
                    length=dss.Lines.Length())

    def add_line(self, from_bus: str, to_bus: str, length: float, units: int,
                 template_line: str, to_xy=None):
        """Propose a line from `from_bus` to `to_bus` (which may be new), using the
        R/X/C of an existing line as the conductor template (avoids linecode/unit
        pitfalls). If `to_xy` is given the new bus is placed there on the schematic."""
        if dss.Circuit.SetActiveBus(from_bus) < 0:
            return False, f"bus not found: {from_bus}"
        spec = self._line_spec(template_line)
        if spec is None:
            return False, f"template line not found: {template_line}"
        name = self._next_name("prop_line_")
        nodes = ".".join(str(i) for i in range(1, spec["phases"] + 1))
        cmd = (f"New Line.{name} bus1={from_bus} bus2={to_bus}.{nodes} "
               f"phases={spec['phases']} rmatrix={spec['R']} xmatrix={spec['X']} "
               f"cmatrix={spec['C']} length={length} units={units}")
        try:
            dss.Text.Command(cmd)
        except Exception as e:  # noqa
            return False, str(e)
        self.edits.append(cmd)
        if to_xy:
            self.proposed_coords[to_bus.lower()] = to_xy
        self._finalise()
        return True, name

    def cut_in(self, line_name: str, x_bus: str, x_xy, len_a: float, len_b: float,
               tap_kw: float = 0.0, tap_kvar: float = 0.0):
        """Insert new bus `x_bus` into `line_name`, splitting it into two segments
        of the given (independent, real routed) lengths, and optionally tap a load
        at the new bus. Segments use the original line's effective impedance, so a
        length-preserving split reproduces the original; longer routing raises
        impedance (the realistic case)."""
        spec = self._line_spec(line_name)
        if spec is None:
            return False, f"line not found: {line_name}"
        nodes = ".".join(str(i) for i in range(1, spec["phases"] + 1))
        a = self._next_name("prop_cutin_")
        cmds = [
            f"New Line.{a}_a bus1={spec['bus1']} bus2={x_bus}.{nodes} "
            f"phases={spec['phases']} rmatrix={spec['R']} xmatrix={spec['X']} "
            f"cmatrix={spec['C']} length={len_a} units={spec['units']}",
            f"New Line.{a}_b bus1={x_bus}.{nodes} bus2={spec['bus2']} "
            f"phases={spec['phases']} rmatrix={spec['R']} xmatrix={spec['X']} "
            f"cmatrix={spec['C']} length={len_b} units={spec['units']}",
            f"Edit Line.{line_name} enabled=no",
        ]
        try:
            for c in cmds:
                dss.Text.Command(c)
        except Exception as e:  # noqa
            return False, str(e)
        self.edits.extend(cmds)
        self.proposed_coords[x_bus.lower()] = x_xy
        self._finalise()
        if tap_kw or tap_kvar:
            dss.Text.Command("CalcVoltageBases")     # so x_bus has a base for the load kv
            ok, msg = self.add_load(x_bus, tap_kw, tap_kvar)
            if not ok:
                return False, f"cut-in ok but tap load failed: {msg}"
        return True, a

    def solve(self) -> bool:
        # Clear any stale OpenDSS global error from a prior operation: its error
        # state is process-global, and a benign leftover would otherwise surface
        # on this Solve's error check (reading the description clears it).
        try:
            dss.Error.Description()
        except Exception:  # noqa
            pass
        dss.Solution.Solve()
        self.converged = dss.Solution.Converged()
        if self.proposed_coords:
            self._apply_coords()
        return self.converged

    # ---- scenario analysis (planning) -----------------------------------
    def _restore_base(self):
        """Cleanly restore the base case after a scenario (a fresh reload avoids
        leftover regulator/control state from the repeated solves), preserving any
        applied edits/proposals."""
        dss.Text.Command("Clear")
        dss.Text.Command(f'Redirect "{self.path}"')
        dss.Text.Command("Set ControlMode=Static")
        dss.Text.Command("Set MaxControlIter=50")
        for c in self.edits:
            dss.Text.Command(c)
        if self.edits:
            dss.Text.Command("CalcVoltageBases")
        dss.Solution.Solve()
        self.converged = dss.Solution.Converged()
        if self.proposed_coords:
            self._apply_coords()

    def load_growth_sweep(self, start=1.0, stop=1.5, step=0.05, vmin_limit=0.95):
        """Scale all loads (global LoadMult) across a range; record losses and the
        minimum voltage, and find the first multiplier that breaches vmin_limit.
        Respects any applied edits/proposals (they scale with the sweep)."""
        rows = []
        first_violation = None
        n = int(round((stop - start) / step)) + 1
        for k in range(n):
            m = round(start + k * step, 4)
            dss.Text.Command(f"Set LoadMult={m}")
            dss.Solution.Solve()
            conv = dss.Solution.Converged()
            vals = [v for v in dss.Circuit.AllBusMagPu() if v > 0.01]
            vmin = min(vals) if vals else None
            p, q = dss.Circuit.Losses()
            rows.append({"mult": m, "losses_kw": p / 1000.0, "vmin": vmin, "converged": conv})
            if conv and vmin is not None and vmin < vmin_limit and first_violation is None:
                first_violation = m
        self._restore_base()
        return {"rows": rows, "first_violation": first_violation, "vmin_limit": vmin_limit}

    def _max_line_loading(self):
        """Worst line current loading (% of normamps) over enabled, rated lines."""
        worst = 0.0
        i = dss.Lines.First()
        while i:
            na = dss.Lines.NormAmps()
            nm = dss.Lines.Name()
            dss.Circuit.SetActiveElement("Line." + nm)
            if na > 0 and dss.CktElement.Enabled():
                cur = dss.CktElement.CurrentsMagAng()
                imax = max(cur[0:2 * dss.Lines.Phases():2]) if cur else 0.0
                worst = max(worst, imax / na)
            i = dss.Lines.Next()
        return worst * 100.0

    def _vmax_bus(self):
        """(max voltage p.u., bus) over all buses."""
        best_v, best_b = 0.0, None
        for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
            if v > best_v:
                best_v, best_b = v, n.split(".")[0].lower()
        return best_v, best_b

    # ---- reliability indices (SAIFI / SAIDI / CAIDI) --------------------
    # OpenDSS LineUnits -> km. Code 0 ("none") has no declared unit, so the
    # length is used as given (factor 1.0); unknown codes likewise.
    _U2KM = {0: 1.0, 1: 1.60934, 2: 0.3048, 3: 1.0, 4: 0.001, 5: 0.0003048,
             6: 2.54e-5, 7: 1e-5}

    def _loads_per_bus(self, customers_per_load=None):
        """{bus: customer count} from the loads (default 1 customer per load)."""
        import collections
        cpl = customers_per_load or {}
        out = collections.defaultdict(float)
        i = dss.Loads.First()
        while i:
            nm = dss.Loads.Name()
            dss.Circuit.SetActiveElement("Load." + nm)
            bus = dss.CktElement.BusNames()[0].split(".")[0].lower()
            out[bus] += float(cpl.get(nm, 1.0))
            i = dss.Loads.Next()
        return out

    def reliability_indices(self, lambda_per_km=0.1, repair_hours=3.0,
                            transformer_lambda=0.01, customers_per_load=None,
                            switching_hours=None, ties=None):
        """Radial-feeder reliability indices. Each series component (line or
        transformer), when it fails, interrupts every customer downstream of it;
        the indices sum those interruptions over the feeder.

        lambda_per_km: line failure rate (interruptions/year per km);
        transformer_lambda: per-transformer failure rate (interruptions/year);
        repair_hours: mean restoration (repair) time. customers_per_load
        optionally weights each load (default 1 customer each).

        Tie-switch restoration (optional): when switching_hours is given, a
        downstream customer who can be back-fed from the source through a
        normally-open tie (after the faulted section is isolated) is out only
        for switching_hours, not the full repair. Ties are the feeder's
        disabled ("normally open") lines, plus any extra (busA, busB) pairs in
        `ties`. The customer is still counted interrupted (SAIFI is unchanged);
        only its outage duration — and so SAIDI — is reduced. Without
        switching_hours no back-feed is credited (the conservative case).

        SAIFI = Σ λ·N_down / N_total   (interruptions/customer/year)
        SAIDI = Σ λ·t·N_i / N_total    (interruption-hours/customer/year,
                 t = switching_hours for back-fed customers, else repair_hours)
        CAIDI = SAIDI / SAIFI          (hours per interruption)"""
        import collections
        cust = self._loads_per_bus(customers_per_load)
        n_total = sum(cust.values())
        if n_total <= 0:
            return {"ok": False, "note": "no customers (loads) to assess"}

        # base operating graph = IN-SERVICE series elements (lines + transformers);
        # normally-open (disabled) lines are held back as tie switches.
        adj = collections.defaultdict(set)
        comps = []                 # faultable in-service components
        tie_edges = set()          # normally-open ties, closed only to back-feed
        for el in dss.Circuit.AllElementNames():
            low = el.lower()
            if low.startswith("line."):
                nm = el.split(".", 1)[1]
                dss.Lines.Name(nm)
                b1 = dss.Lines.Bus1().split(".")[0].lower()
                b2 = dss.Lines.Bus2().split(".")[0].lower()
                dss.Circuit.SetActiveElement(el)
                if not dss.CktElement.Enabled():
                    tie_edges.add(frozenset((b1, b2)))      # normally-open tie
                    continue
                km = dss.Lines.Length() * self._U2KM.get(dss.Lines.Units(), 1.0)
                comps.append((el, b1, b2, lambda_per_km * km))
                adj[b1].add(b2); adj[b2].add(b1)
            elif low.startswith("transformer."):
                dss.Circuit.SetActiveElement(el)
                if not dss.CktElement.Enabled():
                    continue
                bs = [b.split(".")[0].lower() for b in dss.CktElement.BusNames()]
                if len(bs) >= 2:
                    comps.append((el, bs[0], bs[1], transformer_lambda))
                    adj[bs[0]].add(bs[1]); adj[bs[1]].add(bs[0])
        for a, b in (ties or []):
            tie_edges.add(frozenset((a.lower(), b.lower())))

        src = self._source_bus()
        use_ties = switching_hours is not None and bool(tie_edges)

        def reachable(cut, extra):
            # buses reachable from src over adj, minus edge `cut`, plus `extra` edges
            nbr = collections.defaultdict(set, {k: set(v) for k, v in adj.items()})
            for e in extra:
                a, b = tuple(e)
                nbr[a].add(b); nbr[b].add(a)
            seen = {src}; q = collections.deque([src])
            while q:
                u = q.popleft()
                for v in nbr[u]:
                    if {u, v} == set(cut) or v in seen:
                        continue
                    seen.add(v); q.append(v)
            return seen

        rows, saifi_sum, saidi_sum = [], 0.0, 0.0
        for label, b1, b2, lam in comps:
            served = reachable({b1, b2}, [])             # still fed, fault isolated
            down = [b for b in cust if b not in served]  # interrupted customers
            n_down = sum(cust[b] for b in down)
            if n_down <= 0:
                continue
            if use_ties:
                backfed = reachable({b1, b2}, tie_edges)   # fed after closing ties
                n_rest = sum(cust[b] for b in down if b in backfed)
            else:
                n_rest = 0.0
            n_sust = n_down - n_rest
            dur = switching_hours if use_ties else repair_hours
            saidi_c = lam * (dur * n_rest + repair_hours * n_sust) / n_total
            saifi_sum += lam * n_down
            saidi_sum += saidi_c * n_total
            rows.append({"component": label, "lambda": lam,
                         "customers_down": n_down, "customers_restorable": n_rest,
                         "customers_sustained": n_sust,
                         "saifi_contrib": lam * n_down / n_total,
                         "saidi_contrib": saidi_c})

        saifi = saifi_sum / n_total
        saidi = saidi_sum / n_total
        rows.sort(key=lambda r: -r["saidi_contrib"])
        return {"ok": True, "n_customers": n_total, "n_components": len(comps),
                "saifi": saifi, "saidi": saidi,
                "caidi": (saidi / saifi) if saifi > 0 else 0.0,
                "lambda_per_km": lambda_per_km, "repair_hours": repair_hours,
                "transformer_lambda": transformer_lambda,
                "switching_hours": switching_hours if use_ties else None,
                "n_ties": len(tie_edges) if use_ties else 0, "rows": rows}

    # ---- QSTS time-series (daily) ---------------------------------------
    # typical daily multipliers (hour 0..23): a residential/mixed feeder load
    # curve (overnight low, morning and evening peaks) and a PV irradiance curve
    DEFAULT_LOAD_SHAPE = [0.60, 0.55, 0.50, 0.50, 0.55, 0.65, 0.80, 0.90, 0.85,
                          0.80, 0.78, 0.80, 0.82, 0.80, 0.80, 0.82, 0.90, 1.00,
                          0.98, 0.90, 0.82, 0.75, 0.68, 0.62]
    DEFAULT_PV_SHAPE = [0, 0, 0, 0, 0, 0, 0.05, 0.20, 0.45, 0.68, 0.85, 0.95,
                        1.00, 0.95, 0.85, 0.68, 0.45, 0.20, 0.05, 0, 0, 0, 0, 0]

    def run_qsts(self, load_shape=None, pv_shape=None, step_h=1.0,
                 vmin_limit=0.95, vmax_limit=1.05):
        """Run a quasi-static time-series over one day: scale all loads by
        `load_shape` and all PV/DER irradiance by `pv_shape` (per-step multipliers)
        and solve each step, so controls (regulators, inverters) act over the day.

        Returns per-step rows (hour, Vmin, Vmax, losses, head_kw, pv_kw, violation)
        plus a summary: peak head, head energy (kWh), min/max voltage over the day,
        and the hours spent outside the voltage band. Respects applied
        edits/proposals; restores the base case (snapshot) afterwards.

        When no shapes are passed and the feeder was imported with profiles (a
        Profiles sheet), those carried profiles are used; otherwise built-in
        default daily shapes."""
        prof = self.qsts_profiles or {}
        if load_shape is None and prof.get("load_shape"):
            load_shape = prof["load_shape"]
            if pv_shape is None:
                pv_shape = prof.get("pv_shape")
            if step_h == 1.0 and prof.get("step_h"):
                step_h = prof["step_h"]
        load_shape = list(load_shape or self.DEFAULT_LOAD_SHAPE)
        pv_shape = list(pv_shape or self.DEFAULT_PV_SHAPE)
        n = len(load_shape)
        if n < 2:
            return {"ok": False, "note": "load shape needs at least 2 points"}

        def _mults(seq):
            return "(" + ",".join(f"{x}" for x in seq) + ")"

        dss.Text.Command(f"New LoadShape._ld npts={n} interval={step_h} mult={_mults(load_shape)}")
        has_pv = False
        i = dss.PVsystems.First() if hasattr(dss, "PVsystems") else 0
        while i:
            has_pv = True; i = dss.PVsystems.Next()
        if has_pv:
            m = min(len(pv_shape), n)
            dss.Text.Command(f"New LoadShape._pv npts={m} interval={step_h} "
                             f"mult={_mults(pv_shape[:m])}")
        # attach shapes
        i = dss.Loads.First()
        while i:
            dss.Text.Command(f"Load.{dss.Loads.Name()}.daily=_ld"); i = dss.Loads.Next()
        if has_pv:
            i = dss.PVsystems.First()
            while i:
                dss.Text.Command(f"PVSystem.{dss.PVsystems.Name()}.daily=_pv")
                i = dss.PVsystems.Next()

        def _reg_taps():
            out = {}; i = dss.RegControls.First()
            while i:
                out[dss.RegControls.Name()] = dss.RegControls.TapNumber()
                i = dss.RegControls.Next()
            return out

        def _cap_states():
            out = {}; i = dss.Capacitors.First()
            while i:
                out[dss.Capacitors.Name()] = tuple(dss.Capacitors.States())
                i = dss.Capacitors.Next()
            return out

        dss.Text.Command(f"Set mode=daily stepsize={step_h}h number=1")
        rows = []
        prev_taps = prev_caps = None
        reg_ops = cap_ops = 0
        for k in range(n):
            dss.Solution.Solve()
            conv = dss.Solution.Converged()
            vals = [v for v in dss.Circuit.AllBusMagPu() if v > 0.01]
            vmin = min(vals) if vals else None
            vmax = max(vals) if vals else None
            p, _q = dss.Circuit.Losses()
            head = self._head_kw()
            pv_kw = 0.0
            if has_pv:
                i = dss.PVsystems.First()
                while i:
                    pv_kw += dss.PVsystems.kW(); i = dss.PVsystems.Next()
            # asset wear: count regulator tap changes and capacitor switchings
            taps, caps = _reg_taps(), _cap_states()
            if prev_taps is not None:
                reg_ops += sum(abs(taps[r] - prev_taps[r]) for r in taps)
                cap_ops += sum(sum(abs(a - b) for a, b in zip(caps[c], prev_caps[c]))
                               for c in caps)
            prev_taps, prev_caps = taps, caps
            viol = (vmin is not None and vmin < vmin_limit) or \
                   (vmax is not None and vmax > vmax_limit)
            rows.append({"hour": round(k * step_h, 3), "vmin": vmin, "vmax": vmax,
                         "losses_kw": p / 1000.0, "head_kw": head,
                         "pv_kw": pv_kw, "converged": conv, "violation": viol})

        dss.Text.Command("Set mode=snap")      # leave daily mode before restoring
        self._restore_base()

        heads = [r["head_kw"] for r in rows]
        vmins = [r["vmin"] for r in rows if r["vmin"] is not None]
        vmaxs = [r["vmax"] for r in rows if r["vmax"] is not None]
        energy = sum(h * step_h for h in heads)              # kWh over the horizon
        pv_energy = sum(r["pv_kw"] * step_h for r in rows)
        return {"ok": True, "rows": rows, "step_h": step_h, "horizon_h": n * step_h,
                "peak_head_kw": max(heads), "min_head_kw": min(heads),
                "head_energy_kwh": energy, "pv_energy_kwh": pv_energy,
                "vmin_day": min(vmins) if vmins else None,
                "vmax_day": max(vmaxs) if vmaxs else None,
                "violation_hours": sum(1 for r in rows if r["violation"]) * step_h,
                "regulator_ops": reg_ops, "capacitor_ops": cap_ops,
                "vmin_limit": vmin_limit, "vmax_limit": vmax_limit,
                "has_pv": has_pv}

    # ---- harmonic penetration (voltage THD) -----------------------------
    # A representative aggregated nonlinear-load / inverter current spectrum,
    # as a fraction of the fundamental current. Triplen (3rd, 9th) are small on
    # a balanced three-phase feeder; the 5th and 7th dominate. Override freely.
    DEFAULT_HARMONICS = {3: 0.02, 5: 0.06, 7: 0.05, 9: 0.01, 11: 0.035, 13: 0.03}

    def _harmonic_sources(self, apply_to):
        """Names of the PC elements that will carry the injection spectrum."""
        els = []
        if apply_to in ("loads", "both"):
            i = dss.Loads.First()
            while i:
                els.append("Load." + dss.Loads.Name()); i = dss.Loads.Next()
        if apply_to in ("pv", "both") and hasattr(dss, "PVsystems"):
            i = dss.PVsystems.First()
            while i:
                els.append("PVSystem." + dss.PVsystems.Name()); i = dss.PVsystems.Next()
        return els

    def run_harmonics(self, orders=None, mags=None, apply_to="loads",
                      thd_limit=5.0, ihd_limit=3.0):
        """Harmonic penetration study -> per-bus voltage THD.

        Each nonlinear source (the loads by default, or PV inverters, or both)
        injects a harmonic current at each order h, as a fraction `mags[h]` of
        its own fundamental current. The network is solved at each harmonic and
        the resulting harmonic bus voltages give the voltage distortion:

            THD_v(bus) = sqrt( Σ_{h>1} V_h^2 ) / V_1   (per phase, worst reported)
            IHD_h(bus) = V_h / V_1                      (individual harmonic)

        Limits follow IEEE 519 for systems <= 1 kV..69 kV (default 5 % THD, 3 %
        per individual harmonic). Reports the worst bus, the dominant harmonic,
        and every bus/limit exceedance. Harmonic current magnitudes are modelled
        (not measured); feed metered spectra via `mags` for a specific study."""
        import collections
        orders = list(orders or sorted(self.DEFAULT_HARMONICS))
        mags = dict(mags or {h: self.DEFAULT_HARMONICS.get(h, 0.0) for h in orders})
        srcs = self._harmonic_sources(apply_to)
        if not srcs:
            return {"ok": False, "note": f"no harmonic sources ({apply_to}) in feeder"}

        # fundamental voltages (complex) per node
        dss.Text.Command("Set mode=snap"); dss.Solution.Solve()
        nodes = list(dss.Circuit.AllNodeNames())
        base_f = dss.Solution.Frequency()
        v = dss.Circuit.AllBusVolts()
        v1 = {nodes[i]: complex(v[2 * i], v[2 * i + 1]) for i in range(len(nodes))}

        # attach a reusable spectrum to every source element
        dss.Text.Command("New Spectrum.pyspa_h NumHarm=2 harmonic=[1 3] %mag=[100 0] angle=[0 0]")
        for el in srcs:
            dss.Text.Command(f"Edit {el} spectrum=pyspa_h")

        vsq = collections.defaultdict(float)             # Σ V_h^2 per node
        ihd = collections.defaultdict(dict)              # node -> {h: V_h/V_1}
        solved = []
        for h in orders:
            m = mags.get(h, 0.0)
            if m <= 0:
                continue
            dss.Text.Command(
                f"Edit Spectrum.pyspa_h NumHarm=2 harmonic=[1 {h}] "
                f"%mag=[100 {m * 100:g}] angle=[0 0]")
            dss.Text.Command("Set mode=harmonics")
            dss.Solution.Solve()
            if round(dss.Solution.Frequency() / base_f) != h:
                continue                                 # unexpected harmonic order
            solved.append(h)
            vh = dss.Circuit.AllBusVolts()
            for i, nd in enumerate(nodes):
                mag = abs(complex(vh[2 * i], vh[2 * i + 1]))
                vsq[nd] += mag * mag
                v1m = abs(v1[nd])
                if v1m > 1e-6:
                    ihd[nd][h] = mag / v1m

        self._restore_base()                             # wipes spectra + mode

        # aggregate to the worst phase per bus
        bus_thd, bus_ihd = {}, {}
        for nd in nodes:
            bus = nd.split(".")[0]
            v1m = abs(v1[nd])
            if v1m < 1e-6:
                continue
            thd = (vsq[nd] ** 0.5) / v1m * 100.0
            if thd >= bus_thd.get(bus, -1.0):
                bus_thd[bus] = thd
                bus_ihd[bus] = {h: ihd[nd].get(h, 0.0) * 100.0 for h in solved}

        rows = [{"bus": b, "thd": bus_thd[b],
                 "dominant": (max(bus_ihd[b], key=bus_ihd[b].get) if bus_ihd[b] else None),
                 "ihd": bus_ihd[b],
                 "thd_exceeds": bus_thd[b] > thd_limit,
                 "ihd_exceeds": any(x > ihd_limit for x in bus_ihd[b].values())}
                for b in bus_thd]
        rows.sort(key=lambda r: -r["thd"])
        worst = rows[0] if rows else None
        return {"ok": True, "orders": solved, "mags": mags, "apply_to": apply_to,
                "n_sources": len(srcs), "base_freq": base_f,
                "thd_limit": thd_limit, "ihd_limit": ihd_limit,
                "worst_bus": worst["bus"] if worst else None,
                "worst_thd": worst["thd"] if worst else 0.0,
                "n_thd_exceed": sum(1 for r in rows if r["thd_exceeds"]),
                "rows": rows}

    def hosting_capacity(self, bus, pf=1.0, vmax_limit=1.05, vmin_limit=0.95,
                         step_kw=None, max_kw=None):
        """Sweep PV capacity at `bus` and find how much the feeder can host before
        a limit binds. Reports, per step, the feeder-wide maximum voltage, the head
        power (negative = export), and the worst line loading. The hosting capacity
        is the PV level at which the first hard limit — overvoltage (any bus above
        `vmax_limit`) or thermal (a rated line above 100 %) — is reached; reverse
        power flow is reported as an informational threshold.

        Any applied edits/proposals are respected. The temporary PV is removed and
        the base case restored afterwards."""
        if dss.Circuit.SetActiveBus(bus) < 0:
            return {"ok": False, "note": f"bus not found: {bus}"}
        kv = self._bus_kv_ll(bus)
        base_head = self._head_kw()
        if max_kw is None:
            max_kw = max(5000.0, 4 * abs(base_head))
        if step_kw is None:
            step_kw = max_kw / 40.0
        base_vmax, base_vmax_bus = self._vmax_bus()
        base_exceeds = base_vmax > vmax_limit
        base_loading = self._max_line_loading()
        # thermal is only a meaningful limit if the base case is within ratings
        # (IEEE-13's default 400 A ratings are already > 100 %, so a thermal
        # "limit" at 0 kW would be spurious — guard against that)
        rated_lines = any(self._line_rated())
        thermal_meaningful = rated_lines and base_loading <= 100.0

        dss.Text.Command(f"New PVSystem._hc bus1={bus} phases=3 kv={kv:.4f} "
                         f"kVA=1 Pmpp=0.001 irradiance=1 pf={pf} "
                         f"%cutin=0 %cutout=0 vminpu=0.8 vmaxpu=1.2")
        rows, hc_ov, reverse_at, thermal_at = [], (0.0 if base_exceeds else None), None, None
        k = 0.0
        while k <= max_kw + 1e-6:
            kva = (k / abs(pf) if (pf and abs(pf) < 1) else k * 1.1) or 1.0
            dss.Text.Command(f"Edit PVSystem._hc Pmpp={max(k, 0.001)} kVA={max(kva, 1.0)}")
            dss.Solution.Solve()
            conv = dss.Solution.Converged()
            vmax, vmax_bus = self._vmax_bus()
            head = self._head_kw()
            loading = self._max_line_loading()
            rows.append({"kw": k, "vmax": vmax, "vmax_bus": vmax_bus, "head_kw": head,
                         "max_loading": loading, "converged": conv})
            if hc_ov is None and vmax > vmax_limit:
                hc_ov = k
            if reverse_at is None and head < 0:
                reverse_at = k
            if thermal_at is None and thermal_meaningful and loading > 100.0:
                thermal_at = k
            k += step_kw

        self._restore_base()

        hard = [x for x in (hc_ov, thermal_at) if x is not None]
        capacity = min(hard) if hard else None
        if capacity is None:
            binding = "none in range"
        elif capacity == hc_ov and (thermal_at is None or hc_ov <= thermal_at):
            binding = "base already over voltage limit" if base_exceeds else "overvoltage"
        else:
            binding = "thermal (line overload)"
        return {"ok": True, "bus": bus, "pf": pf, "rows": rows,
                "vmax_limit": vmax_limit, "base_vmax": base_vmax,
                "base_vmax_bus": base_vmax_bus, "base_exceeds_limit": base_exceeds,
                "base_loading": base_loading, "thermal_meaningful": thermal_meaningful,
                "capacity_kw": capacity, "binding": binding,
                "overvoltage_kw": hc_ov, "reverse_flow_kw": reverse_at,
                "thermal_kw": thermal_at, "rated_lines": rated_lines,
                "max_kw": max_kw}

    # ---- protection coordination (inverse-time curves) ------------------
    # Standard overcurrent curves. IEC 60255:  t = TDS * k / (M^a - 1).
    # IEEE C37.112:               t = TDS * (A / (M^p - 1) + B).  M = I / pickup.
    _CURVES = {
        "IEC-SI":  ("iec", 0.14, 0.02),          # standard inverse
        "IEC-VI":  ("iec", 13.5, 1.0),           # very inverse
        "IEC-EI":  ("iec", 80.0, 2.0),           # extremely inverse
        "IEC-LTI": ("iec", 120.0, 1.0),          # long-time inverse
        "IEEE-MI": ("ieee", 0.0515, 0.02, 0.1140),   # moderately inverse
        "IEEE-VI": ("ieee", 19.61, 2.0, 0.491),      # very inverse
        "IEEE-EI": ("ieee", 28.2, 2.0, 0.1217),      # extremely inverse
        "DT":      ("dt",),                       # definite time (t = TDS seconds)
    }

    @classmethod
    def relay_operating_time(cls, curve, current_a, pickup_a, tds):
        """Operating time (s) of an overcurrent device at `current_a`. Returns
        math.inf when the current is at or below pickup (the device never trips).
        `curve` is a key of _CURVES; `tds` is the time dial / time multiplier (for
        a definite-time element it is the fixed delay in seconds)."""
        import math
        spec = cls._CURVES.get(curve.upper() if isinstance(curve, str) else curve)
        if spec is None:
            raise ValueError(f"unknown curve '{curve}'")
        if pickup_a <= 0:
            raise ValueError("pickup must be positive")
        m = current_a / pickup_a
        if spec[0] == "dt":
            return float(tds) if m > 1.0 else math.inf
        if m <= 1.0:
            return math.inf
        if spec[0] == "iec":
            _, k, a = spec
            return tds * k / (m ** a - 1.0)
        _, A, p, B = spec                               # ieee
        return tds * (A / (m ** p - 1.0) + B)

    def _path_from_source(self, target):
        """Ordered list of buses on the (radial) path source -> target, or None."""
        import collections
        adj = collections.defaultdict(set)
        i = dss.Lines.First()
        while i:
            nm = dss.Lines.Name(); dss.Circuit.SetActiveElement("Line." + nm)
            if dss.CktElement.Enabled():
                b1 = dss.Lines.Bus1().split(".")[0].lower()
                b2 = dss.Lines.Bus2().split(".")[0].lower()
                adj[b1].add(b2); adj[b2].add(b1)
            i = dss.Lines.Next()
        i = dss.Transformers.First()
        while i:
            dss.Circuit.SetActiveElement("Transformer." + dss.Transformers.Name())
            if dss.CktElement.Enabled():
                bs = [b.split(".")[0].lower() for b in dss.CktElement.BusNames()]
                for k in range(len(bs) - 1):
                    adj[bs[k]].add(bs[k + 1]); adj[bs[k + 1]].add(bs[k])
            i = dss.Transformers.Next()
        src = self._source_bus(); target = target.lower()
        parent = {src: None}; q = collections.deque([src])
        while q:
            u = q.popleft()
            if u == target:
                break
            for v in adj[u]:
                if v not in parent:
                    parent[v] = u; q.append(v)
        if target not in parent:
            return None
        path = []; u = target
        while u is not None:
            path.append(u); u = parent[u]
        return path[::-1]

    def protection_coordination(self, devices, fault_current_a, fault_bus,
                                cti=0.30):
        """Check overcurrent coordination for a fault at `fault_bus`.

        `devices` is a list of dicts: {name, bus, curve, pickup (A), tds,
        [interrupting_ka]}. On a radial feeder the whole fault current flows from
        the source through every device upstream of the fault, so each in-path
        device operates on `fault_current_a`. Devices are ordered source->fault;
        each consecutive pair must keep a coordination time interval (CTI): the
        upstream device should trip at least `cti` seconds later than the one
        below it, so the nearest device clears first and the fault is not escalated.

        Reports each in-path device's operating time, the pairwise margins (and
        whether they meet the CTI), the primary (fastest) device, and any device
        whose interrupting rating is below the fault current (a duty failure)."""
        path = self._path_from_source(fault_bus)
        if path is None:
            return {"ok": False, "note": f"{fault_bus} not reachable from source"}
        order = {b: i for i, b in enumerate(path)}

        inpath = []
        for d in devices:
            b = str(d["bus"]).lower()
            if b in order:
                t = self.relay_operating_time(d["curve"], fault_current_a,
                                              d["pickup"], d["tds"])
                inpath.append({"name": d.get("name", d["curve"]), "bus": b,
                               "curve": d["curve"], "pickup": d["pickup"],
                               "tds": d["tds"], "order": order[b], "time": t,
                               "interrupting_ka": d.get("interrupting_ka")})
        inpath.sort(key=lambda r: r["order"])          # source -> fault

        pairs = []
        for up, dn in zip(inpath, inpath[1:]):         # up is nearer the source
            margin = up["time"] - dn["time"]
            pairs.append({"upstream": up["name"], "downstream": dn["name"],
                          "t_up": up["time"], "t_dn": dn["time"], "margin": margin,
                          "coordinated": margin >= cti})

        fkA = fault_current_a / 1000.0
        duty = [r["name"] for r in inpath
                if r["interrupting_ka"] is not None and fkA > r["interrupting_ka"]]
        operated = [r for r in inpath if r["time"] != float("inf")]
        primary = min(operated, key=lambda r: r["time"]) if operated else None
        return {"ok": True, "fault_bus": fault_bus.lower(),
                "fault_current_a": fault_current_a, "fault_current_ka": fkA,
                "cti": cti, "n_devices": len(inpath), "devices": inpath,
                "pairs": pairs,
                "primary": primary["name"] if primary else None,
                "miscoordinations": [p for p in pairs if not p["coordinated"]],
                "n_miscoordinated": sum(1 for p in pairs if not p["coordinated"]),
                "underrated_devices": duty}

    # ---- arc-flash incident energy (IEEE 1584-2002) ---------------------
    # Equipment presets -> (gap mm, distance exponent x, working distance mm).
    # From IEEE 1584-2002 Table 1/2 (typical values by equipment and voltage).
    _ARC_EQUIP = {
        "mv_switchgear": (153.0, 0.973, 910.0),      # 5-15 kV metal-clad
        "mv_openair":    (153.0, 2.000, 910.0),
        "lv_switchgear": (32.0, 1.473, 610.0),       # 0.208-1 kV
        "lv_panel":      (25.0, 1.641, 455.0),       # MCC / panelboard
        "cable":         (13.0, 2.000, 455.0),
    }

    @classmethod
    def arc_flash(cls, bolted_ka, voltage_kv, clearing_s=None, device=None,
                  equipment="mv_switchgear", gap_mm=None, x=None,
                  working_dist_mm=None, config="box", grounded=True):
        """Arc-flash incident energy by IEEE 1584-2002.

        `bolted_ka` is the three-phase bolted fault current (from the IEC 60909
        study); `voltage_kv` the system voltage. The arcing current Ia is reduced
        from the bolted value by the standard's empirical fit. The arcing time is
        `clearing_s` if given, else computed from a `device` dict
        {curve, pickup, tds} evaluated at Ia (so the protective device is timed on
        the actual arcing current, not the bolted current).

        Returns the arcing current, the incident energy at the working distance
        (cal/cm^2 and J/cm^2), the arc-flash boundary (the distance at which the
        energy falls to 5 J/cm^2 ~ 1.2 cal/cm^2), and the PPE category band.
        Valid for 0.208-15 kV; a box (enclosed) or open-air electrode layout and
        grounded/ungrounded system are selected by `config`/`grounded`."""
        import math
        g0, x0, d0 = cls._ARC_EQUIP.get(equipment, cls._ARC_EQUIP["mv_switchgear"])
        G = gap_mm if gap_mm is not None else g0
        X = x if x is not None else x0
        D = working_dist_mm if working_dist_mm is not None else d0
        box = config.lower() == "box"

        # arcing current (kA)
        lg_ibf = math.log10(bolted_ka)
        if voltage_kv < 1.0:
            K = -0.097 if box else -0.153
            lg_ia = (K + 0.662 * lg_ibf + 0.0966 * voltage_kv + 0.000526 * G
                     + 0.5588 * voltage_kv * lg_ibf - 0.00304 * G * lg_ibf)
        else:
            lg_ia = 0.00402 + 0.983 * lg_ibf
        ia = min(10 ** lg_ia, bolted_ka)                 # capped at 1.0 pu (per 1584)

        # arcing time
        if clearing_s is None:
            if not device:
                raise ValueError("provide clearing_s or a device for arcing time")
            clearing_s = cls.relay_operating_time(
                device["curve"], ia * 1000.0, device["pickup"], device["tds"])
        if clearing_s == float("inf"):
            return {"ok": False, "note": "device does not trip at the arcing current",
                    "arcing_ka": ia}

        # normalized then actual incident energy
        K1 = -0.555 if box else -0.792
        K2 = -0.113 if grounded else 0.0
        en = 10 ** (K1 + K2 + 1.081 * math.log10(ia) + 0.0011 * G)
        cf = 1.0 if voltage_kv > 1.0 else 1.5
        e_cal = cf * en * (clearing_s / 0.2) * (610.0 / D) ** X
        e_j = 4.184 * e_cal
        afb = 610.0 * (4.184 * cf * en * (clearing_s / 0.2) / 5.0) ** (1.0 / X)

        if e_cal <= 1.2:
            cat = "below AFB threshold"
        elif e_cal <= 4:
            cat = "CAT 1"
        elif e_cal <= 8:
            cat = "CAT 2"
        elif e_cal <= 25:
            cat = "CAT 3"
        elif e_cal <= 40:
            cat = "CAT 4"
        else:
            cat = ">40 cal/cm2 — de-energize"
        return {"ok": True, "bolted_ka": bolted_ka, "voltage_kv": voltage_kv,
                "arcing_ka": ia, "clearing_s": clearing_s, "gap_mm": G,
                "x": X, "working_dist_mm": D, "config": config,
                "grounded": grounded, "equipment": equipment,
                "incident_cal": e_cal, "incident_j": e_j,
                "arc_flash_boundary_mm": afb, "ppe_category": cat}

    # ---- voltage sag / fault ride-through --------------------------------
    def _retained_voltages(self, fault_bus, phases=3, rfault=0.0001):
        """Per-bus retained voltage (worst phase, pu) for a bolted fault at
        `fault_bus`. Loads are disabled so the result is the network's sag
        response (pre-fault ~1 pu), which is load-independent and always
        converges. Restores the feeder afterwards."""
        names = []
        i = dss.Loads.First()
        while i:
            names.append(dss.Loads.Name()); i = dss.Loads.Next()
        for nm in names:
            dss.Text.Command(f"Edit Load.{nm} enabled=no")
        spec = fault_bus if phases == 3 else f"{fault_bus}.1"
        dss.Text.Command(f"New Fault.pyspa_sag bus1={spec} phases={phases} r={rfault}")
        dss.Solution.Solve()
        conv = dss.Solution.Converged()
        acc = {}
        for nm, val in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
            acc.setdefault(nm.split(".")[0].lower(), []).append(val)
        retained = {b: min(xs) for b, xs in acc.items()}   # worst phase per bus
        self._restore_base()
        return retained, conv

    def voltage_sag(self, fault_bus, phases=3, rfault=0.0001, sag_threshold=0.9):
        """Retained voltage at every bus for a bolted fault at `fault_bus`
        (phases=3 for a three-phase fault, 1 for single-line-to-ground). Buses
        electrically close to the fault sag deepest; a bus on a dead-end lateral
        retains its tap-point voltage. Flags every bus whose retained voltage
        falls below `sag_threshold` (0.9 pu = the usual sag limit)."""
        retained, conv = self._retained_voltages(fault_bus, phases, rfault)
        rows = [{"bus": b, "retained": v, "sag": v < sag_threshold}
                for b, v in retained.items()]
        rows.sort(key=lambda r: r["retained"])
        n_sag = sum(1 for r in rows if r["sag"])
        return {"ok": conv, "fault_bus": fault_bus.lower(), "phases": phases,
                "sag_threshold": sag_threshold, "n_buses": len(rows),
                "n_sagged": n_sag,
                "min_retained": rows[0]["retained"] if rows else None,
                "rows": rows}

    def sag_area_of_vulnerability(self, monitor_bus, threshold=0.9, phases=3,
                                  rfault=0.0001):
        """Area of vulnerability for a sensitive load at `monitor_bus`: fault each
        bus in turn and record the voltage the monitor retains. The fault
        locations that drag the monitor below `threshold` are its vulnerable area
        — the part of the feeder where a fault would trip or disturb that load."""
        mb = monitor_bus.lower()
        src = self._source_bus()
        buses = [b.lower() for b in dss.Circuit.AllBusNames() if b.lower() != src]
        rows = []
        for fb in buses:
            retained, conv = self._retained_voltages(fb, phases, rfault)
            rv = retained.get(mb)
            if rv is None:
                continue
            rows.append({"fault_bus": fb, "retained_at_monitor": rv,
                         "vulnerable": rv < threshold, "converged": conv})
        rows.sort(key=lambda r: r["retained_at_monitor"])
        n_vuln = sum(1 for r in rows if r["vulnerable"])
        return {"ok": True, "monitor_bus": mb, "threshold": threshold,
                "phases": phases, "n_fault_locations": len(rows),
                "n_vulnerable": n_vuln,
                "vulnerable_fraction": (n_vuln / len(rows)) if rows else 0.0,
                "rows": rows}

    def _line_rated(self):
        i = dss.Lines.First()
        while i:
            yield dss.Lines.NormAmps() > 0
            i = dss.Lines.Next()

    def n_minus_1(self, vmin_limit=0.95, island_limit=0.5):
        """Disable each line in turn and record the consequences: buses lost
        (islanded), buses undervoltage, worst line loading, and losses. Ranked by
        severity. On a radial feeder every contingency islands its downstream, so
        the ranking shows which lines cut off the most load."""
        names = []
        i = dss.Lines.First()
        while i:
            names.append(dss.Lines.Name()); i = dss.Lines.Next()
        results = []
        for ln in names:
            dss.Text.Command(f"Edit Line.{ln} enabled=no")
            dss.Solution.Solve()
            conv = dss.Solution.Converged()
            vpu = self.bus_voltages_pu()
            islanded, undervolt = [], []
            for b, phs in vpu.items():
                vals = list(phs.values())
                if not vals:
                    continue
                if max(vals) < island_limit:
                    islanded.append(b)
                elif min(vals) < vmin_limit:
                    undervolt.append(b)
            p, q = dss.Circuit.Losses()
            results.append({"line": ln, "converged": conv,
                            "n_islanded": len(islanded), "islanded": islanded,
                            "n_undervolt": len(undervolt), "undervolt": undervolt,
                            "max_loading": self._max_line_loading(),
                            "losses_kw": p / 1000.0})
            dss.Text.Command(f"Edit Line.{ln} enabled=yes")
        self._restore_base()
        results.sort(key=lambda r: (-r["n_islanded"], -r["n_undervolt"], -r["max_loading"]))
        return results

    # ---- topology checks (FR-1.5) ---------------------------------------
    def _connectivity_graph(self, respect_enabled: bool):
        """Adjacency over power-delivery branches (lines incl. switches, and
        transformers). If respect_enabled, disabled branches are omitted — so the
        difference between the two graphs is what switching has islanded.

        Iterates AllElementNames, not the Lines/Transformers iterators, because
        those skip *disabled* elements — which the full (respect_enabled=False)
        graph must still include."""
        import collections
        adj = collections.defaultdict(set)
        edges = 0
        for el in dss.Circuit.AllElementNames():
            low = el.lower()
            if not (low.startswith("line.") or low.startswith("transformer.")):
                continue
            dss.Circuit.SetActiveElement(el)
            if respect_enabled and not dss.CktElement.Enabled():
                continue
            bs = [b.split(".")[0].lower() for b in dss.CktElement.BusNames()]
            for k in range(len(bs) - 1):
                if bs[k] and bs[k + 1]:
                    adj[bs[k]].add(bs[k + 1]); adj[bs[k + 1]].add(bs[k]); edges += 1
        return adj, edges

    def _source_bus(self) -> str:
        dss.Vsources.First()
        dss.Circuit.SetActiveElement("Vsource." + dss.Vsources.Name())
        return dss.CktElement.BusNames()[0].split(".")[0].lower()

    def _reachable(self, adj, src) -> set:
        import collections
        seen = {src}; q = collections.deque([src])
        while q:
            u = q.popleft()
            for v in adj[u]:
                if v not in seen:
                    seen.add(v); q.append(v)
        return seen

    def topology_check(self) -> dict:
        """Diagnose model topology issues (FR-1.5). Returns a dict of findings,
        each a list, plus a 'clean' flag. Designed not to flag healthy radial
        feeders: ordinary lateral dead-ends and single-/two-phase laterals are
        normal, so they are never reported."""
        buses = [b.lower() for b in dss.Circuit.AllBusNames()]
        src = self._source_bus()

        full_adj, full_edges = self._connectivity_graph(respect_enabled=False)
        live_adj, _ = self._connectivity_graph(respect_enabled=True)
        reached_full = self._reachable(full_adj, src)
        reached_live = self._reachable(live_adj, src)

        # 1. disconnected: never reachable, even with every branch in service -> model error
        disconnected = sorted(b for b in buses if b not in reached_full)
        # 2. switch-islanded: reachable in principle, but not in the present switching state
        switch_islanded = sorted(b for b in buses
                                 if b in reached_full and b not in reached_live)
        # 3. loops in the energised network (cyclomatic no. of the reached component)
        reached_edges = sum(1 for u in reached_full for v in full_adj[u] if v > u
                            and v in reached_full)
        n_loops = reached_edges - len(reached_full) + 1 if reached_full else 0
        # 4. coordinate issues (affect the schematic, not the solution)
        import collections
        coord_groups = collections.defaultdict(list)
        no_coord = []
        for b in buses:
            dss.Circuit.SetActiveBus(b)
            x, y = dss.Bus.X(), dss.Bus.Y()
            if x or y:
                coord_groups[(round(x, 3), round(y, 3))].append(b)
            else:
                no_coord.append(b)
        dup_coords = sorted([sorted(v) for v in coord_groups.values() if len(v) > 1])
        # 5. duplicate element names within a class (FR-1.5 duplicate IDs)
        dups = {}
        for cls, names in self.elements().items():
            if cls == "Buses":
                continue
            seen, d = set(), set()
            for n in names:
                (d if n.lower() in seen else seen).add(n.lower())
            if d:
                dups[cls] = sorted(d)

        findings = {
            "disconnected_buses": disconnected,
            "switch_islanded_buses": switch_islanded,
            "n_loops": max(0, n_loops),
            "duplicate_coordinates": dup_coords,
            "buses_without_coordinates": sorted(no_coord),
            "duplicate_element_names": dups,
            "n_buses": len(buses),
            "source": src,
        }
        findings["clean"] = (not disconnected and not dups)
        return findings

    # ---- load allocation (FR-2.15) --------------------------------------
    def _read_loads(self) -> dict:
        out = {}
        i = dss.Loads.First()
        while i:
            out[dss.Loads.Name()] = (dss.Loads.kW(), dss.Loads.kvar())
            i = dss.Loads.Next()
        return out

    def _head_kw(self) -> float:
        return -dss.Circuit.TotalPower()[0]       # source injection, kW into circuit

    def allocate_loads(self, target_head_kw, pf=None, weights=None,
                       tol_pct=0.25, max_iter=30):
        """Distribute a known feeder-head demand across the loads, in proportion to
        a weight (default each load's present kW), iterating so the solved feeder
        **head** real power matches `target_head_kw` — the head is what a substation
        meter reads, and it equals the loads plus network losses, so a one-shot
        split would miss by the losses.

        pf: if given, every load is set to this power factor; otherwise each load
        keeps its own. Returns a summary dict (iterations, final head, per-load kW).
        The result is recorded as edits, so it persists through scenarios and is
        undone by revert."""
        base = self._read_loads()
        if not base:
            return {"ok": False, "note": "feeder has no loads to allocate"}
        if target_head_kw <= 0:
            return {"ok": False, "note": "target head kW must be positive"}
        if weights is None:
            w = {n: kw for n, (kw, _) in base.items()}
        else:
            w = {n: float(weights.get(n, 0.0)) for n in base}
        wsum = sum(w.values())
        if wsum <= 0:
            return {"ok": False, "note": "allocation weights sum to zero"}
        frac = {n: w[n] / wsum for n in base}

        connected = target_head_kw               # first guess; refined via losses
        head = converged = None
        for it in range(1, max_iter + 1):
            for n, (kw0, kvar0) in base.items():
                kw = connected * frac[n]
                if pf is not None and pf > 0:
                    kvar = kw * math.tan(math.acos(min(1.0, pf)))
                else:
                    kvar = kvar0 * (kw / kw0) if kw0 else 0.0
                dss.Loads.Name(n); dss.Loads.kW(kw); dss.Loads.kvar(kvar)
            dss.Solution.Solve()
            head = self._head_kw()
            if abs(head - target_head_kw) / target_head_kw * 100 < tol_pct:
                converged = it
                break
            connected = target_head_kw - (head - connected)   # head = connected+losses

        # record the final load values as edits (persist + revertable)
        final = {}
        for n, (kw0, kvar0) in base.items():
            kw = connected * frac[n]
            kvar = (kw * math.tan(math.acos(min(1.0, pf))) if (pf and pf > 0)
                    else (kvar0 * (kw / kw0) if kw0 else 0.0))
            self.edit(f"Load.{n} kW={kw:.4f} kvar={kvar:.4f}")
            final[n] = kw
        dss.Solution.Solve()
        self.converged = dss.Solution.Converged()
        return {"ok": True, "iterations": converged or max_iter,
                "converged": converged is not None,
                "target_head_kw": target_head_kw, "final_head_kw": self._head_kw(),
                "n_loads": len(base), "total_connected_kw": sum(final.values()),
                "per_load_kw": final}

    # ---- queries ---------------------------------------------------------
    def snapshot(self) -> dict:
        """Capture the current solved state for before/after comparison."""
        s = self.summary()
        return {"losses_kw": s["losses_kw"], "vmin": s["vmin"], "vmax": s["vmax"],
                "head_kw": self._head_kw(), "voltages": self.bus_voltages_pu()}

    def losses_kw_kvar(self):
        p, q = dss.Circuit.Losses()          # returned in W, var
        return p / 1000.0, q / 1000.0

    def buses(self) -> dict:
        out = {}
        for b in dss.Circuit.AllBusNames():
            dss.Circuit.SetActiveBus(b)
            out[b.lower()] = {
                "phases": sorted(dss.Bus.Nodes()),
                "x": dss.Bus.X(), "y": dss.Bus.Y(),
                "kvbase": dss.Bus.kVBase(),
            }
        return out

    def bus_voltages_pu(self) -> dict:
        """{bus: {phase:int -> Vpu}} on each bus's own kV base."""
        out = {}
        for n, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
            bus, ph = n.split(".")
            out.setdefault(bus.lower(), {})[int(ph)] = v
        return out

    def bus_angles(self) -> dict:
        """{bus: {phase:int -> angle_deg}} per-phase voltage angle."""
        import math
        out = {}
        for bus in dss.Circuit.AllBusNames():
            dss.Circuit.SetActiveBus(bus)
            nodes = list(dss.Bus.Nodes())
            pv = dss.Bus.PuVoltage()
            d = {}
            for k, ph in enumerate(nodes):
                if ph in (1, 2, 3):
                    d[ph] = math.degrees(math.atan2(pv[2 * k + 1], pv[2 * k]))
            out[bus.lower()] = d
        return out

    def voltage_unbalance(self) -> dict:
        """{bus: %VUF} — IEC negative-sequence unbalance factor |V2|/|V1|*100,
        for three-phase buses only. Matches OpenDSS SeqVoltages (validated)."""
        out = {}
        for bus in dss.Circuit.AllBusNames():
            dss.Circuit.SetActiveBus(bus)
            if {1, 2, 3} <= set(dss.Bus.Nodes()):
                seq = dss.Bus.SeqVoltages()      # [V0, V1, V2] magnitudes
                if len(seq) >= 3 and seq[1] > 0:
                    out[bus.lower()] = seq[2] / seq[1] * 100.0
        return out

    def bus_distances(self) -> dict:
        """{bus: distance_km from the source}, traced over lines (with length)
        and transformers/regulators (zero length). Radial feeders have a unique
        path, so a breadth-first trace gives the correct cumulative distance.

        Line units follow the OpenDSS enum (1=mi, 2=kFt, 3=km, 4=m, 5=ft, ...).
        When a line's units are 'none' the linecode units are used; if those are
        also unspecified (as in the IEEE-123 model) kFt is assumed — the IEEE test
        feeder convention. Distances match OpenDSS's EnergyMeter exactly where
        units are explicit (validated on IEEE-13 and IEEE-34)."""
        import collections
        u2km = {1: 1.60934, 2: 0.3048, 3: 1.0, 4: 0.001,
                5: 0.0003048, 6: 2.54e-5, 7: 1e-5}
        adj = collections.defaultdict(list)
        i = dss.Lines.First()
        while i:
            name = dss.Lines.Name()
            u = dss.Lines.Units()
            if u == 0:                                  # none -> linecode units
                lc = dss.Lines.LineCode()
                if lc:
                    dss.LineCodes.Name(lc); u = int(dss.LineCodes.Units())
                    dss.Lines.Name(name)                # restore active line
                u = u or 2                              # still none -> kFt (IEEE convention)
            w = dss.Lines.Length() * u2km.get(u, 0.3048)
            b1 = dss.Lines.Bus1().split(".")[0].lower()
            b2 = dss.Lines.Bus2().split(".")[0].lower()
            adj[b1].append((b2, w)); adj[b2].append((b1, w))
            i = dss.Lines.Next()
        i = dss.Transformers.First()
        while i:
            dss.Circuit.SetActiveElement("Transformer." + dss.Transformers.Name())
            bs = [b.split(".")[0].lower() for b in dss.CktElement.BusNames()]
            for k in range(len(bs) - 1):
                adj[bs[k]].append((bs[k + 1], 0.0)); adj[bs[k + 1]].append((bs[k], 0.0))
            i = dss.Transformers.Next()
        dss.Vsources.First()
        dss.Circuit.SetActiveElement("Vsource." + dss.Vsources.Name())
        src = dss.CktElement.BusNames()[0].split(".")[0].lower()
        dist = {src: 0.0}; q = collections.deque([src])
        while q:
            u = q.popleft()
            for v, w in adj[u]:
                if v not in dist:
                    dist[v] = dist[u] + w; q.append(v)
        return dist

    def lines(self) -> list:
        out = []
        i = dss.Lines.First()
        while i:
            out.append({
                "name": dss.Lines.Name(),
                "bus1": dss.Lines.Bus1().split(".")[0].lower(),
                "bus2": dss.Lines.Bus2().split(".")[0].lower(),
                "phases": dss.Lines.Phases(),
            })
            i = dss.Lines.Next()
        return out

    def regulator_taps(self) -> dict:
        out = {}
        i = dss.RegControls.First()
        while i:
            out[dss.RegControls.Name()] = dss.RegControls.TapNumber()
            i = dss.RegControls.Next()
        return out

    def line_flows(self) -> list:
        """Per-line sending-end P/Q (kW/kvar) and max phase current (A)."""
        out = []
        i = dss.Lines.First()
        while i:
            name = dss.Lines.Name()
            dss.Circuit.SetActiveElement("Line." + name)
            powers = dss.CktElement.Powers()          # [P1,Q1,P2,Q2,...] per terminal
            nt = dss.CktElement.NumPhases()
            p = sum(powers[0:2 * nt:2])
            q = sum(powers[1:2 * nt:2])
            currents = dss.CktElement.CurrentsMagAng()  # [mag,ang,...]
            imag = max(currents[0:2 * nt:2]) if currents else 0.0
            out.append({"name": name,
                        "bus1": dss.Lines.Bus1().split(".")[0].lower(),
                        "bus2": dss.Lines.Bus2().split(".")[0].lower(),
                        "kw": p, "kvar": q, "amps": imag})
            i = dss.Lines.Next()
        return out

    def elements(self) -> dict:
        """Inventory for the model browser: {category: [names]}."""
        def names(iterator):
            out = []
            i = iterator.First()
            while i:
                out.append(iterator.Name())
                i = iterator.Next()
            return out
        return {
            "Buses": sorted(b.lower() for b in dss.Circuit.AllBusNames()),
            "Lines": names(dss.Lines),
            "Transformers": names(dss.Transformers),
            "Loads": names(dss.Loads),
            "Capacitors": names(dss.Capacitors),
            "Regulators": names(dss.RegControls),
        }

    def voltage_range(self):
        vals = [v for ph in self.bus_voltages_pu().values() for v in ph.values()]
        return (min(vals), max(vals)) if vals else (None, None)

    def summary(self) -> dict:
        p, q = self.losses_kw_kvar()
        lo, hi = self.voltage_range()
        return {"name": self.name, "converged": self.converged,
                "buses": len(self.buses()), "lines": len(self.lines()),
                "losses_kw": round(p, 1), "losses_kvar": round(q, 1),
                "vmin": round(lo, 4) if lo else None,
                "vmax": round(hi, 4) if hi else None,
                "regulator_taps": self.regulator_taps()}

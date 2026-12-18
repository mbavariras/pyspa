# PySPA — Python System Power Analysis

**An open-source desktop workbench for phase-frame analysis of electrical power
*distribution* networks, built for planning.**

PySPA loads an OpenDSS feeder, solves the unbalanced (phase-frame) power flow,
and gives a distribution engineer the things a planning study actually needs:
per-phase voltages with unbalance, fault levels of every type at every bus,
what-if network proposals with before/after deltas, load-growth and N-1
contingency screening, voltage/unbalance profiles, and exportable reports.

![PySPA main window](docs/images/screenshot.png)

[![validation](https://github.com/mbavariras/pyspa/actions/workflows/ci.yml/badge.svg)](https://github.com/mbavariras/pyspa/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

---

## Why PySPA

Most accessible power-flow GUIs are transmission-oriented and positive-sequence.
Distribution feeders are unbalanced, multi-phase, full of single-phase laterals,
and regulated — so planning them well needs a *phase-frame* tool. PySPA is built
to **analyse a given feeder deeply** (voltages, faults, contingencies, what-ifs)
rather than to draft networks from scratch.

The engine is not reinvented: PySPA stands on **OpenDSS** (the canonical model and
phase-frame solver) and **pandapower** (IEC 60909 short-circuit), and wraps them in
a purpose-built **PySide6** interface. See [Architecture](#architecture).

## Features

- **Power flow** — unbalanced phase-frame solve; status line with convergence,
  losses, voltage range and regulator taps.
- **Schematic** — feeder drawn from bus coordinates, nodes voltage-banded and
  clickable.
- **Voltages** — per-phase magnitude **and angle** (mag ∠°), plus **%VUF** (IEC
  negative-sequence unbalance factor), colour-banded to planning limits.
- **Fault studies** — 3-phase, SLG, LL and DLG at **any** bus, including
  single-phase laterals, in the phase domain; **IEC 60909** reference (via
  pandapower) for three-phase backbone buses.
- **Model editing** — apply OpenDSS edits and switching (enable/disable), with an
  edit log and revert.
- **What-if proposals** — add a proposed load, a proposed line to a new/existing
  bus, a **cut-in** (split a line at a new bus), or a **DER / PV unit** (rooftop
  solar — with optional **smart-inverter Volt-VAR / Volt-Watt control**; shows the
  local voltage rise, the regulating effect of the inverter, and whether high
  penetration reverses power flow at the head), each with a before → after delta on losses, voltage range,
  head demand and affected buses. Proposals stack.
- **Scenario analysis** — **load-growth sweep** (finds the load level that first
  breaches voltage limits) and **N-1 contingency** screening (ranks outages by
  load lost / undervoltage / line loading).
- **Reliability indices** — **SAIFI / SAIDI / CAIDI** for a radial feeder: each
  series component (line or transformer), when it fails, interrupts every customer
  downstream of it, and the indices sum those interruptions weighted by line length
  (failure rate per km) and mean repair time. Optional **tie-switch restoration**:
  normally-open ties (modelled as disabled lines) back-feed the customers they can
  reach once the faulted section is isolated, so those customers are out only for a
  short switching time rather than the full repair — SAIDI drops while SAIFI holds.
  Ranks the components that contribute most outage-time, so reinforcement effort can
  be aimed where it moves the numbers.
- **Topology check** — flags model defects (buses disconnected from the source,
  duplicate element IDs) and distinguishes them from operational switch-islanding;
  also reports loops, shared/missing bus coordinates. Healthy IEEE feeders report
  clean.
- **Load allocation** — distribute a known feeder-head demand (e.g. the substation
  peak from SCADA) across the loads by weight, iterating so the solved head matches
  the target (head = loads + losses). Optional target power factor; revertable.
- **DER hosting capacity** — sweep PV at a bus and find how much the feeder can host
  before a limit binds (overvoltage or thermal), reporting where reverse power flow
  begins. Honest about confounders: a regulator that holds voltage, or default line
  ratings already over 100 %, are flagged rather than reported as a false limit.
- **QSTS time-series** — run a quasi-static simulation with time-varying load and
  PV-irradiance profiles (built-in defaults, or your own from a CSV; any step and
  horizon — sub-hourly, multi-day), so controls act over time; reports the head
  profile, energy, voltage range, violation hours and **regulator/capacitor
  operation counts** (asset wear), and plots the duck curve.
- **Voltage sag / fault ride-through** — for a bolted fault at any bus, the
  **retained voltage** at every other bus (buses electrically close to the fault
  sag deepest; a dead-end lateral holds its tap-point voltage), and an **area of
  vulnerability** for a sensitive load: fault each bus in turn and find which fault
  locations drag the monitored bus below threshold — the share of the feeder where
  a fault would disturb or trip that load. Three-phase or SLG.
- **Arc-flash incident energy** — **IEEE 1584-2002** hazard calculation on the
  fault engine: the three-phase bolted current gives the arcing current, and the
  protection clearing time (optionally timed on that arcing current via a device
  curve) gives the incident energy at the working distance, the arc-flash boundary
  (the 1.2 cal/cm² ≈ 5 J/cm² threshold), and the PPE category. Equipment presets
  for MV/LV switchgear, panels and cable; valid 0.208–15 kV.
- **Protection coordination** — overcurrent coordination on the fault engine:
  model relays/reclosers with standard inverse-time curves (**IEC 60255**
  SI/VI/EI/LTI and **IEEE C37.112** MI/VI/EI, plus definite-time), take the
  fault current each device sees from the validated IEC 60909 study, and check
  that series devices keep the **coordination time interval** (CTI) so the nearest
  device clears first. Reports each device's operating time, the pairwise margins,
  the primary device, any miscoordination, and any device whose interrupting
  rating is below the available fault current.
- **Harmonic penetration** — a **voltage-THD** study (IEEE 519): each nonlinear
  source (loads, PV inverters, or both) injects a harmonic current spectrum as a
  fraction of its fundamental, the network is solved at each harmonic, and the
  resulting distortion is reported per bus — **THD** and per-order **IHD**, the
  worst bus, the dominant harmonic, and every limit exceedance, with a harmonic
  spectrum bar plot. Model a spectrum or feed metered values.
- **Plots** — voltage-vs-distance and VUF-vs-distance profiles with limit bands, a
  **voltage heat-map** of the feeder (buses coloured on a continuous scale, lines
  for context), a **phasor diagram** showing the three-phase voltage phasors at
  a selected bus (balanced ⇒ three equal arrows 120° apart; unbalance is visible at
  a glance), and a **harmonic spectrum** bar chart with the IEEE-519 limit.
- **Export** — CSV (voltages, flows, faults), a Markdown analysis report, and PNG
  plots.
- **Import** — read a feeder from **Excel, JSON or CSV** — buses, lines, loads,
  **two-winding transformers, voltage regulators and DER/PV** (with smart-inverter
  control), and lines built from **conductor geometry** (impedance via Carson's
  equations) (all three share one schema and transpile to
  OpenDSS, so all analysis works and a reusable `.dss` is written), and overlay conductor
  **ratings** from Excel onto an existing feeder. See
  [docs/excel-import.md](docs/excel-import.md).

## Validated

PySPA ships with a **pytest validation harness** (116 tests) that checks the
physics, not just that the code runs:

- Phase-domain fault formulas (3φ/SLG/LL/DLG) agree with OpenDSS explicit faults to
  **< 0.01 %**.
- The IEC 60909 adapter is cross-checked against OpenDSS on an impedance-increment
  (c-factor-free) basis.
- %VUF matches OpenDSS's own sequence voltages to **machine precision**.
- Bus-distance tracing matches OpenDSS's EnergyMeter where line units are explicit.
- Three published feeders — **IEEE 13, 34 and 123-node** — pass physical-invariant
  and golden-snapshot regression tests.

```bash
cd pyspa_validation
python -m pytest        # 116 passing
```

## Install & run

**As a package** (recommended) — installs the `pyspa` command and bundled sample
feeders:

```bash
pip install git+https://github.com/mbavariras/pyspa.git
pyspa                          # launch the GUI (opens the bundled IEEE-13 sample)
pyspa path/to/feeder.dss       # open your own OpenDSS feeder
python -m pyspa                # equivalent launch
```

**From a clone** (for development):

```bash
git clone https://github.com/mbavariras/pyspa.git
cd pyspa
pip install -e .               # editable install, or: pip install -r requirements.txt

cd pyspa
python app.py                  # run in place
python app.py path/to/feeder.dss
```

Requires Python 3.11+. Dependencies: OpenDSSDirect.py, pandapower, PySide6,
matplotlib, numpy.

## Architecture

PySPA follows **Path 1** of its design record (ADR-0001): one canonical model, no
duplicate network state.

| Concern | Component |
|---|---|
| Canonical model + phase-frame power flow | **OpenDSS** (OpenDSSDirect.py) |
| IEC 60909 short-circuit | **pandapower** adapter (`pyspa/faults.py`) |
| Detailed phase-domain faults | OpenDSS explicit faults (validated reference) |
| Desktop GUI | **PySide6** (`pyspa/app.py`) |

```
pyspa/              the application
  app.py            QMainWindow: menus, docks, workflow
  model.py          Feeder — OpenDSS-native wrapper (voltages, flows, edits,
                    proposals, scenarios, distances, unbalance)
  faults.py         IEC 60909 adapter + phase-domain fault calculator
  plots.py          matplotlib profiles       widgets.py  schematic view
  export.py         CSV / Markdown export      13Bus/ 34Bus/ 123Bus/  samples
pyspa_validation/   the pytest harness, feeders and golden references
docs/               findings memos and screenshots
```

## Status & roadmap

The MVP (Phases 0–2 of the PRD) plus several planning features are complete:
power flow, schematic, all fault types, editing, proposals, scenarios, voltage
angle, %VUF, plotting, export, and IEEE-13/34/123 validation.

The PRD's modelling roadmap is substantially complete; remaining later-phase
items are reliability indices (SAIDI/SAIFI) and harmonics.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The one firm rule: **changes that touch the
analysis must keep the validation harness green**, and new physics should come with
a test that checks it against an independent reference.

## Licence

[MIT](LICENSE) © 2026 S. Mbavarira. Built in Harare, Zimbabwe, for distribution
planning work.

PySPA builds on OpenDSS (EPRI, BSD), pandapower (BSD-3-Clause) and Qt for Python /
PySide6 (LGPL). Their licences govern those components.

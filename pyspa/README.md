# PySPA — Path-1 desktop application

A phase-frame distribution-analysis workbench built directly on the OpenDSS
canonical model (Path 1, per ADR-0001). This is the GUI grown out of the Phase-0
prototype: a real `QMainWindow` application wired to the validated analysis code.

## Run
```
pip install PySide6 OpenDSSDirect.py pandapower
cd pyspa
python app.py                              # opens the bundled IEEE-13 sample
python app.py path/to/feeder.dss           # open your own feeder
QT_QPA_PLATFORM=offscreen python app.py --render shot.png   # headless screenshot
```

## What works today
- **Open** any OpenDSS `.dss` feeder (File > Open, or the IEEE-13 sample).
- **Solve** the phase-frame power flow (OpenDSS); status bar shows convergence,
  losses, voltage range and regulator taps.
- **Plots** tab (matplotlib): a **voltage-vs-distance profile** (per phase, with the ANSI 0.95–1.05 band shaded) and a **VUF-vs-distance** profile (with the 2% limit). Distance from the source is traced over the network topology and matches OpenDSS's EnergyMeter where line units are explicit (IEEE-13, IEEE-34). Save either as PNG.
- **Feeder schematic** drawn from bus coordinates, nodes coloured by an ANSI-style
  voltage band (green <=3%, amber <=5%, red beyond). Buses are clickable.
- **Model Browser** - buses, lines, transformers, loads, capacitors, regulators.
- **Bus Voltages** table with per-phase magnitude **and angle** (mag ∠°),
  voltage-banded, plus a **%VUF** column (IEC negative-sequence voltage unbalance
  factor |V2|/|V1|, colour-coded to the 2%/3% planning guidance). VUF is validated
  against OpenDSS's own sequence voltages to machine precision.
- **Line Flows** table (sending-end kW and max phase current).
- **Export** (File > Export): bus voltages and line flows to **CSV**, fault-study
  results to **CSV**, and a combined **Markdown analysis report** (summary +
  voltages + flows + the fault study, with method/convention notes) for pasting
  into documentation.
- **Model editing (light)** — the Edit Model panel applies OpenDSS edits
  (`Type.name property=value`), auto-solves, and shows the effect. Selecting an
  element in the browser pre-fills the command; Disable/Enable do switching
  operations; every edit is logged and **Revert all** restores the original
  feeder. Edits are preserved through a fault study and validated (bad targets are
  rejected; disabling a line correctly islands downstream buses).
- **What-if proposals (planning)** — the Proposals panel evaluates network changes
  layered on the current state, each with a **before → after** delta (losses,
  voltage range, largest-moved buses):
  - **Proposed load** at any bus (3-phase or single-phase).
  - **Proposed line** to a new or existing bus, using an existing line as the
    conductor template (so units/impedance are handled correctly).
  - **Cut-in** — insert a new bus into a line, splitting it into two segments of
    independent real routed lengths (you place the new bus by coordinates), with an
    optional tapped load. The split uses the original line's effective impedance:
    a length-preserving split reproduces the original power flow (validated to
    ~1e-3 pu), and a longer routed split raises impedance and drops downstream
    voltage — the realistic reinforcement case. Proposals stack and Revert clears
    them.
- **Scenario analysis (planning)** — from the Analysis menu:
  - **Load-growth sweep** scales all loads across a range and reports losses and
    Vmin at each step, flagging the load level where voltage first breaches limit
    (the "when to reinforce" answer).
  - **N-1 contingency** disables each line in turn and ranks the outages by load
    lost (islanded buses), with undervoltage counts and worst line loading. On a
    radial feeder every outage islands its downstream, so the ranking identifies
    the most critical lines. Both restore the base case exactly and compose with
    proposals (a cut-in that weakens the feeder shows an earlier growth limit).
  - *Line ratings:* overload/loading uses each line's `normamps`. IEEE-13 uses
    OpenDSS's default 400 A, so loadings there are indicative; real feeders with
    proper ratings give true overloads.
- **Fault Study** - select **any** bus (including single-phase laterals) and get
  every applicable fault type: **3-phase, LL, SLG and DLG**. These are computed in
  the phase domain (OpenDSS explicit faults, worst-phase current, loads/caps
  neglected per IEC 60909) and validated against OpenDSS to <1%. For three-phase
  backbone buses the panel also shows the **IEC 60909** standardised value from the
  pandapower adapter as a reference (positive-sequence, c=1.1). A single-phase
  lateral (e.g. 611, phase C) correctly offers only SLG-c; a two-phase bus offers
  its LL/SLG/DLG set.

## Architecture
```
pyspa/
  model.py     OpenDSS-native Feeder wrapper (buses, voltages, flows, elements)
  faults.py    validated IEC 60909 adapter + fault_study(bus) convenience
  widgets.py   voltage banding + selectable feeder schematic
  app.py       QMainWindow: menu/toolbar/docks/status + open->solve->fault workflow
  13Bus/       bundled IEEE-13 sample feeder
```
The GUI never invents a second data model - it queries the OpenDSS circuit
directly, consistent with the Path-1 decision. Running a fault study switches
OpenDSS into fault-study mode (loads/caps neglected per IEC 60909), so the app
reloads and re-solves the feeder afterwards to restore the power-flow display.

## Honest limitations / next steps
- **Read-only.** No model editing yet - it analyses a feeder, it doesn't build one.
- Plotting covers voltage and VUF profiles; phasor/heat-map plots (FR-7.6) are not in yet.
- Editing is **property edits + enable/disable** of existing elements (the light
  scope); adding/removing elements and topology building are not in yet.
- The IEC 60909 pandapower value is shown only for three-phase backbone buses; the
  phase-domain result is the universal one (all buses, all fault types).
- The schematic needs bus coordinates in the feeder (`BusCoords`); without them it
  says so rather than drawing.

These are UI-surface gaps, not engine gaps - the underlying model and fault
analysis are the validated code from the harness.

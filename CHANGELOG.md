# Changelog

All notable changes to PySPA are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project aims to follow
semantic versioning.

## [0.1.0] — 2026-12-18

First tagged release. PySPA is a phase-frame distribution-network analysis
workbench for planning, built on OpenDSS (power flow), pandapower (IEC 60909
faults) and PySide6 (GUI). Every analysis is checked by a pytest validation
harness (116 tests) against hand calculations, canonical references, and the
IEEE 13/34/123-bus feeders.

### Power flow and network
- Phase-frame (unbalanced) power flow on an OpenDSS-native model.
- Voltage-unbalance factor, per-phase voltages, losses, loadings.
- Topology-issue detection (islands, dangling buses, loops).
- Model editing with an edit log and revert.

### Import
- Structured feeder import from Excel, JSON and CSV through a shared spec.
- Two-winding transformers, line voltage regulators (tap control).
- Line impedance from conductor geometry via Carson's equations.
- DER / PV import, including a dedicated DER sheet.

### Planning and scenarios
- Load allocation to a known feeder-head demand.
- Load-growth sweep and N-1 contingency screening.
- What-if proposals: proposed load, line, cut-in, and DER / PV units with
  smart-inverter Volt-VAR / Volt-Watt control.
- DER hosting-capacity analysis.

### Time series
- QSTS daily time-series simulation with custom load/PV profiles, flexible
  horizon, and asset-operation (regulator/capacitor) counts.
- QSTS profiles carried in the imported feeder.

### Reliability, power quality and safety
- Reliability indices (SAIFI / SAIDI / CAIDI) with tie-switch restoration credit.
- Harmonic penetration study (voltage THD, IEEE 519).
- Protection coordination with IEC 60255 / IEEE C37.112 inverse-time curves.
- Arc-flash incident energy (IEEE 1584-2002).
- Voltage-sag / fault ride-through, with a sag area-of-vulnerability study.

### Visualisation
- Voltage- and VUF-vs-distance profiles, voltage heat-map, phasor diagram,
  QSTS duck-curve, and harmonic spectrum.

### Packaging
- `pip`-installable with a `pyspa` entry point; IEEE sample feeders bundled.

[0.1.0]: https://github.com/mbavariras/pyspa/releases/tag/v0.1.0

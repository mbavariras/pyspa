# Importing feeders (Excel, JSON, CSV)

PySPA can read a feeder described in a structured file and **transpile it to
OpenDSS**, so the imported network is an ordinary OpenDSS model: every analysis
(power flow, faults, N-1, proposals) then works unchanged, and a reusable `.dss`
file is written next to the source.

Three formats share the same schema (below) and produce an identical model:

- **Excel** (`.xlsx`) — one workbook, one sheet per table. **File ▸ Import ▸
  Feeder from Excel…**. Get a starting workbook from **File ▸ Import ▸ Write Excel
  template…**.
- **JSON** (`.json`) — one file; each table is an array of objects (`source` may
  be a single object). **File ▸ Import ▸ Feeder from JSON…**.
- **CSV** — a folder with one CSV per table (`source.csv`, `lines.csv`,
  `loads.csv`, and optionally `transformers.csv`, `buses.csv`, `ratings.csv`);
  column headers are the names below. **File ▸ Import ▸ Feeder from CSV folder…**.

The column/field names, defaults and meanings are identical across all three.

## Sheets

Sheet names are case-insensitive; unknown columns are ignored. `[ ]` marks
optional columns with their defaults.

### `Source` (required, one row)
| bus | kv | [pu=1.0] | [mvasc3] | [mvasc1] | [x1r1=4] | [x0r0=3] |
|-----|----|----------|----------|----------|----------|----------|

`kv` is the line-to-line base voltage. Give `mvasc3`/`mvasc1` for a realistic
source short-circuit level; omit them for a stiff source.

### `Lines` (required)
| name | bus1 | bus2 | [phases=3] | [nodes] | length | [units=m] | r1 | x1 | [r0] | [x0] | [c1=0] | [c0=0] | [normamps] | [emergamps] |
|------|------|------|-----------|---------|--------|-----------|----|----|------|------|--------|--------|------------|-------------|

`nodes` is an OpenDSS node spec (`1.2.3`, or `3` for a single-phase-C lateral);
if omitted it defaults to `1..phases`. `r1/x1/r0/x0` are per-`units` length in
ohms; `c1/c0` are nF per length. Ratings (`normamps`) make N-1 overload checks
meaningful.

### `Loads` (required)
| name | bus | [phases=3] | [nodes] | [kv] | kw | [kvar=0] | [conn=wye] | [model=1] |
|------|-----|-----------|---------|------|----|----------|-----------|-----------|

`kv` defaults from the bus base (line-to-line for 3-phase, line-to-neutral for
single-phase).

### `Transformers` (optional)
| name | hv_bus | lv_bus | [phases=3] | [nodes] | kv_hv | kv_lv | kva | xhl_pct | [loadloss_pct=0] | [conn_hv=delta] | [conn_lv=wye] |
|------|--------|--------|-----------|---------|-------|-------|-----|---------|------------------|-----------------|---------------|

Models a substation (or in-feeder) transformer, so the feeder can be sourced from
the HV side. `xhl_pct` is the positive-sequence reactance (% on the kVA base) and
`loadloss_pct` is the resistive part (% — equals the load-loss %). Alternatively,
give nameplate `z_pct` (%Z) and `xr_ratio` (X/R) and PySPA derives both. `kv_hv` /
`kv_lv` are line-to-line. The LV-side base kV **propagates automatically** to
downstream buses and loads, so you don't restate it per load.

### `Regulators` (optional)
| name | bus1 | bus2 | [phases=3] | [nodes] | kv | [kva=5000] | [vreg=122] | [band=2] | [ptratio] | [conn=wye] |
|------|------|------|-----------|---------|----|-----------|-----------|----------|-----------|-----------|

A line voltage regulator inserted between `bus1` (input) and `bus2` (output):
modelled as a 1:1 transformer with a tap control that holds `vreg` volts (on the
120 V base, so 122 ≈ 1.017 pu) within `band` volts. `kv` is line-to-line (same
both sides). `ptratio` defaults to the monitored winding's line-to-neutral voltage
over 120 V, so normally you only set `vreg` and `band`. The tap moves during the
solve to hold the set point (up to its ±16 step limit).

### `Conductors` + `Geometry` (optional) — impedance from line geometry
Instead of giving a line's impedance inline, you can define conductors and a tower
arrangement and let OpenDSS compute the R/X/C matrices (modified Carson's
equations).

`Conductors` (one row per conductor type):
| name | gmr | [gmr_units=ft] | rac | [rac_units=mi] | diam | [diam_units=in] | [normamps] |
|------|-----|----------------|-----|----------------|------|-----------------|------------|

`Geometry` (one row per conductor position; rows sharing a `name` form one tower):
| name | conductor | [phase] | x | height | [units=ft] |
|------|-----------|---------|---|--------|------------|

`phase` is 1/2/3 for phase conductors (0 or blank = a neutral, folded in by Kron
reduction). Then set a **`Lines`** row's **`geometry`** column to the geometry
name (leave `r1/x1/...` blank) and the impedance is computed from the geometry.
Validated to match hand-computed Carson's equations.

### `Profiles` (optional) — QSTS daily shapes
Daily time-series profiles the feeder carries, used automatically by the QSTS run.
One row per time step:
| type | value | [step_h] |
|------|-------|----------|

`type` is `load` (rows in order form the load multiplier curve) or `pv` (the
PV-irradiance curve). `step_h` sets the step length (default 24 h ÷ number of load
rows). An imported feeder with this sheet runs QSTS on its own curves; without it,
built-in defaults are used.

### `DER` (optional)
| name | bus | kw | [pf=1] | [phases=3] | [nodes] | [control] |
|------|-----|----|--------|-----------|---------|-----------|

Distributed generation / PV (rooftop solar) at a bus, as a snapshot nameplate
injection (modelled as an OpenDSS PVSystem). `pf` follows the OpenDSS sign
convention (pf > 0 injects reactive, pf < 0 absorbs). `control` adds a
smart-inverter mode: blank (fixed pf), `voltvar`, `voltwatt`, or `vv_vw` (IEEE
1547-2018 default curves).

### `Buses` (optional)
| name | [x] | [y] | [kv] |
|------|-----|-----|------|

Coordinates for the schematic and voltage profile; per-bus base kV if it differs
from what propagates from the source/transformers.

### `Ratings` (optional — overlay)
| line | normamps | [emergamps] |
|------|----------|-------------|

Also usable on its own against an already-loaded feeder via **File ▸ Import ▸
Conductor ratings from Excel…**, to give a `.dss` feeder real current ratings.

## Notes / current limits

- Two-winding transformers and line voltage regulators (with tap control) are
  supported; LV base kV propagates to downstream loads. Three-winding
  transformers and auto-transformers are follow-ups.
- Line impedance is given directly as sequence values (`r1/x1/r0/x0`), which
  avoids OpenDSS linecode/units pitfalls.
- The importer is validated to reproduce an equivalent hand-written OpenDSS model
  exactly — including a transformer feeder with inferred LV load kV (see
  `pyspa_validation/tests/test_excel_import.py`).

# Importing feeders from Excel

PySPA can read a feeder described in an `.xlsx` workbook and **transpile it to
OpenDSS**, so the imported network is an ordinary OpenDSS model: every analysis
(power flow, faults, N-1, proposals) then works unchanged, and a reusable `.dss`
file is written next to the workbook.

Get a starting workbook from **File ▸ Import ▸ Write Excel template…**, then edit
it. Import with **File ▸ Import ▸ Feeder from Excel…**.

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

- Two-winding transformers are supported (HV source → substation transformer → LV
  feeder); the LV base kV propagates to downstream loads. Three-winding
  transformers, regulators/LTC taps and auto-transformers are follow-ups.
- Line impedance is given directly as sequence values (`r1/x1/r0/x0`), which
  avoids OpenDSS linecode/units pitfalls.
- The importer is validated to reproduce an equivalent hand-written OpenDSS model
  exactly — including a transformer feeder with inferred LV load kV (see
  `pyspa_validation/tests/test_excel_import.py`).

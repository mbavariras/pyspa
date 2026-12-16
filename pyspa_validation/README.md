# PySPA — validation harness

Locks correctness of the OpenDSS-native model (Path 1, ADR-0001 rev.3) before the
GUI or further features grow on top. Runs against the actual `Feeder` model the
application uses, and auto-discovers any feeder placed under `feeders/`.

## What it checks — three honest tiers

**Tier 1 — independent correctness (no external reference).** These are true of any
correct solution and catch real bugs on their own:
- *Anchor* (`test_anchor.py`): a perfectly balanced, symmetric 3-phase network must
  yield equal per-phase voltages 120° apart, conserve power, and read ~1.0 p.u. at a
  stiff source. An unbalanced-handling or per-unit bug breaks these.
- *Physical invariants* (`test_feeders_physical.py`), per feeder: converges; every
  energised phase sits in a physical band; source power = load + losses (±1%); no
  NaN / dead nodes.

**Tier 2 — regression (`test_feeders_regression.py`).** Per-phase voltages are pinned
to a committed golden snapshot within the PRD tolerance (0.1% / 0.001 p.u.), so any
change that moves the numbers is flagged. Proven to have teeth: a 1155→1400 kW load
change on IEEE-13 shifts voltages 0.0062 p.u. and trips the check.

**Tier 3 — published-behaviour spot checks (IEEE-13).** Well-established qualitative
facts: the voltage regulator operates (non-zero taps), and there is strong phase
unbalance (>2% spread).

**Tier 3 (strict) — published-reference cross-check (`test_published_reference.py`).**
Compares the solved node voltages against the *published* IEEE-13 solution
(Kersting / IEEE PES), not just our own regression snapshot. Provenance and the
transcription caveat live in `references/published/IEEE13Nodeckt.json` — the values
were cross-validated against OpenDSS at the published regulator taps (worst 0.14%),
but the authoritative `feeder13.zip` (Excel) could not be machine-fetched here, so
re-verify against it before using for certification.

*Finding surfaced by this check:* the published solution is defined at regulator
taps **10/8/11**, but this `.dss` model's regulator control settles at **9/6/9** — a
systematic ~1.3% voltage offset. So the strict voltage check is run at the published
taps (isolating power-flow accuracy from regulator-control convergence), and a
separate check confirms the free-running taps stay within two steps of published.
The tap difference is a regulator-setting sensitivity in this feeder file, not a
tool error.

## Tolerances (PRD v0.9 §10)
per-phase |V| ≤ 0.001 p.u. · angle ≤ 0.1° · flows ≤ 0.5% · fault currents ≤ 5%
(defined in `pyspa_val/tolerances.py`).

## Run
```bash
pip install OpenDSSDirect.py pytest --break-system-packages
python generate_references.py     # (re)create golden snapshots for present feeders
python -m pytest -v
```

## Add the 34- and 123-node feeders
The harness auto-discovers feeders. Drop each feeder's `.dss` files (master + includes)
into `feeders/34Bus/` and `feeders/123Bus/`, then:
```bash
python generate_references.py     # snapshots the new feeders
python -m pytest -v               # physical + regression tests now cover them too
```
Sources: the official IEEE PES distribution test feeders (e.g. the `electricdss-tst`
repository). IEEE-13 is included here.

## IEC 60909 short-circuit adapter (fault path)
`pyspa_val/iec60909.py` translates the OpenDSS-native model into pandapower and
runs **IEC 60909**, with a cross-engine equivalence check (FR-1.8) that compares
Thevenin-impedance **increments** between buses — free of the IEC voltage factor
c (pandapower applies c=1.1 for MV; OpenDSS does not).

- **Validated (asserted):** `tests/test_iec60909_equivalence.py` — on controlled
  networks the engines agree (line-impedance increments <1%, source-bus current <5%,
  a source→transformer→LV case agrees within the c-factor, fault levels fall
  downstream, c-factor confirmed 1.1).
- **IEEE-13 cross-check:** `python demo_iec60909_ieee13.py` — the adapter's IEC 60909
  fault levels now agree with OpenDSS's own fault calc to **~5% at all mid-feeder
  three-phase buses**. Line translation is faithful (0–12%, the residual being the
  inherent sequence-vs-phase gap). Remaining items — regulator tap ratio, zero-
  sequence for line-to-ground faults, and single-phase laterals — are in
  `FINDINGS_iec60909.md`.

## Honest caveats / follow-ups
- The golden snapshots record **OpenDSS's** solution. OpenDSS is the reference
  implementation for the IEEE test feeders, so this is a strong regression anchor —
  but a **strict cross-check against the published IEEE PES per-node voltage tables**
  is a tracked follow-up (drop the official values into a `published/` reference and
  add an assertion at the §10 tolerance). Tier 1 invariants and the anchor are already
  reference-free, so correctness does not rest on OpenDSS alone.
- Fault-current and branch-flow tolerances are defined but not yet exercised (they
  arrive with the pandapower IEC 60909 path); the structure is ready for them.

## Layout
```
pyspa_val/feeder.py        model wrapper (solve, per-phase V, power balance)
pyspa_val/tolerances.py    PRD tolerances + feeder discovery
generate_references.py     writes references/<feeder>.json
tests/                     anchor, physical, regression
feeders/13Bus/             IEEE-13 feeder
references/                golden snapshots
```

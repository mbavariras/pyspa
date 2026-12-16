# IEC 60909 adapter — findings

Relates to PRD v0.9 (FR-5.x, FR-1.8) and ADR-0001 (OpenDSS engine + pandapower for IEC 60909).

## What was built
An adapter that translates the OpenDSS-native model into a pandapower network,
runs pandapower's **IEC 60909** short-circuit calculation, and cross-checks the
two engines (FR-1.8). Code: `pyspa_val/iec60909.py`. Asserted tests:
`tests/test_iec60909_equivalence.py` (5 tests). Real-feeder run:
`demo_iec60909_ieee13.py`.

## Validated (asserted)
- **Controlled network.** On a radial source→line→line network with known
  impedances, the engines agree: line-impedance increments <1%, source-bus
  current <5%, fault levels fall downstream, source c-factor confirmed 1.1.
- **Transformer translation.** On a source→transformer→LV network the two engines
  agree at the LV bus within the c-factor (ratio 1.0–1.2). This test would fail
  under the earlier impedance bug (below).
- **Line translation.** Positive-sequence line impedance is taken as `Z1 = Zs − Zm`
  from the OpenDSS phase matrix (verified exact for symmetric matrices). With
  loads/caps neglected per IEC 60909, the IEEE-13 line-impedance equivalence is
  **0.00%** (like-for-like).
- **SLG / zero-sequence.** The single-line-to-ground path uses `Z0 = Zs + 2·Zm`
  (verified exact vs the OpenDSS Zsc0 increment) and a zero-sequence source from
  Zsc0 at the feeder head. Transformer vector groups are read from the winding
  connections (delta-wye → Dyn, etc.) and the **zero-sequence magnetizing branch is
  neglected per IEC 60909** (`mag0` large). On full IEEE-13, through the delta-wye
  substation transformer, pandapower's SLG now agrees with the phase-domain
  reference at the IEC c-factor (pp/ref ≈ 1.10 at MV buses, ≈ 1.08 at 0.48 kV). The
  phase-domain SLG formula (Iₐ = Vₗₙ/Z_aa) was itself validated against OpenDSS's
  explicit fault (11.530 = 11.530 kA).

## IEEE-13 cross-check (indicative, now agreeing)
Comparing the adapter's IEC 60909 result against OpenDSS's own fault calc:
- Source bus: exact (100.4 = 100.4 kA).
- **Mid-feeder 3-phase buses (632, 633, 671, 680, 692, 634, 675): agree to ~4–7%**
  (the IEC c-factor) — trustworthy.
- 650: agrees (ratio 1.01) after the transformer fix.
- rg60: ~40% high — the single-phase **regulator tap ratio (~1.05) is not modelled**
  (mapped as a near-ideal jumper). This does **not** propagate downstream, because
  line impedance dominates from 632 on.
- Absolute source-side levels are high because the **IEEE-13 source is intentionally
  very stiff (MVAsc3 = 20 GVA)** — a property of the benchmark, not a bug.

## Findings that shaped the design
1. **IEC voltage factor c.** pandapower applies `c = 1.1` (MV, max) to the source,
   OpenDSS does not, so raw currents differ ~6–10% by convention. The equivalence
   check compares **impedance increments** between buses, which are c-independent.
2. **`Lines.R1()/X1()` are unreliable for matrix-defined linecodes** (return ~0).
   Line Z1 must be derived from the phase matrix (`Zs − Zm`). Fixed.
3. **Transformer impedance — corrected understanding.** An earlier note said the
   transformer getters "return ~0"; that was **wrong**. `Transformers.Xhl()/R()`
   return the correct values (Sub 0.008%, XFM1 2%). The real bug was an over-
   aggressive `max(xhl, 0.1)` **floor** in the adapter, which inflated the near-
   ideal substation transformer 12×. Fixed by using the true %Z
   (`vk = √(vkr² + xhl²)`, floor only at 1e-4) and mapping single-phase regulators
   as near-ideal jumpers.
4. **CORRECTED — no positive-sequence untransposition gap.** An earlier version of
   this note claimed a ~10% "inherent sequence-vs-phase gap" for the 3-phase fault.
   **Verification refuted it** (see `VERIFICATION_seq_vs_phase.md`): a bolted
   3-phase fault excites only positive sequence (I₂ = I₀ = 0), so untransposition
   contributes nothing; a controlled untransposed line matches to **0.000%**. The
   ~10% seen on IEEE-13 was **pre-fault loads** (and caps) that OpenDSS's fault study
   included but pandapower — correctly, per IEC 60909 — neglects. With loads/caps
   neglected on both sides (now the default, `solve_faultstudy`), the line-impedance
   equivalence is **0.00%**. The genuine untransposition effect is a **~15% per-phase
   fault-current spread** (Ia≠Ib≠Ic): IEC 60909 reports one positive-sequence value,
   so a tolerance must be defined against that quantity, not a single phase.

## Remaining work
- **Regulator tap ratio.** Model single-phase regulators with their tap (not a plain
  jumper) so the regulated bus (rg60) matches. Low priority — it does not affect
  downstream feeder buses.
- **Single-phase laterals.** 1-/2-phase lateral buses (611, 652, 645/646) are not
  mapped (pandapower's SC path is three-phase); their fault levels need the
  phase-domain (OpenDSS) route or a sequence reduction.
- **Fault tolerance definition.** Define the acceptance tolerance against the
  **positive-sequence** fault current (attainable tightly), specifying load/cap
  neglect per IEC 60909. Per-phase comparison on untransposed feeders carries an
  inherent ~15% spread and should not be toleranced directly.

## Transformer zero-sequence — resolved
The IEEE-13 SLG initially ran ~35% high. Diagnosis (against OpenDSS's measured
Zsc0) showed the cause was **not** the transformer leakage but pandapower's
zero-sequence **magnetizing branch**: at `mag0_percent = 100`, for the near-ideal
substation transformer the magnetizing shunt was ~0.03 Ω — a low-impedance path to
ground that shorted the line zero-sequence. IEC 60909 neglects magnetizing current,
so setting `mag0` large removes the spurious shunt and the SLG falls to the correct
c-factor agreement. (The line r0/x0 and vector groups were already correct.)

## Unsymmetrical-fault untransposition gap — now measured (FR-5.6 evidence)
The earlier "open question" is answered. Computed engine-independently from the
phase Thevenin matrix (exact phase-domain vs decoupled-sequence, same data):
- 3-phase fault: **0%** untransposition gap (only positive sequence excited).
- SLG fault: a **real** gap — 1.0000 (exactly) on a transposed line, up to ~7% on a
  strongly untransposed line, and **~1.5% on IEEE-13 config-601**. It is
  phase-dependent (one phase high, another low). So untransposition matters for
  unsymmetrical faults but not for the 3-phase fault, and the realistic magnitude on
  a standard distribution config is small (~1–2%).

## Bottom line
The two-engine boundary works and the equivalence check has teeth — it caught a
line-translation bug and a transformer-impedance bug, both now fixed and locked
with asserted tests. On IEEE-13 the adapter's IEC 60909 fault levels now agree with
OpenDSS to ~5% at all mid-feeder three-phase buses. Remaining items (regulator tap,
zero-sequence/LG, single-phase laterals) are clearly scoped.

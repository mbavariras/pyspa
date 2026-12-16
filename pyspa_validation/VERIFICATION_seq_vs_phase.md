# Verification: is a strict 0.5% fault tolerance unattainable on untransposed feeders?

**Outcome: the original finding is NOT supported and should not enter the PRD as
stated.** Careful decomposition shows the ~10% IEEE-13 discrepancy was a modelling
choice (pre-fault loads), not untransposition. Below are the experiments and the
corrected conclusions.

## Claim under test
Earlier note (FINDINGS_iec60909.md, finding 4): "applying IEC 60909 — a
sequence-domain method — to untransposed distribution lines leaves a ~10% residual
versus the phase-domain result… a strict 0.5% tolerance is not physically
attainable." Verified below — and found wrong for 3-phase faults.

## Experiments (all reproducible)
1. **Zs−Zm vs full symmetrical-component transform.** For every IEEE-13 3-phase
   line, `Z1 = Zs − Zm` equals `(A⁻¹ Z_abc A)[1,1]` **exactly**. Because line
   matrices are symmetric (reciprocity), the simple formula is the exact
   positive-sequence impedance — not an approximation. So the line Z1 is not the
   source of any gap.
2. **Untransposed line, no shunt (controlled).** A deliberately untransposed line
   (asymmetric R/X matrix) with zero shunt: the OpenDSS positive-sequence Thevenin
   increment equals the line Z1 to **0.000%**. → **Untransposition creates no gap
   in the positive-sequence (3-phase-symmetric) fault impedance.** This is expected:
   a bolted 3-phase fault excites only positive sequence (I₂ = I₀ = 0), so sequence
   coupling contributes nothing.
3. **Where the IEEE-13 gap comes from.** Disabling pre-fault loads and capacitors
   drives the increment error to **0.0% on every line**:

   | line   | baseline | no caps | no loads | neither |
   |--------|---------:|--------:|---------:|--------:|
   | 650632 | 5.0% | 5.4% | 1.0% | 0.0% |
   | 632670 | 8.5% | 9.3% | 2.4% | 0.0% |
   | 670671 | 11.1% | 12.2% | 3.4% | 0.0% |
   | 671680 | 0.0% | 0.0% | 0.0% | 0.0% |

   The gap is **pre-fault loads** (dominant) plus capacitors, which OpenDSS's
   fault-study includes in its Thevenin but the pandapower IEC 60909 model omits.
   Note: **IEC 60909 specifies neglecting loads** for the standard maximum fault, so
   pandapower is the standard-correct engine here; OpenDSS's fault-study is simply
   more inclusive. A bare dead-end (671680, nothing downstream) matches to 0.0%
   regardless.

## What IS real untransposition physics
4. **Per-phase fault-current spread.** For a 3-phase fault in an untransposed
   network the three phase currents are not equal. On real IEEE-13 config-601 buses:

   | bus | Ia,Ib,Ic (kA) | spread |
   |-----|---------------|-------:|
   | 632 | 11.24 / 10.90 / 9.58 | 15.6% |
   | 671 | 5.79 / 5.47 / 4.90 | 16.7% |
   | 680 | 4.58 / 4.36 / 3.87 | 16.6% |

   IEC 60909 reports a single **positive-sequence** value; a phase-domain tool
   reports three per-phase values. Comparing the IEC value against any one phase
   therefore carries an inherent ~15% spread — this is the genuine untransposition
   effect, and it is about *which quantity you compare*, not engine error.

## Corrected conclusions (for the PRD)
- **3-phase fault, positive sequence:** no untransposition gap. OpenDSS and
  pandapower IEC 60909 agree to <1% when load/shunt treatment matches. **A strict
  tolerance IS attainable for the positive-sequence 3-phase fault current** — the
  earlier ~10% was a load-treatment difference, now understood.
- **Tolerance must name its quantity.** Define it against the **positive-sequence**
  fault current. Comparing positive-sequence to a specific phase current on an
  untransposed feeder carries an inherent ~15% spread (not error).
- **Load treatment must be specified.** Per IEC 60909, neglect pre-fault loads for
  the standard maximum fault (pandapower already does; OpenDSS fault-study does not).
  This convention, not untransposition, drove the IEEE-13 discrepancy.
- **Unsymmetrical faults (SLG/LL): measured.** There I₂/I₀ ≠ 0, so sequence coupling in
  untransposed lines *does* create a genuine phase-vs-sequence gap — now quantified:
  ~0% transposed, ~1.5% on IEEE-13 config-601, up to ~7% strongly untransposed
  (FINDINGS_iec60909.md). The SLG adapter path (Z0 = Zs+2·Zm) is validated
  transformer-free; transformer zero-sequence on real feeders is the remaining item.

## Bottom line
The verification did its job: it caught a wrong finding before it reached the PRD.
Untransposition does not prevent a tight 3-phase fault tolerance. What matters is
(a) specifying the quantity (positive-sequence), (b) matching load/shunt treatment
per IEC 60909, and (c) treating unsymmetrical faults as a separate, still-open
question.

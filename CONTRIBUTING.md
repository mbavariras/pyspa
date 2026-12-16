# Contributing to PySPA

Thanks for your interest. PySPA is a distribution-analysis tool, so correctness of
the physics matters more than anything else here.

## The one firm rule

**The validation harness must stay green, and new analysis must be validated.**

```bash
cd pyspa_validation
python -m pytest
```

If you add or change a calculation (a fault type, an unbalance metric, a distance
trace, a scenario), add a test that checks it against an **independent reference** —
OpenDSS's own explicit faults, its sequence voltages, its EnergyMeter, pandapower,
or a hand-derived value — not merely that the code runs. That is how the existing
48 tests are written; follow the same pattern (see `pyspa_validation/tests/`).

## Development setup

```bash
pip install -r requirements.txt            # full app (incl. GUI)
pip install -r pyspa_validation/requirements.txt   # just to run the harness
```

Run the GUI headless for a quick smoke check:

```bash
cd pyspa
QT_QPA_PLATFORM=offscreen python app.py --render /tmp/shot.png
```

## Project layout

- `pyspa/` — the application. The GUI (`app.py`) is wired to a thin OpenDSS-native
  model (`model.py`) and a fault module (`faults.py`). Keep one canonical model
  (OpenDSS); don't introduce a second copy of network state.
- `pyspa_validation/` — the harness, sample feeders and golden references. New
  feeders are auto-discovered; regenerate golden snapshots with
  `python generate_references.py`.
- `docs/` — findings memos and images.

## Style

- Keep changes focused and the diff readable.
- Match the surrounding code; no large reformatting in a feature PR.
- Be honest about limitations in docstrings and the README rather than papering
  over them — that is the project's house style.

## Reporting issues

Please include the feeder (or a minimal `.dss`), what you expected, what happened,
and your OS / Python / dependency versions.

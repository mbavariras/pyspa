"""Results export for PySPA — CSV tables and a combined analysis report.

Pure functions operating on the Feeder model and computed results, so they are
testable without the GUI. The GUI wires these to File > Export actions.
"""
from __future__ import annotations
import csv
import datetime as _dt


def _write_csv(path, headers, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)
    return path


def export_voltages(feeder, path):
    """Per-phase bus voltage magnitude (p.u.), angle (deg) and %VUF to CSV."""
    vpu = feeder.bus_voltages_pu()
    ang = feeder.bus_angles()
    vuf = feeder.voltage_unbalance()
    rows = []
    for bus, phs in sorted(vpu.items()):
        a = ang.get(bus, {})
        cells = [bus]
        for ph in (1, 2, 3):
            v = phs.get(ph)
            cells.append(f"{v:.4f}" if v is not None else "")
            cells.append(f"{a.get(ph):.2f}" if a.get(ph) is not None else "")
        u = vuf.get(bus)
        cells.append(f"{u:.3f}" if u is not None else "")
        rows.append(cells)
    return _write_csv(path, ["Bus", "Va_pu", "Va_deg", "Vb_pu", "Vb_deg",
                             "Vc_pu", "Vc_deg", "VUF_pct"], rows)


def export_flows(feeder, path):
    """Per-line sending-end flows (kW, kvar) and max phase current (A) to CSV."""
    rows = [[f["name"], f["bus1"], f["bus2"], f"{f['kw']:.2f}",
             f"{f['kvar']:.2f}", f"{f['amps']:.1f}"] for f in feeder.line_flows()]
    return _write_csv(path, ["Line", "From", "To", "kW", "kvar", "Amps"], rows)


def export_faults(bus, fault_rows, path):
    """Fault-study results (one row per fault type) to CSV."""
    rows = [[bus, r["type"], r["phases"], f"{r['ka']:.3f}"] for r in fault_rows]
    return _write_csv(path, ["Bus", "FaultType", "Phases", "I_kA"], rows)


def _md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def export_report(feeder, path, fault_bus=None, fault_rows=None, iec=None, scenario=None):
    """A combined Markdown analysis report: summary, voltages, flows, an optional
    fault study and an optional scenario result. Honest about methods."""
    s = feeder.summary()
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    L = []
    L.append(f"# PySPA analysis report — {s['name']}")
    L.append(f"*Generated {now} · OpenDSS phase-frame power flow*\n")
    L.append("## Summary")
    L.append(f"- Converged: **{s['converged']}**")
    L.append(f"- Buses: {s['buses']} · Lines: {s['lines']}")
    L.append(f"- Losses: {s['losses_kw']:.1f} kW / {s['losses_kvar']:.1f} kvar")
    L.append(f"- Voltage range: {s['vmin']:.4f} – {s['vmax']:.4f} p.u.")
    L.append(f"- Regulator taps: {s['regulator_taps']}\n")

    if getattr(feeder, "edits", None):
        L.append("## Applied changes (edits & proposals)")
        for c in feeder.edits:
            L.append(f"- `{c}`")
        L.append("")

    vpu = feeder.bus_voltages_pu()
    vuf = feeder.voltage_unbalance()
    vrows = [[b,
              f"{p.get(1):.4f}" if p.get(1) is not None else "—",
              f"{p.get(2):.4f}" if p.get(2) is not None else "—",
              f"{p.get(3):.4f}" if p.get(3) is not None else "—",
              f"{vuf.get(b):.2f}" if vuf.get(b) is not None else "—"]
             for b, p in sorted(vpu.items())]
    L.append("## Bus voltages (p.u.) and unbalance")
    L.append(_md_table(["Bus", "Va", "Vb", "Vc", "VUF %"], vrows) + "\n")

    frows = [[f["name"], f["bus1"], f["bus2"], f"{f['kw']:.1f}", f"{f['amps']:.0f}"]
             for f in feeder.line_flows()]
    L.append("## Line flows")
    L.append(_md_table(["Line", "From", "To", "kW", "A"], frows) + "\n")

    if fault_bus and fault_rows:
        L.append(f"## Fault study — bus {fault_bus}")
        frows = [[r["type"], r["phases"], f"{r['ka']:.2f}"] for r in fault_rows]
        L.append(_md_table(["Fault type", "Phases", "I (kA)"], frows))
        note = ("\n*Phase-domain (OpenDSS), worst-phase current; loads and shunt "
                "capacitors neglected per IEC 60909.*")
        if iec and iec.get("ok"):
            note += (f"\n\n*IEC 60909 reference: 3-phase {iec['i3ph_ka']:.2f} kA, "
                     f"SLG {iec['islg_ka']:.2f} kA (positive-sequence, c=1.1).*")
        L.append(note + "\n")

    if scenario:
        L.append("## Scenario analysis")
        L.append("```")
        L.append(scenario)
        L.append("```\n")

    L.append("---")
    L.append("*PySPA — phase-frame distribution analysis (Path 1: OpenDSS model "
             "+ pandapower IEC 60909). Fault currents validated against OpenDSS "
             "explicit faults.*")
    with open(path, "w") as fh:
        fh.write("\n".join(L))
    return path

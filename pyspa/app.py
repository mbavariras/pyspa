"""PySPA — Path-1 desktop application (OpenDSS-native model + PySide6 GUI).

A distribution-analysis workbench built directly on the OpenDSS canonical model.
Load a .dss feeder, solve the phase-frame power flow, browse the model, inspect
per-phase voltages and line flows, and run an IEC 60909 fault study (via the
validated pandapower adapter) at any three-phase bus.

    python app.py [feeder.dss]                       # interactive
    QT_QPA_PLATFORM=offscreen python app.py \
        --render out.png [feeder.dss]                # headless screenshot
"""
from __future__ import annotations
import os
import sys

from PySide6 import QtWidgets, QtGui, QtCore

# Imports work both as an installed package (pyspa.app) and when run in place
# (`python app.py` from inside the package directory).
try:
    from pyspa.model import Feeder
    from pyspa import faults, export
    from pyspa.plots import PlotCanvas
    from pyspa.widgets import (SchematicView, volt_color, PHASE_LABEL,
                               BG, PANEL, GRID, TEXT)
except ImportError:  # run in place, directory on sys.path
    from model import Feeder
    import faults
    import export
    from plots import PlotCanvas
    from widgets import SchematicView, volt_color, PHASE_LABEL, BG, PANEL, GRID, TEXT

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "13Bus", "IEEE13Nodeckt.dss")

STYLE = f"""
QMainWindow, QWidget {{ background:{BG}; color:{TEXT};
    font-family:'DejaVu Sans','Segoe UI',sans-serif; font-size:11px; }}
QDockWidget {{ titlebar-close-icon:none; }}
QDockWidget::title {{ background:{PANEL}; padding:5px 8px; color:#aeb6cc;
    text-transform:uppercase; font-size:9.5px; letter-spacing:1px; }}
QTreeWidget, QTableWidget, QPlainTextEdit, QComboBox {{ background:{PANEL};
    border:1px solid {GRID}; gridline-color:{GRID}; selection-background-color:#2b3a63; }}
QHeaderView::section {{ background:#1b2136; color:#aeb6cc; border:none;
    border-right:1px solid {GRID}; border-bottom:1px solid {GRID}; padding:4px; }}
QToolBar {{ background:{PANEL}; border-bottom:1px solid {GRID}; spacing:4px; padding:3px; }}
QToolButton, QPushButton {{ background:#232a42; border:1px solid {GRID};
    border-radius:4px; padding:5px 11px; color:{TEXT}; }}
QToolButton:hover, QPushButton:hover {{ background:#2c344f; }}
QStatusBar {{ background:{PANEL}; color:#aeb6cc; border-top:1px solid {GRID}; }}
QMenuBar {{ background:{PANEL}; }} QMenuBar::item:selected {{ background:#2c344f; }}
QMenu {{ background:{PANEL}; border:1px solid {GRID}; }}
QMenu::item:selected {{ background:#2c344f; }}
QTabBar::tab {{ background:#1b2136; padding:5px 12px; border:1px solid {GRID}; }}
QTabBar::tab:selected {{ background:{PANEL}; color:#8fd4ff; }}
"""


def _io():
    """Lazy import of the structured-file importer (keeps GUI start independent
    of openpyxl; errors surface only when an import action is used)."""
    try:
        from pyspa import io_import
    except ImportError:
        import io_import
    return io_import


def _f(txt, default=0.0):
    try:
        return float(str(txt).strip())
    except (ValueError, TypeError):
        return default


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.feeder = Feeder()
        self.path = None
        self.solved = False
        self._last_fault = None          # (bus, rows, iec) for export
        self._last_scenario = None        # last scenario text for export
        self.setWindowTitle("PySPA — Distribution Analysis")
        self.resize(1180, 760)

        self.schematic = SchematicView()
        self.schematic.busSelected.connect(self._on_bus_selected)
        self.setCentralWidget(self.schematic)

        self._build_docks()
        self._build_actions()
        self._status = self.statusBar()
        self._set_status("Open a feeder to begin.")

    # ---- layout ---------------------------------------------------------
    def _build_docks(self):
        # model browser (left)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Model"])
        self.tree.itemClicked.connect(self._on_tree_click)
        d1 = self._dock("Model Browser", self.tree, QtCore.Qt.LeftDockWidgetArea)

        # edit panel (left, tabified with browser)
        d2 = self._dock("Edit Model", self._edit_panel(), QtCore.Qt.LeftDockWidgetArea)
        self.tabifyDockWidget(d1, d2)
        # proposals panel (left, tabified)
        d3 = self._dock("Proposals", self._proposals_panel(), QtCore.Qt.LeftDockWidgetArea)
        self.tabifyDockWidget(d1, d3); d1.raise_()

        # results tabs (right)
        tabs = QtWidgets.QTabWidget()
        self.v_table = QtWidgets.QTableWidget(); self.v_table.setColumnCount(5)
        self.v_table.setHorizontalHeaderLabels(["Bus", "Va ∠°", "Vb ∠°", "Vc ∠°", "VUF %"])
        self.v_table.verticalHeader().setVisible(False)
        self.f_table = QtWidgets.QTableWidget(); self.f_table.setColumnCount(5)
        self.f_table.setHorizontalHeaderLabels(["Line", "From", "To", "kW", "A"])
        self.f_table.verticalHeader().setVisible(False)
        tabs.addTab(self.v_table, "Bus Voltages")
        tabs.addTab(self.f_table, "Line Flows")
        tabs.addTab(self._fault_panel(), "Fault Study")
        self.scenario_out = QtWidgets.QPlainTextEdit(); self.scenario_out.setReadOnly(True)
        self.scenario_out.setStyleSheet("font-family:'DejaVu Sans Mono',monospace;")
        tabs.addTab(self.scenario_out, "Scenarios")
        tabs.addTab(self._plots_panel(), "Plots")
        self._results_tabs = tabs
        self._dock("Results", tabs, QtCore.Qt.RightDockWidgetArea, 420)

        # log (bottom)
        self.log = QtWidgets.QPlainTextEdit(); self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self._dock("Log", self.log, QtCore.Qt.BottomDockWidgetArea, height=150)

    def _fault_panel(self):
        w = QtWidgets.QWidget(); lay = QtWidgets.QVBoxLayout(w)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Bus:"))
        self.fault_bus = QtWidgets.QComboBox(); self.fault_bus.setMinimumWidth(110)
        row.addWidget(self.fault_bus)
        self.fault_btn = QtWidgets.QPushButton("Run faults")
        self.fault_btn.clicked.connect(self.run_fault)
        row.addWidget(self.fault_btn); row.addStretch(1)
        lay.addLayout(row)
        self.fault_table = QtWidgets.QTableWidget(); self.fault_table.setColumnCount(3)
        self.fault_table.setHorizontalHeaderLabels(["Fault type", "Phases", "I (kA)"])
        self.fault_table.verticalHeader().setVisible(False)
        lay.addWidget(self.fault_table)
        self.fault_note = QtWidgets.QLabel(""); self.fault_note.setWordWrap(True)
        self.fault_note.setStyleSheet("color:#8fa0c0; font-size:10px;")
        lay.addWidget(self.fault_note)
        return w

    def _dock(self, title, widget, area, width=None, height=None):
        d = QtWidgets.QDockWidget(title, self)
        d.setWidget(widget); d.setObjectName(title)
        if width:
            widget.setMinimumWidth(width)
        if height:
            widget.setMaximumHeight(height)
        self.addDockWidget(area, d)
        return d

    def _build_actions(self):
        tb = self.addToolBar("Main"); tb.setMovable(False)
        mb = self.menuBar()
        fm = mb.addMenu("&File"); am = mb.addMenu("&Analysis"); hm = mb.addMenu("&Help")

        def act(text, slot, menu, tool=False):
            a = QtGui.QAction(text, self); a.triggered.connect(slot)
            menu.addAction(a)
            if tool:
                tb.addAction(a)
            return a

        act("Open feeder…", self.open_dialog, fm, True)
        act("Open IEEE-13 sample", lambda: self.open_file(SAMPLE), fm, True)
        fm.addSeparator()
        im = fm.addMenu("Import")
        act("Feeder from Excel…", lambda: self.import_feeder_dialog("excel"), im)
        act("Feeder from JSON…", lambda: self.import_feeder_dialog("json"), im)
        act("Feeder from CSV folder…", lambda: self.import_feeder_dialog("csv"), im)
        act("Conductor ratings from Excel…", self.import_ratings_dialog, im)
        act("Write Excel template…", self.write_template_dialog, im)
        fm.addSeparator()
        ex = fm.addMenu("Export")
        act("Bus voltages (CSV)…", lambda: self._export("voltages"), ex)
        act("Line flows (CSV)…", lambda: self._export("flows"), ex)
        act("Fault results (CSV)…", lambda: self._export("faults"), ex)
        act("Scenario results (text)…", lambda: self._export("scenario"), ex)
        act("Analysis report (Markdown)…", lambda: self._export("report"), ex)
        fm.addSeparator(); act("Exit", self.close, fm)
        self.solve_act = act("Solve power flow", self.solve, am, True)
        self.fault_act = act("Fault study (selected bus)", self.run_fault, am, True)
        am.addSeparator()
        act("Load-growth sweep", self.run_load_growth, am)
        act("N-1 contingency", self.run_n1, am)
        act("Topology check", self.run_topology_check, am)
        act("Allocate loads to feeder head…", self.run_allocate, am)
        act("DER hosting capacity…", self.run_hosting_capacity, am)
        act("QSTS daily time-series", lambda: self.run_qsts(), am)
        act("QSTS with profiles from CSV…", self.run_qsts_csv, am)
        act("Reliability indices (SAIFI/SAIDI)…", self.run_reliability, am)
        act("Harmonic penetration (voltage THD)…", self.run_harmonics, am)
        act("Protection coordination…", self.run_protection, am)
        act("Arc-flash incident energy…", self.run_arcflash, am)
        act("Voltage sag (fault at bus)…", self.run_voltage_sag, am)
        act("Sag area of vulnerability…", self.run_sag_aov, am)
        act("About", self._about, hm)

    # ---- workflow -------------------------------------------------------
    def open_dialog(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open OpenDSS feeder", HERE, "DSS files (*.dss)")
        if p:
            self.open_file(p)

    def import_feeder_dialog(self, kind="excel"):
        if kind == "csv":
            p = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Import feeder from CSV folder", HERE)
        else:
            flt = {"excel": "Excel (*.xlsx)", "json": "JSON (*.json)"}[kind]
            p, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, f"Import feeder from {kind.upper()}", HERE, flt)
        if not p:
            return
        try:
            feeder = _io().import_feeder(p)         # transpiles to a reusable .dss
        except Exception as e:  # noqa
            self._log(f"! {kind} import failed: {e}"); return
        self._log(f"imported {os.path.basename(os.path.normpath(p))} "
                  f"→ {os.path.basename(feeder.path)}")
        self.open_file(feeder.path)                 # load the generated .dss normally
        self.solve()

    def import_ratings_dialog(self):
        if not self.path:
            self._log("! open or import a feeder first"); return
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import conductor ratings", HERE, "Excel (*.xlsx)")
        if not p:
            return
        try:
            res = _io().apply_ratings_excel(self.feeder, p)
        except Exception as e:  # noqa
            self._log(f"! ratings import failed: {e}"); return
        self.solved = self.feeder.converged
        self._refresh_edit_log(); self._refresh_results()
        self._log(f"ratings: updated {len(res['updated'])} line(s)"
                  + (f", {len(res['missing'])} not found" if res["missing"] else ""))

    def write_template_dialog(self):
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Write Excel feeder template", os.path.join(HERE, "feeder_template.xlsx"),
            "Excel (*.xlsx)")
        if not p:
            return
        try:
            _io().write_excel_template(p)
            self._log(f"wrote template {os.path.basename(p)}")
        except Exception as e:  # noqa
            self._log(f"! template write failed: {e}")

    def open_file(self, path):
        if not os.path.exists(path):
            self._log(f"! not found: {path}"); return
        self.feeder = Feeder().load(path)
        self.path = path; self.solved = False
        self._sel_ref = None
        self._populate_tree()
        self._refresh_edit_log()
        self._populate_proposal_inputs()
        self.schematic.draw(self.feeder, solved=False)
        self._populate_fault_buses()
        self.setWindowTitle(f"PySPA — {os.path.basename(path)}")
        self._log(f"loaded {os.path.basename(path)} "
                  f"({len(self.feeder.buses())} buses, {len(self.feeder.lines())} lines)")
        self._set_status("Loaded. Solve power flow to see results.")

    def solve(self):
        if not self.path:
            self._log("! open a feeder first"); return
        ok = self.feeder.solve(); self.solved = ok
        self._refresh_results()
        s = self.feeder.summary()
        self._log(f"solved: converged={ok}, losses={s['losses_kw']:.1f} kW")

    def _refresh_results(self):
        ok = self.feeder.converged
        self.schematic.draw(self.feeder, solved=ok)
        self._populate_voltages(); self._populate_flows()
        if ok:
            self._refresh_plot()
        s = self.feeder.summary()
        nedit = len(self.feeder.edits)
        vr = (f"V {s['vmin']:.3f}–{s['vmax']:.3f} pu"
              if s['vmin'] is not None else "V n/a (islanded?)")
        self._set_status(
            f"{'converged' if ok else 'DID NOT CONVERGE'}  ·  "
            f"losses {s['losses_kw']:.0f} kW / {s['losses_kvar']:.0f} kvar  ·  "
            f"{vr}  ·  taps {s['regulator_taps']}"
            + (f"  ·  {nedit} edit(s) applied" if nedit else ""))

    def run_fault(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        bus = self.fault_bus.currentText()
        if not bus:
            return
        self._log(f"running phase-domain fault study at {bus} …")
        saved_edits = list(self.feeder.edits)
        rows = faults.phase_domain_faults(self.path, bus, edits=saved_edits)
        # IEC 60909 standardised value for three-phase backbone buses (reference)
        iec = faults.fault_study(bus, master_path=self.path, edits=saved_edits)
        # fault routines leave OpenDSS in fault-study state; restore power flow + edits
        self.feeder.load(self.path)
        self.feeder.edits = saved_edits
        self.feeder.reapply_edits()
        self.feeder.solve()

        self.fault_table.setRowCount(len(rows))
        for r, d in enumerate(rows):
            self.fault_table.setItem(r, 0, QtWidgets.QTableWidgetItem(d["type"]))
            self.fault_table.setItem(r, 1, QtWidgets.QTableWidgetItem(d["phases"]))
            it = QtWidgets.QTableWidgetItem(f"{d['ka']:.2f}")
            it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            self.fault_table.setItem(r, 2, it)
        self.fault_table.resizeColumnsToContents()

        note = ("Phase-domain (OpenDSS), worst-phase current; loads/caps neglected "
                "per IEC 60909. ")
        if iec.get("ok"):
            note += (f"IEC 60909 reference @ {bus}: 3-ph {iec['i3ph_ka']:.2f} kA, "
                     f"SLG {iec['islg_ka']:.2f} kA (positive-sequence, c=1.1). "
                     "Differs from phase-domain by the c-factor and, on untransposed "
                     "lines, the per-phase spread.")
        else:
            note += f"(No IEC 60909 backbone value: {iec['note']}.)"
        self.fault_note.setText(note)
        self._last_fault = (bus, rows, iec)
        self._log(f"fault @ {bus}: {len(rows)} type(s) computed")

    # ---- panels ---------------------------------------------------------
    def _populate_tree(self):
        self.tree.clear()
        for cat, items in self.feeder.elements().items():
            top = QtWidgets.QTreeWidgetItem([f"{cat} ({len(items)})"])
            for nm in items:
                top.addChild(QtWidgets.QTreeWidgetItem([nm]))
            self.tree.addTopLevelItem(top)
        self.tree.expandItem(self.tree.topLevelItem(0))

    def _populate_voltages(self):
        vpu = self.feeder.bus_voltages_pu()
        ang = self.feeder.bus_angles()
        vuf = self.feeder.voltage_unbalance()
        self.v_table.setRowCount(len(vpu))
        for r, (bus, phs) in enumerate(sorted(vpu.items())):
            self.v_table.setItem(r, 0, QtWidgets.QTableWidgetItem(bus))
            for c, ph in ((1, 1), (2, 2), (3, 3)):
                v = phs.get(ph)
                if v is None:
                    it = QtWidgets.QTableWidgetItem("—")
                else:
                    a = ang.get(bus, {}).get(ph)
                    txt = f"{v:.4f}" + (f" ∠{a:+.1f}" if a is not None else "")
                    it = QtWidgets.QTableWidgetItem(txt)
                    it.setBackground(volt_color(v)); it.setForeground(QtGui.QColor("#0b0e17"))
                self.v_table.setItem(r, c, it)
            u = vuf.get(bus)
            uit = QtWidgets.QTableWidgetItem("—" if u is None else f"{u:.2f}")
            if u is not None:
                # IEC guidance: <=2% good, 2-3% marginal, >3% high
                col = "#2e9e5b" if u <= 2 else ("#e0a82e" if u <= 3 else "#d6453d")
                uit.setBackground(QtGui.QColor(col)); uit.setForeground(QtGui.QColor("#0b0e17"))
            uit.setTextAlignment(QtCore.Qt.AlignCenter)
            self.v_table.setItem(r, 4, uit)
        self.v_table.resizeColumnsToContents()

    def _populate_flows(self):
        flows = self.feeder.line_flows()
        self.f_table.setRowCount(len(flows))
        for r, fl in enumerate(flows):
            for c, val in enumerate((fl["name"], fl["bus1"], fl["bus2"],
                                     f"{fl['kw']:.1f}", f"{fl['amps']:.0f}")):
                self.f_table.setItem(r, c, QtWidgets.QTableWidgetItem(val))
        self.f_table.resizeColumnsToContents()

    def _populate_fault_buses(self):
        self.fault_bus.clear()
        # every bus is faultable via the phase-domain route (incl. laterals)
        self.fault_bus.addItems(sorted(self.feeder.buses().keys()))

    # ---- helpers --------------------------------------------------------
    def run_load_growth(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        self._log("running load-growth sweep …")
        r = self.feeder.load_growth_sweep(1.0, 1.5, 0.05, 0.95)
        lines = ["LOAD-GROWTH SWEEP   (limit Vmin >= 0.95)", "=" * 44,
                 f"{'load %':>7}{'losses kW':>12}{'Vmin pu':>10}  status"]
        for row in r["rows"]:
            flag = "" if (row["vmin"] and row["vmin"] >= 0.95) else "  <-- undervoltage"
            conv = "" if row["converged"] else "  NO-CONVERGE"
            vm = f"{row['vmin']:.4f}" if row["vmin"] is not None else "  n/a"
            lines.append(f"{row['mult']*100:6.0f}%{row['losses_kw']:12.1f}{vm:>10}{flag}{conv}")
        fv = r["first_violation"]
        lines.append("")
        lines.append(f"First undervoltage (Vmin < 0.95) at: "
                     + (f"{fv*100:.0f}% load" if fv else "not reached within 150%"))
        if self.feeder.edits:
            lines.append(f"(with {len(self.feeder.edits)} edit/proposal(s) applied)")
        self._show_scenario("\n".join(lines))
        self._refresh_results()

    def run_n1(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        self._log("running N-1 contingency (disable each line) …")
        res = self.feeder.n_minus_1(0.95)
        lines = ["N-1 CONTINGENCY   (disable each line in turn)", "=" * 46,
                 f"{'line':11}{'islanded':>9}{'undervolt':>10}{'maxload%':>9}  buses lost",
                 "(radial feeder: every outage islands its downstream; ranked by load lost)"]
        for r in res:
            buses = ",".join(r["islanded"][:5]) + ("…" if r["n_islanded"] > 5 else "")
            ml = f"{r['max_loading']:.0f}" if r["max_loading"] else "-"
            lines.append(f"{r['line']:11}{r['n_islanded']:>9}{r['n_undervolt']:>10}{ml:>9}  {buses}")
        lines.append("")
        lines.append("Note: line current ratings drive 'maxload%'. IEEE-13 uses OpenDSS's "
                     "default 400 A,\nso loadings there are indicative; real feeders with "
                     "proper ratings give true overloads.")
        self._show_scenario("\n".join(lines))
        self._refresh_results()

    def run_topology_check(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        self._log("running topology check …")
        t = self.feeder.topology_check()
        L = ["TOPOLOGY CHECK  (FR-1.5)", "=" * 46,
             f"source bus: {t['source']}   buses: {t['n_buses']}", ""]
        if t["clean"]:
            L.append("No model topology defects found "
                     "(fully connected, no duplicate element IDs).")
        else:
            L.append("** Model topology issues found: **")
        if t["disconnected_buses"]:
            L.append(f"\nDisconnected buses ({len(t['disconnected_buses'])}) — "
                     "unreachable from source even with every branch in service:")
            L.append("  " + ", ".join(t["disconnected_buses"]))
        if t["duplicate_element_names"]:
            L.append("\nDuplicate element IDs:")
            for cls, names in t["duplicate_element_names"].items():
                L.append(f"  {cls}: {', '.join(names)}")
        # informational / schematic items
        info = []
        if t["switch_islanded_buses"]:
            info.append(f"Islanded by open switches ({len(t['switch_islanded_buses'])}): "
                        + ", ".join(t["switch_islanded_buses"][:12])
                        + ("…" if len(t["switch_islanded_buses"]) > 12 else ""))
        if t["n_loops"]:
            info.append(f"Network is not strictly radial: {t['n_loops']} loop(s) in the "
                        "energised graph (meshed / closed tie — intentional or not).")
        if t["duplicate_coordinates"]:
            info.append(f"Buses sharing coordinates ({len(t['duplicate_coordinates'])} "
                        "group(s)) — will overlap on the schematic: "
                        + "; ".join("=".join(g) for g in t["duplicate_coordinates"][:5]))
        if t["buses_without_coordinates"]:
            info.append(f"Buses without coordinates ({len(t['buses_without_coordinates'])}) "
                        "— not drawn on the schematic: "
                        + ", ".join(t["buses_without_coordinates"][:12])
                        + ("…" if len(t["buses_without_coordinates"]) > 12 else ""))
        if info:
            L.append("\nInformational (not model defects):")
            for s in info:
                L.append("  - " + s)
        self._show_scenario("\n".join(L))
        self._refresh_results()

    def run_allocate(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        base_head = self.feeder._head_kw()
        target, ok = QtWidgets.QInputDialog.getDouble(
            self, "Load allocation",
            f"Feeder-head demand to allocate (kW).\nPresent head ≈ {base_head:.0f} kW:",
            value=round(base_head), min=1.0, max=1e9, decimals=0)
        if not ok:
            return
        pf, ok2 = QtWidgets.QInputDialog.getDouble(
            self, "Load allocation",
            "Target power factor for all loads\n(0 = keep each load's own pf):",
            value=0.0, min=0.0, max=1.0, decimals=3)
        pf = pf if (ok2 and pf > 0) else None
        self._log(f"allocating loads to a {target:.0f} kW head …")
        r = self.feeder.allocate_loads(target, pf=pf)
        if not r.get("ok"):
            self._log(f"! allocation failed: {r.get('note')}"); return
        self.feeder.solve(); self.solved = self.feeder.converged
        self._refresh_edit_log(); self._refresh_results()
        rows = sorted(r["per_load_kw"].items(), key=lambda kv: -kv[1])
        L = ["LOAD ALLOCATION  (FR-2.15)", "=" * 46,
             f"target feeder-head demand : {r['target_head_kw']:.0f} kW",
             f"solved feeder-head demand : {r['final_head_kw']:.1f} kW "
             f"({'converged' if r['converged'] else 'max iters'}, {r['iterations']} iter)",
             f"allocated connected load  : {r['total_connected_kw']:.1f} kW "
             f"across {r['n_loads']} loads"
             + (f"  @ pf {pf}" if pf else "  (each load keeps its pf)"),
             f"network losses            : {self.feeder.summary()['losses_kw']:.1f} kW",
             "", "per-load kW (largest first):"]
        for n, kw in rows[:20]:
            L.append(f"  {n:16} {kw:9.1f}")
        if len(rows) > 20:
            L.append(f"  … and {len(rows) - 20} more")
        self._show_scenario("\n".join(L))
        self._log(f"allocated {r['n_loads']} loads → head {r['final_head_kw']:.0f} kW")

    def run_hosting_capacity(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        buses = sorted(b for b, d in self.feeder.buses().items() if len(d["phases"]) >= 3)
        if not buses:
            self._log("! no three-phase bus for DER"); return
        bus = self.fault_bus.currentText()
        if bus not in buses:
            bus, ok = QtWidgets.QInputDialog.getItem(
                self, "DER hosting capacity", "Connect PV at bus:", buses, 0, False)
            if not ok:
                return
        vmax, ok = QtWidgets.QInputDialog.getDouble(
            self, "DER hosting capacity", "Upper voltage limit (p.u.):",
            value=1.05, min=1.0, max=1.2, decimals=3)
        if not ok:
            return
        self._log(f"sweeping DER hosting capacity at {bus} …")
        r = self.feeder.hosting_capacity(bus, vmax_limit=vmax)
        if not r.get("ok"):
            self._log(f"! {r.get('note')}"); return
        self._refresh_results()
        cap = r["capacity_kw"]
        L = ["DER HOSTING CAPACITY", "=" * 46,
             f"PV connected at bus       : {r['bus']}  (pf {r['pf']})",
             f"upper voltage limit       : {r['vmax_limit']:.3f} pu "
             f"(base Vmax {r['base_vmax']:.4f} @ {r['base_vmax_bus']}"
             + (" — already over limit" if r["base_exceeds_limit"] else "") + ")", ""]
        if cap is not None:
            L.append(f">> Hosting capacity: {cap:.0f} kW  (binding: {r['binding']})")
        else:
            L.append(f">> No overvoltage/thermal limit within {r['max_kw']:.0f} kW "
                     f"(binding: {r['binding']})")
        L += [f"   overvoltage reached at : "
              + (f"{r['overvoltage_kw']:.0f} kW" if r['overvoltage_kw'] is not None else "not in range"),
              f"   reverse power flow at  : "
              + (f"{r['reverse_flow_kw']:.0f} kW (feeder exports)" if r['reverse_flow_kw'] is not None else "not in range"),
              f"   thermal overload at    : "
              + (f"{r['thermal_kw']:.0f} kW" if r['thermal_kw'] is not None
                 else ("not in range" if r["thermal_meaningful"]
                       else f"n/a (base loading {r['base_loading']:.0f}% — ratings default/exceeded)")),
              "", "sweep (PV kW → feeder Vmax, head kW):"]
        rows = r["rows"]
        for row in rows[::max(1, len(rows) // 15)]:
            flag = "  <-- over Vlimit" if row["vmax"] > r["vmax_limit"] else (
                "  <-- exports" if row["head_kw"] < 0 else "")
            L.append(f"  {row['kw']:7.0f}   Vmax {row['vmax']:.4f}@{row['vmax_bus']:<6} "
                     f"head {row['head_kw']:7.0f}{flag}")
        self._show_scenario("\n".join(L))
        self._log(f"hosting capacity @ {bus}: "
                  + (f"{cap:.0f} kW ({r['binding']})" if cap is not None
                     else f"none within {r['max_kw']:.0f} kW"))

    def run_qsts_csv(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        base = os.path.dirname(self.path) if self.path else HERE
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "QSTS profiles CSV (columns: load, [pv], [step_h])", base, "CSV (*.csv)")
        if not p:
            return
        try:
            prof = _io().read_profiles_csv(p)
        except Exception as e:  # noqa
            self._log(f"! profiles CSV failed: {e}"); return
        self.run_qsts(load_shape=prof["load_shape"], pv_shape=prof["pv_shape"],
                      step_h=prof["step_h"], source=os.path.basename(p))

    def run_qsts(self, load_shape=None, pv_shape=None, step_h=1.0, source=None):
        if not self.solved:
            self._log("! solve the power flow first"); return
        self._log("running QSTS time-series …")
        if load_shape is not None:
            r = self.feeder.run_qsts(load_shape=load_shape, pv_shape=pv_shape, step_h=step_h)
        else:
            r = self.feeder.run_qsts()
        if not r.get("ok"):
            self._log(f"! {r.get('note')}"); return
        r["_source"] = source
        self._refresh_results()
        self._last_qsts = r
        if r.get("_source"):
            shapes = f"profiles: {r['_source']}"
        elif load_shape is None and getattr(self.feeder, "qsts_profiles", None):
            shapes = "feeder's imported profiles"
        else:
            shapes = "default load" + (" + PV irradiance" if r['has_pv'] else "") + " shapes"
        L = ["QSTS — TIME-SERIES", "=" * 52,
             f"horizon: {len(r['rows'])} steps @ {r['step_h']}h = {r['horizon_h']:.1f} h   ({shapes})",
             f"peak head demand : {r['peak_head_kw']:.0f} kW   "
             f"min head : {r['min_head_kw']:.0f} kW"
             + ("  (<0 = export)" if r['min_head_kw'] < 0 else ""),
             f"head energy      : {r['head_energy_kwh']:.0f} kWh"
             + (f"   PV energy : {r['pv_energy_kwh']:.0f} kWh" if r['has_pv'] else ""),
             f"voltage range    : {r['vmin_day']:.4f} – {r['vmax_day']:.4f} pu   "
             f"(limits {r['vmin_limit']:.2f}–{r['vmax_limit']:.2f})",
             f"hours in violation: {r['violation_hours']:.1f} h",
             f"asset operations : {r['regulator_ops']} regulator tap(s), "
             f"{r['capacitor_ops']} capacitor switch(es)", "",
             f"{'hour':>5}{'head kW':>10}{'Vmin':>9}{'Vmax':>9}"
             + ("{:>9}".format("PV kW") if r['has_pv'] else "")]
        for row in r["rows"]:
            flag = "  <-- violation" if row["violation"] else ""
            line = (f"{row['hour']:5.0f}{row['head_kw']:10.0f}"
                    f"{row['vmin']:9.4f}{row['vmax']:9.4f}")
            if r["has_pv"]:
                line += f"{row['pv_kw']:9.0f}"
            L.append(line + flag)
        self._show_scenario("\n".join(L))
        # plot the daily head/PV profile
        try:
            self._plot_qsts(r)
        except Exception as e:  # noqa
            self._log(f"(qsts plot skipped: {e})")
        self._log(f"QSTS: peak {r['peak_head_kw']:.0f} kW, "
                  f"{r['violation_hours']:.0f} h in violation")

    def _plot_qsts(self, r):
        ax = self.plot_canvas._new_axes()
        hrs = [row["hour"] for row in r["rows"]]
        ax.plot(hrs, [row["head_kw"] for row in r["rows"]], color="#4a90d9",
                marker="o", ms=3, label="feeder head")
        ax.axhline(0, color="#d6453d", lw=0.8, ls="--", alpha=0.7)
        if r["has_pv"]:
            ax.plot(hrs, [row["pv_kw"] for row in r["rows"]], color="#e0a82e",
                    marker="o", ms=3, label="PV output")
        ax.legend(fontsize=8, facecolor="#161b2c", edgecolor="#2a3350", labelcolor="#e6e9f0")
        self.plot_canvas._style("Hour of day", "Power (kW)", "QSTS daily profile")
        self.plot_canvas.draw()
        idx = self._results_tabs.indexOf(self.plot_canvas.parent())
        # leave the Scenarios tab active (table is the primary view); plot is ready

    def run_reliability(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        lam, ok = QtWidgets.QInputDialog.getDouble(
            self, "Reliability indices", "Line failure rate (interruptions/year per km):",
            value=0.1, min=0.0, max=100.0, decimals=3)
        if not ok:
            return
        rep, ok2 = QtWidgets.QInputDialog.getDouble(
            self, "Reliability indices", "Mean repair time (hours):",
            value=3.0, min=0.0, max=1000.0, decimals=2)
        if not ok2:
            return
        sw, ok3 = QtWidgets.QInputDialog.getDouble(
            self, "Reliability indices",
            "Tie-switch restoration time (hours), 0 = no back-feed:\n"
            "(normally-open lines in the model act as ties)",
            value=0.0, min=0.0, max=1000.0, decimals=2)
        switching = sw if (ok3 and sw > 0) else None
        self._log("computing reliability indices …")
        r = self.feeder.reliability_indices(lambda_per_km=lam, repair_hours=rep,
                                            switching_hours=switching)
        if not r.get("ok"):
            self._log(f"! {r.get('note')}"); return
        backfed = r.get("switching_hours") is not None
        head = (f"radial, {r['n_ties']} tie(s), {r['switching_hours']} h switching"
                if backfed else "radial, no back-feed")
        L = [f"RELIABILITY INDICES  ({head})", "=" * 56,
             f"customers (loads): {r['n_customers']:.0f}   series components: {r['n_components']}",
             f"line failure rate: {r['lambda_per_km']} /yr/km   "
             f"transformer: {r['transformer_lambda']} /yr   repair: {r['repair_hours']} h", "",
             f">> SAIFI = {r['saifi']:.3f} interruptions/customer/year",
             f">> SAIDI = {r['saidi']:.3f} interruption-hours/customer/year",
             f">> CAIDI = {r['caidi']:.3f} hours/interruption", "",
             "top contributors (by SAIDI):"]
        if backfed:
            L.append(f"  {'component':18}{'λ/yr':>8}{'down':>6}{'rest':>6}{'sust':>6}{'SAIDI':>9}")
            for row in r["rows"][:15]:
                L.append(f"  {row['component']:18}{row['lambda']:>8.4f}"
                         f"{row['customers_down']:>6.0f}{row['customers_restorable']:>6.0f}"
                         f"{row['customers_sustained']:>6.0f}{row['saidi_contrib']:>9.4f}")
        else:
            L.append(f"  {'component':18}{'λ/yr':>8}{'cust.down':>10}{'SAIDI':>9}")
            for row in r["rows"][:15]:
                L.append(f"  {row['component']:18}{row['lambda']:>8.4f}"
                         f"{row['customers_down']:>10.0f}{row['saidi_contrib']:>9.4f}")
        self._show_scenario("\n".join(L))
        self._log(f"reliability: SAIFI={r['saifi']:.3f}, SAIDI={r['saidi']:.3f}, "
                  f"CAIDI={r['caidi']:.2f}h")

    def _sag_phases(self):
        kind, ok = QtWidgets.QInputDialog.getItem(
            self, "Voltage sag", "Fault type:",
            ["3-phase", "single-line-to-ground"], 0, False)
        if not ok:
            return None
        return 3 if kind == "3-phase" else 1

    def run_voltage_sag(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        bus = self.fault_bus.currentText()
        if not bus:
            self._log("! pick a fault bus in the Fault Study tab"); return
        ph = self._sag_phases()
        if ph is None:
            return
        self._log(f"computing voltage sag for a fault at {bus} …")
        r = self.feeder.voltage_sag(bus, phases=ph)
        if not r.get("ok"):
            self._log("! sag solve did not converge"); return
        L = ["VOLTAGE SAG  (bolted fault, retained voltage)", "=" * 52,
             f"fault at bus {r['fault_bus']}  ({'3-phase' if r['phases']==3 else 'SLG'})"
             f"   sag threshold {r['sag_threshold']:.2f} pu",
             f"buses sagged below threshold: {r['n_sagged']} of {r['n_buses']}", "",
             f"  {'bus':12}{'retained pu':>12}   sag?"]
        for row in r["rows"]:
            L.append(f"  {row['bus']:12}{row['retained']:>12.3f}   {'SAG' if row['sag'] else ''}")
        self._show_scenario("\n".join(L))
        self._log(f"sag @ {bus}: {r['n_sagged']}/{r['n_buses']} buses below "
                  f"{r['sag_threshold']:.2f} pu, min {r['min_retained']:.3f}")

    def run_sag_aov(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        mon = self.fault_bus.currentText()
        mon, ok = QtWidgets.QInputDialog.getText(
            self, "Sag area of vulnerability", "Monitored (sensitive) bus:", text=mon)
        if not ok or not mon.strip():
            return
        ph = self._sag_phases()
        if ph is None:
            return
        self._log(f"scanning fault locations for the sag seen at {mon} …")
        r = self.feeder.sag_area_of_vulnerability(mon.strip(), phases=ph)
        if not r.get("ok"):
            self._log(f"! {r.get('note', 'could not compute')}"); return
        L = ["SAG AREA OF VULNERABILITY", "=" * 52,
             f"monitored bus: {r['monitor_bus']}  ({'3-phase' if r['phases']==3 else 'SLG'})"
             f"   threshold {r['threshold']:.2f} pu",
             f">> {r['n_vulnerable']} of {r['n_fault_locations']} fault locations "
             f"drag {r['monitor_bus']} below {r['threshold']:.2f} pu "
             f"({r['vulnerable_fraction']*100:.0f}% of the feeder)", "",
             f"  {'fault at':12}{'retained @mon':>14}   vulnerable?"]
        for row in r["rows"]:
            L.append(f"  {row['fault_bus']:12}{row['retained_at_monitor']:>14.3f}"
                     f"   {'YES' if row['vulnerable'] else ''}")
        self._show_scenario("\n".join(L))
        self._log(f"AoV {mon}: {r['n_vulnerable']}/{r['n_fault_locations']} "
                  f"locations vulnerable ({r['vulnerable_fraction']*100:.0f}%)")

    def run_arcflash(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        bus = self.fault_bus.currentText()
        if not bus:
            self._log("! pick a fault bus in the Fault Study tab"); return
        equip, ok = QtWidgets.QInputDialog.getItem(
            self, "Arc-flash (IEEE 1584)", "Equipment class:",
            ["mv_switchgear", "mv_openair", "lv_switchgear", "lv_panel", "cable"],
            0, False)
        if not ok:
            return
        tclr, ok2 = QtWidgets.QInputDialog.getDouble(
            self, "Arc-flash (IEEE 1584)", "Protection clearing (arcing) time (s):",
            value=0.20, min=0.001, max=10.0, decimals=3)
        if not ok2:
            return
        kv, ok3 = QtWidgets.QInputDialog.getDouble(
            self, "Arc-flash (IEEE 1584)", "System voltage (kV, line-to-line):",
            value=11.0, min=0.1, max=15.0, decimals=3)
        if not ok3:
            return
        self._log(f"computing bolted fault current at {bus} …")
        saved = list(self.feeder.edits)
        fr = faults.fault_study(bus, master_path=self.path, edits=saved)
        self.feeder.load(self.path); self.feeder.edits = saved
        self.feeder.reapply_edits(); self.feeder.solve()
        if not fr.get("ok"):
            self._log(f"! fault current unavailable at {bus}: {fr.get('note')}"); return
        r = self.feeder.arc_flash(bolted_ka=fr["i3ph_ka"], voltage_kv=kv,
                                  clearing_s=tclr, equipment=equip)
        if not r.get("ok"):
            self._log(f"! {r.get('note')}"); return
        afb_m = r["arc_flash_boundary_mm"] / 1000.0
        L = ["ARC-FLASH INCIDENT ENERGY  (IEEE 1584-2002)", "=" * 56,
             f"bus {bus}:  bolted {r['bolted_ka']:.2f} kA   arcing {r['arcing_ka']:.2f} kA   "
             f"{r['voltage_kv']:g} kV",
             f"equipment: {r['equipment']}  (gap {r['gap_mm']:g} mm, x={r['x']:g}, "
             f"working dist {r['working_dist_mm']:g} mm)",
             f"clearing time: {r['clearing_s']:.3f} s   "
             f"{'grounded' if r['grounded'] else 'ungrounded'}, {r['config']} electrodes", "",
             f">> incident energy = {r['incident_cal']:.2f} cal/cm²  "
             f"({r['incident_j']:.2f} J/cm²)",
             f">> arc-flash boundary = {r['arc_flash_boundary_mm']:.0f} mm  ({afb_m:.2f} m)",
             f">> PPE category: {r['ppe_category']}"]
        if r["incident_cal"] > 40:
            L.append("   WARNING: energy above 40 cal/cm² — no PPE rated; de-energize to work.")
        self._show_scenario("\n".join(L))
        self._log(f"arc-flash @ {bus}: {r['incident_cal']:.2f} cal/cm², "
                  f"AFB {afb_m:.2f} m, {r['ppe_category']}")

    def run_protection(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        bus = self.fault_bus.currentText()
        if not bus:
            self._log("! pick a fault bus in the Fault Study tab"); return
        example = ("# name, bus, curve, pickup(A), TDS[, interrupt(kA)]\n"
                   "# curves: IEC-SI IEC-VI IEC-EI IEC-LTI IEEE-MI IEEE-VI IEEE-EI DT\n"
                   "sub-relay, 650, IEC-VI, 400, 0.40, 12\n"
                   "recloser, 671, IEC-VI, 200, 0.10, 8")
        text, ok = QtWidgets.QInputDialog.getMultiLineText(
            self, "Protection coordination",
            f"Devices (one per line) — fault at bus {bus}:", example)
        if not ok:
            return
        devices = []
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            parts = [p.strip() for p in ln.split(",")]
            if len(parts) < 5:
                self._log(f"! skipped malformed device line: {ln}"); continue
            try:
                d = {"name": parts[0], "bus": parts[1], "curve": parts[2],
                     "pickup": float(parts[3]), "tds": float(parts[4])}
                if len(parts) >= 6 and parts[5]:
                    d["interrupting_ka"] = float(parts[5])
                devices.append(d)
            except ValueError:
                self._log(f"! skipped malformed device line: {ln}")
        if not devices:
            self._log("! no valid devices given"); return
        self._log(f"computing fault current at {bus} …")
        saved = list(self.feeder.edits)
        fr = faults.fault_study(bus, master_path=self.path, edits=saved)
        self.feeder.load(self.path); self.feeder.edits = saved
        self.feeder.reapply_edits(); self.feeder.solve()
        if not fr.get("ok"):
            self._log(f"! fault current unavailable at {bus}: {fr.get('note')}"); return
        If = fr["i3ph_ka"] * 1000.0
        try:
            r = self.feeder.protection_coordination(devices, fault_current_a=If,
                                                    fault_bus=bus, cti=0.30)
        except ValueError as e:
            self._log(f"! {e}"); return
        if not r.get("ok"):
            self._log(f"! {r.get('note')}"); return

        def ts(t):
            return "no trip" if t == float("inf") else f"{t:.3f}s"
        L = ["PROTECTION COORDINATION  (3-phase fault, IEC 60909)", "=" * 56,
             f"fault at bus {r['fault_bus']}:  {r['fault_current_ka']:.2f} kA   CTI = {r['cti']:.2f} s",
             f"in-path devices (source -> fault): {r['n_devices']}   "
             f"primary (clears first): {r['primary']}", "",
             f"  {'device':14}{'bus':6}{'curve':8}{'pickup':>8}{'TDS':>6}{'t_op':>9}"]
        for d in r["devices"]:
            L.append(f"  {d['name']:14}{d['bus']:6}{d['curve']:8}"
                     f"{d['pickup']:>8.0f}{d['tds']:>6.2f}{ts(d['time']):>9}")
        L += ["", "coordination margins (upstream - downstream, need >= CTI):"]
        for p in r["pairs"]:
            tag = "OK" if p["coordinated"] else "** MISCOORDINATED **"
            L.append(f"  {p['upstream']} -> {p['downstream']}: "
                     f"{ts(p['t_up'])} - {ts(p['t_dn'])} = {p['margin']:+.3f}s   {tag}")
        if r["underrated_devices"]:
            L += ["", f"! interrupting rating below fault current: "
                      f"{', '.join(r['underrated_devices'])}"]
        if not r["pairs"]:
            L += ["", "(single in-path device — nothing to coordinate against)"]
        self._show_scenario("\n".join(L))
        self._log(f"protection: {r['n_devices']} device(s), "
                  f"{r['n_miscoordinated']} miscoordination(s), "
                  f"{len(r['underrated_devices'])} under-rated")

    def run_harmonics(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        tgt, ok = QtWidgets.QInputDialog.getItem(
            self, "Harmonic penetration", "Inject nonlinear harmonics from:",
            ["loads", "PV inverters", "loads + PV"], 0, False)
        if not ok:
            return
        apply_to = {"loads": "loads", "PV inverters": "pv", "loads + PV": "both"}[tgt]
        self._log("running harmonic penetration study …")
        r = self.feeder.run_harmonics(apply_to=apply_to)
        if not r.get("ok"):
            self._log(f"! {r.get('note')}"); return
        spec = "  ".join(f"h{h}:{r['mags'].get(h,0)*100:g}%" for h in r["orders"])
        L = ["HARMONIC PENETRATION  (voltage THD, IEEE 519)", "=" * 56,
             f"sources: {r['n_sources']} {r['apply_to']}   base: {r['base_freq']:.0f} Hz   "
             f"limits: {r['thd_limit']:g}% THD / {r['ihd_limit']:g}% IHD",
             f"injected current spectrum (% of fundamental): {spec}", "",
             f">> worst bus {r['worst_bus']}: THD = {r['worst_thd']:.2f} %",
             f">> buses over the {r['thd_limit']:g}% THD limit: {r['n_thd_exceed']}", "",
             f"  {'bus':10}{'THD%':>7}{'dom':>6}   flags",
             "  " + "-" * 40]
        for row in r["rows"][:20]:
            flag = ("THD>lim " if row["thd_exceeds"] else "") + \
                   ("IHD>lim" if row["ihd_exceeds"] else "")
            L.append(f"  {row['bus']:10}{row['thd']:>7.2f}{('h'+str(row['dominant'])):>6}   {flag}")
        self._show_scenario("\n".join(L))
        # draw the worst bus's spectrum
        worst = next((row for row in r["rows"] if row["bus"] == r["worst_bus"]), None)
        if worst and worst["ihd"]:
            self.plot_canvas.harmonic_spectrum(worst["ihd"], worst["thd"],
                                               worst["bus"], r["ihd_limit"])
        self._log(f"harmonics: worst THD {r['worst_thd']:.2f}% at {r['worst_bus']}, "
                  f"{r['n_thd_exceed']} bus(es) over limit")

    def _show_scenario(self, text):
        self.scenario_out.setPlainText(text)
        self._last_scenario = text
        idx = self._results_tabs.indexOf(self.scenario_out)
        self._results_tabs.setCurrentIndex(idx)

    def _export(self, kind):
        if not self.solved:
            self._log("! solve the power flow first"); return
        filt = {"report": "Markdown (*.md)", "scenario": "Text (*.txt)"}.get(kind, "CSV (*.csv)")
        default = {"voltages": "bus_voltages.csv", "flows": "line_flows.csv",
                   "faults": "fault_results.csv", "scenario": "scenario_results.txt",
                   "report": "analysis_report.md"}[kind]
        base = os.path.dirname(self.path) if self.path else HERE
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export", os.path.join(base, default), filt)
        if not path:
            return
        try:
            if kind == "voltages":
                export.export_voltages(self.feeder, path)
            elif kind == "flows":
                export.export_flows(self.feeder, path)
            elif kind == "faults":
                if not self._last_fault:
                    self._log("! run a fault study first"); return
                bus, rows, _ = self._last_fault
                export.export_faults(bus, rows, path)
            elif kind == "scenario":
                if not self._last_scenario:
                    self._log("! run a scenario first"); return
                with open(path, "w") as fh:
                    fh.write(self._last_scenario)
            elif kind == "report":
                fb, rows, iec = self._last_fault or (None, None, None)
                export.export_report(self.feeder, path, fb, rows, iec,
                                     scenario=self._last_scenario)
            self._log(f"exported {os.path.basename(path)}")
            self._set_status(f"exported {os.path.basename(path)}")
        except Exception as e:  # noqa
            self._log(f"! export failed: {e}")

    def _edit_panel(self):
        w = QtWidgets.QWidget(); lay = QtWidgets.QVBoxLayout(w)
        lay.addWidget(QtWidgets.QLabel("OpenDSS edit  (Type.name property=value):"))
        self.edit_cmd = QtWidgets.QLineEdit()
        self.edit_cmd.setPlaceholderText("e.g.  Load.671 kW=1500")
        self.edit_cmd.returnPressed.connect(self.apply_edit)
        lay.addWidget(self.edit_cmd)
        row = QtWidgets.QHBoxLayout()
        b_apply = QtWidgets.QPushButton("Apply + Solve"); b_apply.clicked.connect(self.apply_edit)
        b_dis = QtWidgets.QPushButton("Disable"); b_dis.clicked.connect(lambda: self._toggle_selected("no"))
        b_en = QtWidgets.QPushButton("Enable"); b_en.clicked.connect(lambda: self._toggle_selected("yes"))
        for b in (b_apply, b_dis, b_en):
            row.addWidget(b)
        lay.addLayout(row)
        lay.addWidget(QtWidgets.QLabel("Applied edits:"))
        self.edit_log_list = QtWidgets.QListWidget()
        lay.addWidget(self.edit_log_list)
        b_rev = QtWidgets.QPushButton("Revert all edits"); b_rev.clicked.connect(self.revert_edits)
        lay.addWidget(b_rev)
        self._sel_ref = None          # currently-selected editable element (Type.name)
        return w

    def apply_edit(self):
        if not self.path:
            self._log("! open a feeder first"); return
        cmd = self.edit_cmd.text().strip()
        ok, msg = self.feeder.edit(cmd)
        if not ok:
            self._log(f"! edit rejected: {msg}"); return
        self.edit_cmd.clear()
        self.feeder.solve(); self.solved = self.feeder.converged
        self._refresh_edit_log(); self._refresh_results()
        self._log(f"applied: {self.feeder.edits[-1]}")

    def _toggle_selected(self, yesno):
        if not self._sel_ref:
            self._log("! select an element in the Model Browser first"); return
        ok, msg = self.feeder.edit(f"{self._sel_ref} enabled={yesno}")
        if not ok:
            self._log(f"! {msg}"); return
        self.feeder.solve(); self.solved = self.feeder.converged
        self._refresh_edit_log(); self._refresh_results()
        self._log(f"{'enabled' if yesno=='yes' else 'disabled'} {self._sel_ref}")

    def revert_edits(self):
        if not self.feeder.edits:
            return
        self.feeder.revert(); self.feeder.solve(); self.solved = self.feeder.converged
        self._refresh_edit_log(); self._refresh_results()
        self._log("reverted all edits")

    def _refresh_edit_log(self):
        self.edit_log_list.clear()
        self.edit_log_list.addItems(self.feeder.edits)

    def _proposals_panel(self):
        w = QtWidgets.QWidget(); lay = QtWidgets.QVBoxLayout(w)
        tabs = QtWidgets.QTabWidget()

        def le(ph=""):
            e = QtWidgets.QLineEdit(); e.setPlaceholderText(ph); return e

        # --- Load ---
        lw = QtWidgets.QWidget(); lf = QtWidgets.QFormLayout(lw)
        self.pl_bus = QtWidgets.QComboBox()
        self.pl_kw = le("kW"); self.pl_kvar = le("kvar")
        self.pl_phase = QtWidgets.QComboBox(); self.pl_phase.addItems(["3-phase", "a", "b", "c"])
        b1 = QtWidgets.QPushButton("Add proposed load"); b1.clicked.connect(self.apply_load_proposal)
        for lbl, wid in [("Bus", self.pl_bus), ("kW", self.pl_kw), ("kvar", self.pl_kvar), ("Phase", self.pl_phase)]:
            lf.addRow(lbl, wid)
        lf.addRow(b1); tabs.addTab(lw, "Load")

        # --- Line ---
        nw = QtWidgets.QWidget(); nf = QtWidgets.QFormLayout(nw)
        self.pn_from = QtWidgets.QComboBox(); self.pn_to = le("new or existing bus")
        self.pn_len = le("length"); self.pn_units = QtWidgets.QComboBox()
        self.pn_units.addItems(["ft", "m", "km", "mi", "kft"])
        self.pn_tmpl = QtWidgets.QComboBox()
        self.pn_x = le("X"); self.pn_y = le("Y")
        b2 = QtWidgets.QPushButton("Add proposed line"); b2.clicked.connect(self.apply_line_proposal)
        for lbl, wid in [("From bus", self.pn_from), ("To bus", self.pn_to), ("Length", self.pn_len),
                         ("Units", self.pn_units), ("Conductor (template line)", self.pn_tmpl),
                         ("New bus X", self.pn_x), ("New bus Y", self.pn_y)]:
            nf.addRow(lbl, wid)
        nf.addRow(b2); tabs.addTab(nw, "Line")

        # --- Cut-in ---
        cw = QtWidgets.QWidget(); cf = QtWidgets.QFormLayout(cw)
        self.pc_line = QtWidgets.QComboBox()
        self.pc_name = le("new bus name"); self.pc_x = le("X"); self.pc_y = le("Y")
        self.pc_la = le("A→X length"); self.pc_lb = le("X→B length")
        self.pc_kw = le("tap kW (opt)"); self.pc_kvar = le("tap kvar (opt)")
        b3 = QtWidgets.QPushButton("Apply cut-in"); b3.clicked.connect(self.apply_cutin_proposal)
        for lbl, wid in [("Line to cut", self.pc_line), ("New bus", self.pc_name),
                         ("New bus X", self.pc_x), ("New bus Y", self.pc_y),
                         ("A→X length", self.pc_la), ("X→B length", self.pc_lb),
                         ("Tap kW", self.pc_kw), ("Tap kvar", self.pc_kvar)]:
            cf.addRow(lbl, wid)
        cf.addRow(b3); tabs.addTab(cw, "Cut-in")

        # --- DER / PV ---
        dw = QtWidgets.QWidget(); df = QtWidgets.QFormLayout(dw)
        self.pd_bus = QtWidgets.QComboBox()
        self.pd_kw = le("kW (nameplate)"); self.pd_pf = le("pf (1=unity)")
        self.pd_phase = QtWidgets.QComboBox(); self.pd_phase.addItems(["3-phase", "a", "b", "c"])
        self.pd_control = QtWidgets.QComboBox()
        self.pd_control.addItems(["none (fixed pf)", "Volt-VAR", "Volt-Watt", "Volt-VAR + Volt-Watt"])
        b4 = QtWidgets.QPushButton("Add proposed DER / PV"); b4.clicked.connect(self.apply_der_proposal)
        for lbl, wid in [("Bus", self.pd_bus), ("kW", self.pd_kw),
                         ("Power factor", self.pd_pf), ("Phase", self.pd_phase),
                         ("Inverter control", self.pd_control)]:
            df.addRow(lbl, wid)
        df.addRow(QtWidgets.QLabel("fixed pf: >0 injects vars (↑V), <0 absorbs (↓rise).\n"
                                   "smart inverter (IEEE 1547): regulates to mitigate rise."))
        df.addRow(b4); tabs.addTab(dw, "DER / PV")

        lay.addWidget(tabs)
        lay.addWidget(QtWidgets.QLabel("Before → after:"))
        self.prop_delta = QtWidgets.QPlainTextEdit(); self.prop_delta.setReadOnly(True)
        self.prop_delta.setMaximumHeight(150); lay.addWidget(self.prop_delta)
        return w

    def _populate_proposal_inputs(self):
        buses = sorted(self.feeder.buses().keys())
        lines = self.feeder.elements().get("Lines", [])
        for c in (self.pl_bus, self.pn_from, self.pd_bus):
            c.clear(); c.addItems(buses)
        self.pn_tmpl.clear(); self.pn_tmpl.addItems(lines)
        self.pc_line.clear(); self.pc_line.addItems(lines)

    def _apply_proposal(self, fn):
        """Run a proposal function returning (ok,msg); show before/after delta."""
        if not self.solved:
            self._log("! solve the power flow first"); return
        before = self.feeder.snapshot()
        ok, msg = fn()
        if not ok:
            self._log(f"! proposal rejected: {msg}"); return
        self.feeder.solve(); self.solved = self.feeder.converged
        after = self.feeder.snapshot()
        self._populate_tree(); self._populate_proposal_inputs()
        self._populate_fault_buses(); self._refresh_edit_log(); self._refresh_results()
        self._show_delta(before, after)
        self._log(f"proposal applied: {msg}")

    def _show_delta(self, b, a):
        def f(x):
            return "n/a" if x is None else f"{x:.4f}"
        hb, ha = b.get("head_kw"), a.get("head_kw")
        lines = [f"losses:  {b['losses_kw']:.1f} → {a['losses_kw']:.1f} kW "
                 f"({a['losses_kw'] - b['losses_kw']:+.1f})",
                 f"Vmin:    {f(b['vmin'])} → {f(a['vmin'])} pu",
                 f"Vmax:    {f(b['vmax'])} → {f(a['vmax'])} pu"]
        if hb is not None and ha is not None:
            rev = "  ← feeder EXPORTS (reverse flow)" if ha < 0 else ""
            lines.append(f"head:    {hb:.0f} → {ha:.0f} kW ({ha - hb:+.0f}){rev}")
        lines.append("")
        # buses that moved most (or new buses)
        moved = []
        for bus, phs in a["voltages"].items():
            bv = b["voltages"].get(bus, {})
            for ph, v in phs.items():
                ov = bv.get(ph)
                if ov is None:
                    moved.append((bus, ph, None, v, 99))
                else:
                    moved.append((bus, ph, ov, v, abs(v - ov)))
        moved.sort(key=lambda t: -t[4])
        lines.append("largest voltage changes:")
        for bus, ph, ov, v, _ in moved[:6]:
            o = "new" if ov is None else f"{ov:.4f}"
            lines.append(f"  {bus}.{ph}: {o} → {v:.4f} pu")
        self.prop_delta.setPlainText("\n".join(lines))

    def apply_load_proposal(self):
        ph = self.pl_phase.currentText()
        phn = None if ph == "3-phase" else {"a": 1, "b": 2, "c": 3}[ph]
        self._apply_proposal(lambda: self.feeder.add_load(
            self.pl_bus.currentText(), _f(self.pl_kw.text()), _f(self.pl_kvar.text()), phn))

    def apply_line_proposal(self):
        xy = None
        if self.pn_x.text() and self.pn_y.text():
            xy = (_f(self.pn_x.text()), _f(self.pn_y.text()))
        units = {"none": 0, "mi": 1, "km": 2, "kft": 3, "m": 4, "ft": 5}[self.pn_units.currentText()]
        self._apply_proposal(lambda: self.feeder.add_line(
            self.pn_from.currentText(), self.pn_to.text().strip(), _f(self.pn_len.text()),
            units, self.pn_tmpl.currentText(), xy))

    def apply_cutin_proposal(self):
        xy = (_f(self.pc_x.text()), _f(self.pc_y.text()))
        self._apply_proposal(lambda: self.feeder.cut_in(
            self.pc_line.currentText(), self.pc_name.text().strip(), xy,
            _f(self.pc_la.text()), _f(self.pc_lb.text()),
            _f(self.pc_kw.text()), _f(self.pc_kvar.text())))

    def apply_der_proposal(self):
        ph = self.pd_phase.currentText()
        phn = None if ph == "3-phase" else {"a": 1, "b": 2, "c": 3}[ph]
        ctrl = {0: None, 1: "voltvar", 2: "voltwatt", 3: "vv_vw"}[self.pd_control.currentIndex()]
        self._apply_proposal(lambda: self.feeder.add_der(
            self.pd_bus.currentText(), _f(self.pd_kw.text()),
            _f(self.pd_pf.text(), 1.0), phn, control=ctrl))

    def _plots_panel(self):
        w = QtWidgets.QWidget(); lay = QtWidgets.QVBoxLayout(w)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Plot:"))
        self.plot_kind = QtWidgets.QComboBox()
        self.plot_kind.addItems(["Voltage profile", "Voltage unbalance (VUF)",
                                 "Voltage heat-map", "Phasor diagram (selected bus)"])
        self.plot_kind.currentIndexChanged.connect(self._refresh_plot)
        row.addWidget(self.plot_kind)
        b = QtWidgets.QPushButton("Save PNG…"); b.clicked.connect(self._save_plot)
        row.addWidget(b); row.addStretch(1)
        lay.addLayout(row)
        self.plot_canvas = PlotCanvas()
        lay.addWidget(self.plot_canvas)
        return w

    def _refresh_plot(self):
        if not self.solved:
            return
        kind = self.plot_kind.currentIndex()
        if kind == 0:
            self.plot_canvas.voltage_profile(
                self.feeder.bus_distances(), self.feeder.bus_voltages_pu())
        elif kind == 1:
            self.plot_canvas.vuf_profile(
                self.feeder.bus_distances(), self.feeder.voltage_unbalance())
        elif kind == 2:
            coords = {b: (d["x"], d["y"]) for b, d in self.feeder.buses().items()
                      if d["x"] or d["y"]}
            edges = [(ln["bus1"], ln["bus2"]) for ln in self.feeder.lines()]
            self.plot_canvas.voltage_heatmap(coords, self.feeder.bus_voltages_pu(), edges)
        else:
            bus = self.fault_bus.currentText() or (
                sorted(self.feeder.buses())[0] if self.feeder.buses() else "")
            self.plot_canvas.phasor_diagram(
                bus, self.feeder.bus_voltages_pu(), self.feeder.bus_angles())

    def _save_plot(self):
        if not self.solved:
            self._log("! solve the power flow first"); return
        base = os.path.dirname(self.path) if self.path else HERE
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save plot", os.path.join(base, "voltage_profile.png"), "PNG (*.png)")
        if path:
            self.plot_canvas.save(path); self._log(f"saved {os.path.basename(path)}")

    def _on_bus_selected(self, bus):
        idx = self.fault_bus.findText(bus)
        if idx >= 0:
            self.fault_bus.setCurrentIndex(idx)
        self._set_status(f"selected bus: {bus}")

    def _on_tree_click(self, item, _col):
        txt = item.text(0)
        parent = item.parent()
        if not parent:
            return
        cat = parent.text(0)
        if cat.startswith("Buses"):
            self.schematic.select(txt); self._on_bus_selected(txt)
            self._sel_ref = None
            return
        typ = {"Lines": "Line", "Transformers": "Transformer", "Loads": "Load",
               "Capacitors": "Capacitor", "Regulators": "RegControl"}.get(
                   cat.split(" ")[0])
        if typ:
            self._sel_ref = f"{typ}.{txt}"
            self.edit_cmd.setText(f"{self._sel_ref} ")
            self.edit_cmd.setFocus()
            self._set_status(f"selected {self._sel_ref} — add 'property=value' and Apply")

    def _log(self, msg):
        self.log.appendPlainText(msg)

    def _set_status(self, msg):
        self._status.showMessage(msg)

    def _about(self):
        QtWidgets.QMessageBox.about(
            self, "About PySPA",
            "PySPA — phase-frame distribution analysis.\n"
            "Path 1: OpenDSS canonical model + PySide6 GUI; "
            "IEC 60909 faults via pandapower adapter.")


def main():
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    render = None
    if "--render" in sys.argv:
        render = sys.argv[sys.argv.index("--render") + 1]
        argv = [a for a in argv if a != render]
    feeder_path = argv[0] if argv else (SAMPLE if os.path.exists(SAMPLE) else None)

    app = QtWidgets.QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    app.processEvents()                 # let docks/central view take their real size
    if feeder_path:
        win.open_file(feeder_path)
        win.solve()

    if render:
        app.processEvents()
        win.grab().save(render)
        print(f"rendered {render}")
        return 0
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

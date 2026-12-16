"""Embedded matplotlib plots for PySPA: voltage-vs-distance and VUF profiles."""
from __future__ import annotations
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

BG = "#0f1320"
PANEL = "#161b2c"
FG = "#e6e9f0"
GRID = "#2a3350"
PHASE_COLOR = {1: "#e0663d", 2: "#3fae5a", 3: "#4a90d9"}   # a, b, c
PHASE_NAME = {1: "A", 2: "B", 3: "C"}


class PlotCanvas(FigureCanvasQTAgg):
    def __init__(self):
        self.fig = Figure(figsize=(5, 3.6), facecolor=PANEL, tight_layout=True)
        super().__init__(self.fig)
        self.ax = self.fig.add_subplot(111)

    def _style(self, xlabel, ylabel, title):
        ax = self.ax
        ax.set_facecolor(BG)
        ax.grid(True, color=GRID, linewidth=0.6, alpha=0.7)
        for s in ax.spines.values():
            s.set_color(GRID)
        ax.tick_params(colors=FG, labelsize=8)
        ax.set_xlabel(xlabel, color=FG, fontsize=9)
        ax.set_ylabel(ylabel, color=FG, fontsize=9)
        ax.set_title(title, color=FG, fontsize=10)

    def clear(self):
        self.ax.clear()

    def voltage_profile(self, dist, vpu, vmin_lim=0.95, vmax_lim=1.05):
        """Scatter of per-phase voltage vs distance from source, with ANSI band."""
        self.ax.clear()
        # ANSI band
        self.ax.axhspan(vmin_lim, vmax_lim, color="#2e9e5b", alpha=0.10)
        self.ax.axhline(vmin_lim, color="#d6453d", lw=0.8, ls="--", alpha=0.8)
        self.ax.axhline(vmax_lim, color="#d6453d", lw=0.8, ls="--", alpha=0.8)
        for ph in (1, 2, 3):
            xs, ys = [], []
            for bus, d in dist.items():
                v = vpu.get(bus, {}).get(ph)
                if v is not None:
                    xs.append(d); ys.append(v)
            if xs:
                self.ax.scatter(xs, ys, s=22, color=PHASE_COLOR[ph],
                                label=f"Phase {PHASE_NAME[ph]}", edgecolors="#0b0e17",
                                linewidths=0.4, zorder=3)
        leg = self.ax.legend(fontsize=8, facecolor=PANEL, edgecolor=GRID, labelcolor=FG)
        self._style("Distance from source (km)", "Voltage (p.u.)",
                    "Voltage profile")
        self.draw()

    def vuf_profile(self, dist, vuf, limit=2.0):
        """Scatter of %VUF vs distance, with the planning limit line."""
        self.ax.clear()
        xs = [dist.get(b, 0.0) for b in vuf]
        ys = [vuf[b] for b in vuf]
        self.ax.axhline(limit, color="#d6453d", lw=0.9, ls="--", alpha=0.85,
                        label=f"{limit:.0f}% limit")
        self.ax.scatter(xs, ys, s=24, color="#e0a82e", edgecolors="#0b0e17",
                        linewidths=0.4, zorder=3)
        self.ax.legend(fontsize=8, facecolor=PANEL, edgecolor=GRID, labelcolor=FG)
        self._style("Distance from source (km)", "VUF (%)",
                    "Voltage unbalance profile")
        self.draw()

    def save(self, path):
        self.fig.savefig(path, facecolor=PANEL, dpi=150, bbox_inches="tight")

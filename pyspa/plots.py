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

    def _new_axes(self):
        """Fresh axes on a cleared figure (also clears any colorbar)."""
        self.fig.clear()
        self.ax = self.fig.add_subplot(111)
        return self.ax

    def voltage_profile(self, dist, vpu, vmin_lim=0.95, vmax_lim=1.05):
        """Scatter of per-phase voltage vs distance from source, with ANSI band."""
        self._new_axes()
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
        self._new_axes()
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

    def phasor_diagram(self, bus, vpu, ang):
        """Three-phase voltage phasors at `bus` drawn from the origin (p.u. length,
        angle = voltage angle). A balanced bus shows three equal arrows ~120°
        apart; unbalance shows as unequal lengths or off-120° angles."""
        import math
        ax = self._new_axes()
        phs = vpu.get(bus, {})
        angs = ang.get(bus, {})
        # reference unit circle
        th = [i * math.pi / 180 for i in range(361)]
        ax.plot([math.cos(t) for t in th], [math.sin(t) for t in th],
                color=GRID, lw=0.8, alpha=0.7)
        mx = 1.0
        for ph in (1, 2, 3):
            v = phs.get(ph)
            if v is None:
                continue
            a = math.radians(angs.get(ph, 0.0))
            re, im = v * math.cos(a), v * math.sin(a)
            mx = max(mx, v)
            ax.annotate("", xy=(re, im), xytext=(0, 0),
                        arrowprops=dict(arrowstyle="-|>", color=PHASE_COLOR[ph], lw=2.2))
            ax.text(re * 1.08, im * 1.08, f"{PHASE_NAME[ph]}  {v:.3f}∠{angs.get(ph,0):+.1f}°",
                    color=PHASE_COLOR[ph], fontsize=8,
                    ha="left" if re >= 0 else "right", va="center")
        lim = mx * 1.25
        ax.set_xlim(-lim, lim); ax.set_ylim(-lim, lim)
        ax.set_aspect("equal")
        ax.axhline(0, color=GRID, lw=0.5, alpha=0.5); ax.axvline(0, color=GRID, lw=0.5, alpha=0.5)
        self._style("Real (p.u.)", "Imag (p.u.)", f"Voltage phasors — bus {bus}")
        self.draw()

    def voltage_heatmap(self, coords, vpu, edges=None):
        """Network heat-map: buses at their (x,y) coordinates coloured by minimum
        phase voltage on a continuous scale, with a colorbar; lines drawn faintly
        for context."""
        ax = self._new_axes()
        if not coords:
            ax.text(0.5, 0.5, "no bus coordinates", color=FG, ha="center",
                    transform=ax.transAxes)
            self._style("", "", "Voltage heat-map"); self.draw(); return
        if edges:
            for b1, b2 in edges:
                if b1 in coords and b2 in coords:
                    ax.plot([coords[b1][0], coords[b2][0]],
                            [coords[b1][1], coords[b2][1]],
                            color=GRID, lw=1.0, alpha=0.6, zorder=1)
        xs, ys, vs, names = [], [], [], []
        for b, (x, y) in coords.items():
            vmin = min(vpu.get(b, {}).values(), default=None)
            if vmin is not None:
                xs.append(x); ys.append(y); vs.append(vmin); names.append(b)
        sc = ax.scatter(xs, ys, c=vs, cmap="RdYlGn", s=60, zorder=3,
                        edgecolors="#0b0e17", linewidths=0.5,
                        vmin=min(vs + [0.95]), vmax=max(vs + [1.05]))
        cb = self.fig.colorbar(sc, ax=ax, fraction=0.045, pad=0.03)
        cb.set_label("Voltage (p.u.)", color=FG, fontsize=9)
        cb.ax.tick_params(colors=FG, labelsize=8)
        cb.outline.set_edgecolor(GRID)
        ax.set_aspect("equal")
        ax.tick_params(left=False, bottom=False, labelleft=False, labelbottom=False)
        self._style("", "", "Voltage heat-map")
        self.draw()

    def harmonic_spectrum(self, ihd, thd, bus, ihd_limit=3.0):
        """Bar chart of individual harmonic distortion (IHD, %) at a bus, with the
        per-harmonic limit line; the title carries the bus THD. `ihd` is
        {order: percent}."""
        ax = self._new_axes()
        orders = sorted(ihd)
        vals = [ihd[h] for h in orders]
        xs = list(range(len(orders)))
        colors = ["#d6453d" if v > ihd_limit else "#4a90d9" for v in vals]
        ax.bar(xs, vals, color=colors, edgecolor="#0b0e17", linewidth=0.5,
               width=0.6, zorder=3)
        ax.axhline(ihd_limit, color="#e0a82e", lw=0.9, ls="--", alpha=0.9,
                   label=f"{ihd_limit:.0f}% IEEE-519 limit")
        ax.set_xticks(xs)
        ax.set_xticklabels([f"h{h}" for h in orders])
        ax.legend(fontsize=8, facecolor=PANEL, edgecolor=GRID, labelcolor=FG)
        self._style("Harmonic order", "Voltage IHD (%)",
                    f"Harmonic spectrum — bus {bus}  (THD {thd:.2f}%)")
        self.draw()

    def save(self, path):
        self.fig.savefig(path, facecolor=PANEL, dpi=150, bbox_inches="tight")

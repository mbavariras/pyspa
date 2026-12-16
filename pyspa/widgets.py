"""PySPA GUI widgets: styling helpers and the selectable feeder schematic."""
from __future__ import annotations
from PySide6 import QtWidgets, QtGui, QtCore

PHASE_LABEL = {1: "A", 2: "B", 3: "C"}

# dark palette
BG = "#0f1320"
PANEL = "#161b2c"
GRID = "#2a3350"
TEXT = "#e6e9f0"


def volt_color(v):
    """ANSI-ish voltage band: green within 3%, amber within 5%, red beyond."""
    if v is None:
        return QtGui.QColor("#5a6072")
    dev = abs(v - 1.0)
    if dev <= 0.03:
        return QtGui.QColor("#2e9e5b")
    if dev <= 0.05:
        return QtGui.QColor("#e0a82e")
    return QtGui.QColor("#d6453d")


class SchematicView(QtWidgets.QGraphicsView):
    """Feeder drawn from OpenDSS bus coordinates; nodes coloured by min phase
    voltage. Buses are clickable and emit busSelected(name)."""

    busSelected = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.setRenderHint(QtGui.QPainter.Antialiasing)
        self.setBackgroundBrush(QtGui.QColor(BG))
        self.scene_ = QtWidgets.QGraphicsScene(self)
        self.setScene(self.scene_)
        self._items = {}          # bus -> ellipse item
        self._pos = {}            # bus -> QPointF
        self._selected = None

    def draw(self, feeder, solved: bool):
        self.scene_.clear()
        self._items.clear()
        self._pos.clear()
        buses = feeder.buses()
        vpu = feeder.bus_voltages_pu() if solved else {}
        coords = {b: (d["x"], d["y"]) for b, d in buses.items() if d["x"] or d["y"]}
        if not coords:
            self.scene_.addText("No bus coordinates in this feeder", ).setDefaultTextColor(QtGui.QColor(TEXT))
            return
        xs = [c[0] for c in coords.values()]; ys = [c[1] for c in coords.values()]
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
        W, H, M = 640, 520, 48
        sx = (W - 2 * M) / (maxx - minx or 1)
        sy = (H - 2 * M) / (maxy - miny or 1)

        def pt(b):
            x, y = coords[b]
            return QtCore.QPointF(M + (x - minx) * sx, H - M - (y - miny) * sy)

        pen = QtGui.QPen(QtGui.QColor(GRID), 2)
        for ln in feeder.lines():
            b1, b2 = ln["bus1"], ln["bus2"]
            if b1 in coords and b2 in coords:
                p1, p2 = pt(b1), pt(b2)
                self.scene_.addLine(p1.x(), p1.y(), p2.x(), p2.y(), pen)

        for b in coords:
            p = pt(b); self._pos[b] = p
            vmin = min(vpu.get(b, {}).values(), default=None)
            col = volt_color(vmin)
            r = 7
            it = self.scene_.addEllipse(p.x() - r, p.y() - r, 2 * r, 2 * r,
                                        QtGui.QPen(QtGui.QColor("#0b0e17"), 1.5),
                                        QtGui.QBrush(col))
            it.setZValue(2); it.setData(0, b); self._items[b] = it
            lbl = self.scene_.addText(b)
            lbl.setDefaultTextColor(QtGui.QColor(TEXT))
            f = lbl.font(); f.setPointSizeF(6.5); lbl.setFont(f)
            lbl.setPos(p.x() + 6, p.y() - 10); lbl.setZValue(3)

        self.scene_.setSceneRect(0, 0, W, H)
        if self._selected in self._items:
            self._highlight(self._selected)
        self.fitInView(self.scene_.sceneRect(), QtCore.Qt.KeepAspectRatio)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.scene_.sceneRect().width():
            self.fitInView(self.scene_.sceneRect(), QtCore.Qt.KeepAspectRatio)

    def _highlight(self, bus):
        for b, it in self._items.items():
            w = 3.0 if b == bus else 1.5
            col = "#ffffff" if b == bus else "#0b0e17"
            it.setPen(QtGui.QPen(QtGui.QColor(col), w))

    def select(self, bus):
        self._selected = bus
        if bus in self._items:
            self._highlight(bus)

    def mousePressEvent(self, ev):
        sp = self.mapToScene(ev.position().toPoint())
        best, bestd = None, 1e9
        for b, p in self._pos.items():
            d = (p - sp).manhattanLength()
            if d < bestd:
                best, bestd = b, d
        if best is not None and bestd < 20:
            self._selected = best
            self._highlight(best)
            self.busSelected.emit(best)
        super().mousePressEvent(ev)

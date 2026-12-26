"""Layers, vias and drawing helpers. All coordinates are in um on a 5 nm grid."""
from __future__ import annotations

import math

import klayout.db as kdb

DBU = 0.005
LAYERS = {
    "nwell": (64, 20), "diff": (65, 20), "tap": (65, 44), "poly": (66, 20),
    "licon": (66, 44), "npc": (95, 20), "nsdm": (93, 44), "psdm": (94, 20),
    "hvi": (75, 20), "hvntm": (125, 20), "li": (67, 20), "mcon": (67, 44),
    "m1": (68, 20), "via1": (68, 44), "m2": (69, 20), "via2": (69, 44),
    "m3": (70, 20), "via3": (70, 44), "m4": (71, 20), "via4": (71, 44), "m5": (72, 20),
    "glass": (76, 20), "rm3": (70, 13), "capm": (89, 44), "boundary": (235, 4),
}
# Markers that keep the PDK's density fill out: diffusion and poly, then metal 1 to 5. Local
# interconnect follows the metal ones.
FILL_BLOCK = ((22, 24), (62, 24), (105, 52), (107, 24), (112, 4), (117, 4))
LABEL = {"m1": (68, 5), "m2": (69, 5), "m3": (70, 5), "m4": (71, 5), "m5": (72, 5)}
PIN = {"m1": (68, 16), "m2": (69, 16), "m3": (70, 16), "m4": (71, 16), "m5": (72, 16)}
# name: lower, upper, size, spacing, margin of the cut inside the drawn overlap
VIAS = {
    "mcon": ("li", "m1", 0.17, 0.19, 0.08),
    "via1": ("m1", "m2", 0.15, 0.17, 0.085),
    "via2": ("m2", "m3", 0.20, 0.20, 0.085),
    "via3": ("m3", "m4", 0.20, 0.20, 0.09),
    "via4": ("m4", "m5", 0.80, 0.80, 0.31),
}
METALS = ("li", "m1", "m2", "m3", "m4", "m5")
PAD = {"m1": 0.32, "m2": 0.37, "m3": 0.5, "m4": 0.5, "m5": 1.6}  # single via pads


def snap(v: float) -> float:
    return round(round(v / DBU) * DBU, 6)


class Canvas:
    """One layout cell with helpers in um."""

    def __init__(self, layout: kdb.Layout, name: str):
        self.layout, self.cell = layout, layout.create_cell(name)

    def rect(self, layer: str, x0: float, y0: float, x1: float, y1: float) -> None:
        x0, x1 = sorted((snap(x0), snap(x1)))
        y0, y1 = sorted((snap(y0), snap(y1)))
        self.cell.shapes(self.layout.layer(*LAYERS[layer])).insert(kdb.DBox(x0, y0, x1, y1))

    def cuts(self, via: str, x0, y0, x1, y1, margin: float | None = None) -> int:
        """Fill an overlap region with as many cuts as fit, centred."""
        _, _, size, space, m = VIAS[via]
        m = m if margin is None else margin
        pitch = size + space

        def grid(a, b):
            n = math.floor((b - a - 2 * m - size + 1e-6) / pitch) + 1
            if n < 1:
                return []
            start = snap((a + b - (n - 1) * pitch - size) / 2)
            return [start + i * pitch for i in range(n)]
        xs, ys = grid(x0, x1), grid(y0, y1)
        if not xs or not ys:
            raise ValueError(f"{via} does not fit in {x1 - x0:.3f} x {y1 - y0:.3f} um")
        for x in xs:
            for y in ys:
                self.rect(via, x, y, x + size, y + size)
        return len(xs) * len(ys)

    def stack(self, lower: str, upper: str, x0, y0, x1, y1) -> None:
        """Vias from lower to upper over a region, with all metals drawn."""
        i, j = METALS.index(lower), METALS.index(upper)
        for k in range(i, j + 1):
            self.rect(METALS[k], x0, y0, x1, y1)
        names = list(VIAS)
        for k in range(i, j):
            self.cuts(names[k], x0, y0, x1, y1)

    def pad(self, lower: str, upper: str, x: float, y: float) -> None:
        """Single-cut stack centred on a point, each metal at its own pad size."""
        i, j = METALS.index(lower), METALS.index(upper)
        for k in range(i, j + 1):
            h = PAD[METALS[k]] / 2
            self.rect(METALS[k], x - h, y - h, x + h, y + h)
        names = list(VIAS)
        for k in range(i, j):
            s = VIAS[names[k]][2] / 2
            self.rect(names[k], x - s, y - s, x + s, y + s)

    def text(self, layer: str, name: str, x: float, y: float) -> None:
        t = kdb.DText(name, kdb.DTrans(kdb.DVector(snap(x), snap(y))))
        self.cell.shapes(self.layout.layer(*LABEL[layer])).insert(t)

    def label(self, layer: str, name: str, x: float, y: float) -> None:
        """Name a net and make it a port of the core."""
        self.text(layer, name, x, y)
        h = 0.07 if layer != "m5" else 0.5
        self.cell.shapes(self.layout.layer(*PIN[layer])).insert(
            kdb.DBox(snap(x - h), snap(y - h), snap(x + h), snap(y + h)))

    def place(self, cell: kdb.Cell, x: float, y: float, rot: int = 0) -> None:
        """Place a cell with its origin at x, y, rotated by quarter turns."""
        self.cell.insert(kdb.DCellInstArray(
            cell.cell_index(), kdb.DTrans(rot, False, snap(x), snap(y))))

    def box(self, layer: str | None = None) -> kdb.DBox:
        if layer is None:
            return self.cell.dbbox()
        return self.cell.dbbox_per_layer(self.layout.layer(*LAYERS[layer]))

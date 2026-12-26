"""The shared row frame and the transmission gates that sit in it.

Every row of the core uses one frame: N devices at the bottom, P devices at the top,
a channel between them. The channel holds the two gate rails on M1, five lanes on M3
(src, d, gi and one sense lane each for src and d) and, next to logic, the M2 tracks."""
from __future__ import annotations

from dataclasses import dataclass

from ..config import SwitchSlice
from . import LayoutError
from .devices import Library
from .geom import Canvas

SD = 0.29        # source/drain strip between two gates
NRAIL = 0.8      # M1 supply rail height
HALF = 0.115     # half width of the generator's M1 strip


@dataclass(frozen=True)
class Frame:
    wn: float
    wp: float

    yn0 = 1.35                        # bottom of the widest N device, top within 6 um of its tap

    @property
    def yn1(self): return self.yn0 + self.wn      # top of every N device
    @property
    def yp0(self): return self.yn1 + 8.0          # bottom of every P device
    @property
    def yp1(self): return self.yp0 + self.wp
    @property
    def sel(self): return self.yn1 + 0.7, self.yn1 + 1.0
    @property
    def selb(self): return self.yp0 - 1.0, self.yp0 - 0.7
    @property
    def src(self): return self.yn1 + 1.15, self.yn1 + 3.05
    @property
    def src_sense(self): return self.yn1 + 3.35, self.yn1 + 3.75
    @property
    def d(self): return self.yn1 + 4.05, self.yn1 + 5.95
    @property
    def d_sense(self): return self.yn1 + 6.25, self.yn1 + 6.65
    @property
    def gi(self): return self.yn1 + 6.95, self.yn1 + 7.35
    @property
    def vsw(self): return self.yp1 + 0.38, self.yp1 + 0.38 + NRAIL
    @property
    def low_tap(self): return self.yp0 - 1.1      # second n-well tap, below the P devices
    @property
    def vss(self): return 0.0, NRAIL
    @property
    def line(self): return self.yp1 + 2.0, self.yp1 + 2.4   # M3 select line
    @property
    def height(self): return self.yp1 + 3.1


def mid(span: tuple[float, float]) -> float:
    return (span[0] + span[1]) / 2


def frame_for(sw: SwitchSlice) -> Frame:
    return Frame(sw.wn, sw.wp)


def rails(c: Canvas, fr: Frame, x0: float, x1: float) -> None:
    """Supply rails on M1. They run through every tile, also beside a DUT."""
    for y0, y1 in (fr.vss, fr.vsw):
        c.rect("m1", x0, y0, x1, y1)


def _tap(c: Canvas, x0, x1, y: float, implant: str, to_metal: bool = True) -> None:
    c.rect("tap", x0, y - 0.205, x1, y + 0.205)
    c.rect(implant, x0 - 0.125, y - 0.33, x1 + 0.125, y + 0.33)
    if to_metal:
        c.cuts("mcon", x0, y - 0.205, x1, y + 0.205, 0.1)
    c.rect("li", x0, y - 0.205, x1, y + 0.205)
    n = int((x1 - x0 - 0.4) / 0.36)
    for i in range(n):
        x = x0 + 0.2 + 0.36 * i
        c.rect("licon", x, y - 0.085, x + 0.17, y + 0.085)


def substrate_tap(c: Canvas, fr: Frame, x0: float, x1: float) -> None:
    _tap(c, x0, x1, mid(fr.vss), "psdm")


def well(c: Canvas, fr: Frame, x0: float, x1: float) -> None:
    """High voltage region: n-well with a tap on both sides of its devices, so that both
    ends of a tall device are near one, substrate tap, implants, HV marker."""
    c.rect("hvi", x0, 0, x1, fr.height)
    c.rect("nwell", x0, fr.low_tap - 0.55, x1, fr.yp1 + 1.6)
    c.rect("nsdm", x0 + 0.2, fr.yn0 - 0.125, x1 - 0.2, fr.yn1 + 0.125)
    # Full width, so that neighbouring blocks merge: the gap must be 0 or 0.7 (hvntm.2).
    c.rect("hvntm", x0, fr.yn0 - 0.185, x1, fr.yn1 + 0.185)
    c.rect("psdm", x0 + 0.2, fr.yp0 - 0.125, x1 - 0.2, fr.yp1 + 0.125)
    substrate_tap(c, fr, x0 + 0.4, x1 - 0.4)
    for y in (mid(fr.vsw), fr.low_tap):
        _tap(c, x0 + 0.4, x1 - 0.4, y, "nsdm", y != fr.low_tap)
    c.rect("li", x0 + 0.115, fr.low_tap - 0.205, x1 - 0.115, fr.low_tap + 0.205)
    c.rect("li", x0 + 0.115, mid(fr.vsw) - 0.205, x1 - 0.115, mid(fr.vsw) + 0.205)
    for x in (x0 + 0.2, x1 - 0.2):        # the lower tap has no rail, local interconnect ties it
        c.rect("li", x - 0.085, fr.low_tap, x + 0.085, mid(fr.vsw))


def gate_contact(c: Canvas, x: float, edge: float, up: bool, l: float) -> tuple[float, float]:
    """Poly contact beyond the diffusion edge. Returns the M1 pad's y range."""
    s = 1 if up else -1
    head = max(l, 0.33) / 2
    c.rect("poly", x - l / 2, edge, x + l / 2, edge + s * 0.55)
    c.rect("poly", x - head, edge + s * 0.2, x + head, edge + s * 0.55)
    y = edge + s * 0.365
    c.rect("licon", x - 0.085, y - 0.085, x + 0.085, y + 0.085)
    c.rect("npc", x - 0.185, y - 0.185, x + 0.185, y + 0.185)
    c.rect("li", x - 0.085, y - 0.165, x + 0.085, y + 0.165)
    c.rect("mcon", x - 0.085, y - 0.085, x + 0.085, y + 0.085)
    c.rect("m1", x - HALF, y - 0.165, x + HALF, y + 0.165)
    return y - 0.165, y + 0.165


@dataclass(frozen=True)
class Gate:
    """Where to connect a transmission gate. x0..x1 spans the device. The a terminal
    has one M2 bar over each device; b is one M2 plate that also crosses the channel."""
    x0: float
    x1: float
    a_n: tuple[float, float]
    a_p: tuple[float, float]
    b_x: tuple[float, float]


def tgate_width(sw: SwitchSlice, m: int) -> float:
    return m * (sw.l + SD) + SD


def tgate(c: Canvas, lib: Library, fr: Frame, sw: SwitchSlice, x: float, m: int,
          swap: bool = False) -> Gate:
    """m slices in parallel. swap crosses the gate rails, for a switch that is on when
    the slot is off."""
    if swap and m != 1:
        raise LayoutError("a crossed switch must have one slice")
    pitch = sw.l + SD
    x1 = x + tgate_width(sw, m)
    lib.place(c, lib.fet(sw.nmos, sw.wn, sw.l, m), x, fr.yn0)
    lib.place(c, lib.fet(sw.pmos, sw.wp, sw.l, m), x, fr.yp0)
    a_n = (fr.yn0 + 0.1, fr.yn0 + 0.44 * sw.wn)
    a_p = (fr.yp1 - 0.48 * sw.wp, fr.yp1 - 0.1)
    b_n = (fr.yn0 + 0.52 * sw.wn, fr.yn1)
    b_p = (fr.yp0, fr.yp1 - 0.52 * sw.wp)
    ax = (x - 0.1, x1 + 0.1)
    bx = (x + pitch - 0.1, x1 + 0.1) if m == 1 else ax
    for y0, y1 in (a_n, a_p):
        c.rect("m2", ax[0], y0, ax[1], y1)
    c.rect("m2", bx[0], b_n[0], bx[1], b_p[1])
    for i in range(m + 1):
        xs = x + SD / 2 + i * pitch
        for y0, y1 in ((a_n, a_p) if i % 2 == 0 else (b_n, b_p)):
            c.rect("m1", xs - 0.16, y0, xs + 0.16, y1)
            c.cuts("via1", xs - 0.16, y0, xs + 0.16, y1, 0.08)
    for i in range(m):
        xg = x + SD + sw.l / 2 + i * pitch
        n0, n1 = gate_contact(c, xg, fr.yn1, True, sw.l)
        p0, p1 = gate_contact(c, xg, fr.yp0, False, sw.l)
        if not swap:
            c.rect("m1", xg - HALF, n0, xg + HALF, fr.sel[1])
            c.rect("m1", xg - HALF, fr.selb[0], xg + HALF, p1)
            continue
        for xj, (y0, y1), rail in ((x - 0.4, (n0, n1), fr.selb), (x - 0.95, (p0, p1), fr.sel)):
            c.rect("m1", xj, y0, xg, y1)
            c.pad("m1", "m2", xj, mid((y0, y1)))
            c.pad("m1", "m2", xj, mid(rail))
            c.rect("m2", xj - 0.16, mid((y0, y1)), xj + 0.16, mid(rail))
    return Gate(x, x1, a_n, a_p, bx)


def join(c: Canvas, x: tuple[float, float], y: tuple[float, float], lower: str, upper: str) -> None:
    c.stack(lower, upper, x[0], y[0], x[1], y[1])


def overlap(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    if hi <= lo:
        raise LayoutError(f"no overlap between {a} and {b}")
    return lo, hi

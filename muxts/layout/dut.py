"""Test devices to the right of a switch block.

The switch block hands over five M3 lanes that end at x: src, d, gi and the sense lanes
of src and d. The sense lanes reach the device by themselves (Kelvin contact). With a
shared path the metal between the switches and a short FET costs more than 1 % of its
current. The drain comes in from the left. The source lane dips below the device and rises on its right,
so that no wide metal lies over the device itself."""
from __future__ import annotations

from ..config import UnitSpec
from ..primitives import FETS
from ..units import SHORT
from . import LayoutError
from .devices import Library
from .geom import Canvas
from .switch import Frame, mid

WELL_GAP = 2.2     # n-well of the switches to anything of the DUT (rule nwell.8 is 2.0)
LANE = 1.9


def request(lib: Library, u: UnitSpec) -> str:
    """Name of the PDK cell for this unit, or "" when it has no device."""
    if u.dnw:
        raise LayoutError("dnw: deep n-well devices are not drawn")
    if u.type == "fet":
        if u.nf != 1 or u.m != 1:
            raise LayoutError(f"{u.model}: only nf = 1, m = 1 FETs are drawn")
        return lib.fet(u.model, u.w, u.l, ring=True)
    if u.type == "res":
        if u.m != 1:
            raise LayoutError(f"{u.model}: only m = 1 resistors are drawn")
        return lib.res(u.model, u.l)
    if u.type == "cap":
        if u.model != "cap_mim_m3_1":
            raise LayoutError(f"{u.model}: only cap_mim_m3_1 is drawn")
        return lib.cap(u.model, u.w, u.l)
    return ""


def place(c: Canvas, lib: Library, fr: Frame, u: UnitSpec, x: float) -> float:
    """Draw the unit's device and its wiring. Returns the right edge."""
    name = request(lib, u)
    if u.type in ("open", "short", "cap"):   # no DC drop to sense
        c.rect("m3", x - 0.5, fr.src[0], x, fr.src_sense[1])
        c.rect("m3", x - 0.5, fr.d[0], x, fr.d_sense[1])
    if u.type == "short":
        x1 = x + 0.35 + SHORT[0]
        gap = (fr.src[1], fr.d[0])
        cut = fr.src[1] + 0.3, fr.src[1] + 0.3 + SHORT[1]
        c.rect("m3", x, fr.src[0], x1, fr.src[1])
        c.rect("m3", x, fr.d[0], x1, fr.d[1])
        c.rect("m3", x + 0.35, gap[0], x + 0.35 + SHORT[0], gap[1])
        c.rect("rm3", x + 0.35, cut[0], x + 0.35 + SHORT[0], cut[1])
        return x1
    if u.type == "open":
        return x
    return {"fet": _fet, "res": _res, "cap": _cap}[u.type](c, lib, fr, u, name, x)


def _top(fr: Frame, y1: float, what: str) -> None:
    if y1 > fr.vsw[0] - 0.4:
        raise LayoutError(f"{what} is too tall for the row")


def _source(c: Canvas, fr: Frame, x: float, ring, y: float, space: float = 0.4) -> tuple[float, float, float]:
    """Bring the source lane under the ring box and up on its right. Returns the M2
    landing area (x0, x1) there and the right edge."""
    top = min(fr.src[1], ring.bottom - space)
    if top - LANE < fr.vss[1] + 0.2:
        raise LayoutError("the device is too tall for the row")
    x0, x1 = ring.right + 0.4, ring.right + 0.4 + LANE
    c.rect("m3", x, top - LANE, x + LANE, fr.src[1])
    c.rect("m3", x, top - LANE, x1, top)
    c.rect("m3", x0, top - LANE, x1, y + 1)
    c.stack("m2", "m3", x0, y - 1, x1, y + 1)
    return x0, x1, x1


def _body(c: Canvas, fr: Frame, li, xc: float) -> None:
    """Tie a substrate ring to the ground rail."""
    y = li.bottom + 0.085
    c.rect("m1", xc - 0.4, 0.2, xc + 0.4, y + 0.115)
    for x in (xc - 0.265, xc + 0.095):
        c.rect("mcon", x, y - 0.085, x + 0.17, y + 0.085)


def _drain(c: Canvas, fr: Frame, x: float, xr: float, y: float) -> None:
    """Drain lane to an M2 landing area left of the ring at xr."""
    c.rect("m3", x, fr.d[0], xr - 0.2, fr.d[1])
    c.stack("m2", "m3", xr - 0.2 - LANE, fr.d[0], xr - 0.2, fr.d[1])


def _sense(c: Canvas, x: float, lane, xv: float, xt: float, yt: float) -> None:
    """M3 from a sense lane, over at xv, to an M2 tap at xt, yt."""
    y = mid(lane)
    c.rect("m3", x, lane[0], xv + 0.15, lane[1])
    c.rect("m3", xv - 0.15, min(y, yt) - 0.15, xv + 0.15, max(y, yt) + 0.15)
    c.rect("m3", min(xv, xt) - 0.15, yt - 0.15, max(xv, xt) + 0.15, yt + 0.15)
    c.pad("m2", "m3", xt, yt)


def _fet(c, lib, fr, u, name, x) -> float:
    cell = lib[name]
    pmos = FETS[u.model].polarity == "p"
    out = cell.dbbox()
    li = cell.dbbox_per_layer(c.layout.layer(67, 20))
    y = mid(fr.d)
    ox, oy = x + WELL_GAP - out.left, round((y - u.w / 2) / 0.005) * 0.005
    c.place(cell, ox, oy)
    ring = li.moved(ox, oy)
    _top(fr, oy + out.top, u.model)
    xd, xs, xg = ox + 0.145, ox + 0.435 + u.l, ox + 0.29 + u.l / 2
    y0, y1 = oy, oy + u.w
    for xc in (xd, xs):
        c.rect("m1", xc - 0.145, y0, xc + 0.145, y1)
        c.cuts("via1", xc - 0.145, y0 + 0.02, xc + 0.145, y1 - 0.02, 0.07)
    _drain(c, fr, x, ring.left, y)
    c.rect("m2", ring.left - 0.4, y0, xd + 0.145, y1)
    s0, _, right = _source(c, fr, x, ring, y)
    c.rect("m2", xs - 0.145, y0, s0 + 0.2, y1)
    # Sense taps on the dead ends of the two strips, above and below the channel.
    xv = ring.left + 0.3
    c.rect("m2", xd - 0.145, y1, xd + 0.145, y1 + 0.36)
    _sense(c, x, fr.d_sense, xv, xd - 0.04, y1 + 0.36)
    c.rect("m2", xs - 0.145, y0 - 0.36, xs + 0.145, y0)
    _sense(c, x, fr.src_sense, xv, xs + 0.04, y0 - 0.36)
    if pmos:   # the n-well ring belongs to the source
        xb = ring.right - 0.085
        h = max(min(u.w / 2, 1.0), 0.25)
        c.rect("m1", xb - 0.16, y - h, xb + 0.16, y + h)
        c.rect("m2", xb - 0.16, y - h, s0 + 0.2, y + h)
        c.cuts("mcon", xb - 0.145, y - h, xb + 0.145, y + h, 0.06)
        c.cuts("via1", xb - 0.16, y - h, xb + 0.16, y + h, 0.08)
    else:
        _body(c, fr, ring, xg)
    yg = max(mid(fr.gi), ring.top + 0.4)
    c.rect("m1", xg - 0.145, y1 + 0.2, xg + 0.145, yg)
    c.pad("m1", "m3", xg, yg)
    c.rect("m3", x, fr.gi[0], x + 0.4, yg + 0.2)
    c.rect("m3", x, yg - 0.2, xg + 0.25, yg + 0.2)
    return max(right, ox + out.right)


def _res(c, lib, fr, u, name, x) -> float:
    cell = lib[name]
    b, y = cell.dbbox(), mid(fr.d)
    ox, oy = x + WELL_GAP + b.top, y - (b.left + b.right) / 2
    oy = round(oy / 0.005) * 0.005
    c.place(cell, ox, oy, 1)               # laid flat
    turn = lambda q: type(q)(ox - q.top, oy + q.left, ox - q.bottom, oy + q.right)
    ring = turn(cell.dbbox_per_layer(c.layout.layer(67, 20)))
    heads = sorted((turn(s.shape().dbbox().transformed(s.dtrans()))
                    for s in cell.begin_shapes_rec(c.layout.layer(68, 20))), key=lambda q: q.left)
    if len(heads) != 2:
        raise LayoutError(f"{name}: expected two contact heads, found {len(heads)}")
    _drain(c, fr, x, ring.left, y)
    s0, _, right = _source(c, fr, x, ring, y, 0.9)
    xv = ring.left + 0.3
    for h, xt, yt, lane in ((heads[0], heads[0].right - 0.2, ring.top + 0.3, fr.d_sense),
                            (heads[1], heads[1].left + 0.2, ring.bottom - 0.3, fr.src_sense)):
        c.rect("m2", xt - 0.16, y, xt + 0.16, yt)
        _sense(c, x, lane, xv, xt, yt)
    for h, (m0, m1) in zip(heads, ((ring.left - 0.4, heads[0].right), (heads[1].left, s0 + 0.2))):
        half = max(h.height() / 2, 0.16)
        c.rect("m1", h.left, y - half, h.right, y + half)
        c.rect("m2", m0, y - half, m1, y + half)
        c.cuts("via1", h.left, y - half, h.right, y + half, 0.08)
    _body(c, fr, ring, ring.left + 1.0)
    return max(right, ox - b.bottom)


def _cap(c, lib, fr, u, name, x) -> float:
    """m equal capacitors side by side. The bottom plate (M3) goes to the source."""
    cell = lib[name]
    b = cell.dbbox()
    m4 = c.layout.layer(71, 20)
    top = max((s.dbbox() for s in cell.each_shape(m4)), key=lambda q: q.width())
    y = max(mid(fr.d), fr.vss[1] + 0.6 + b.height() / 2)
    oy = round((y - b.center().y) / 0.005) * 0.005
    _top(fr, oy + b.top, u.model)
    pitch = b.width() + (2.3 if u.m > 1 else 0)
    xs = [x + LANE + 3.0 + i * pitch - b.left for i in range(u.m)]
    for ox in xs:
        c.place(cell, ox, oy)
    # Rule capm.2b keeps other M3 1.2 away from the bottom plate, and counts metal that
    # touches it. So the source lane gets there on M2.
    p0, p1 = oy + b.bottom + 0.1, oy + b.bottom + 0.1 + min(LANE, b.height() - 0.2)
    tab = xs[0] + b.left - 1.6, xs[0] + b.left - 0.2
    c.stack("m2", "m3", x, fr.src[0], x + LANE, fr.src[1])
    c.rect("m2", x, min(p0, fr.src[0]), x + LANE, max(p1, fr.src[1]))
    c.rect("m2", x, p0, tab[1], p1)
    c.stack("m2", "m3", tab[0], p0, tab[1], p1)
    c.rect("m3", tab[0], p0, xs[-1] + b.left + 1, p1)
    # The drain changes to M4 before it reaches the plate.
    d0, d1 = fr.d
    t = (max(d0, oy + top.bottom), min(d1, oy + top.top))
    c.stack("m3", "m4", x, d0, x + LANE, d1)
    c.rect("m4", x, t[0], xs[0] + top.left + 1, t[1])
    if u.m > 1:
        # Metal 5 links the top plates. Its vias land on tabs beside each plate, because
        # the plate itself is full of capacitor contacts.
        yc = oy + top.center().y
        tabs = [ox + b.left - 1.7 for ox in xs]
        for ox, q in zip(xs, tabs):
            c.rect("m4", q, yc - 1.6, ox + top.left + 1, yc + 1.6)
            c.cuts("via4", q, yc - 1.5, q + 1.4, yc + 1.5, 0.25)
        c.rect("m5", tabs[0] - 0.1, yc - 1.6, tabs[-1] + 1.6, yc + 1.6)
    return xs[-1] + b.right

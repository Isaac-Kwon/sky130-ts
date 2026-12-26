"""The pad block below the core: two rows of probe pads with the ESD protection between them.

One tile per pad column. From the lower pad upwards: its diodes, its series resistor and small
diodes on the left with a supply clamp on the right, then the same mirrored for the upper pad.
Supply buses on M5 run through all tiles: vss over the diodes, vsw on both sides of vdd in the
middle. The way from a lower pad to the core is M4 along the left edge of its tile, between
the upper pads."""
from __future__ import annotations

from .. import esd
from ..config import Config
from .devices import Library
from .geom import Canvas

DEPTH = 112.0                 # from the lower to the upper pad
VSS, VSW, VDD = (3.0, 24.4), (26.0, 50.0), (52.0, 60.0)        # M5 buses, lower half
BAR, BAR_PITCH, BAR0 = 3.4, 5.0, 31.2                          # M2 bars over a clamp
N_X, P_X = 6.1, 52.2          # left ends of the diode strips
STRIPE, STRIPE_PITCH = 3.4, 5.0
PAD_STRIPES, SUPPLY_STRIPES = (0, 2, 4, 6), (1, 3, 5, 7)
VSS_STRIPES = (-1, *PAD_STRIPES)                               # M4 over the upper diode
LANES = {"lower": (0.6, 2.0), "upper": (3.0, 4.4)}             # M4, along the left edge
RING = 0.525                  # from the diffusion of a ringed FET to the middle of its ring
FRAME = 2.0                   # pad metal beyond the glass opening


def _stripe(x0: float, i: int) -> tuple[float, float]:
    return x0 + STRIPE_PITCH * i, x0 + STRIPE_PITCH * i + STRIPE


class Half:
    """Draws one half of a tile in the coordinates of the lower one. The upper is its mirror image."""

    def __init__(self, c: Canvas, lib: Library, x: float, y: float, upper: bool):
        self.c, self.lib, self.x, self.y, self.up = c, lib, x, y, upper

    def _y(self, y0, y1):
        return (self.y + DEPTH - y1, self.y + DEPTH - y0) if self.up else (self.y + y0, self.y + y1)

    def rect(self, layer, x0, y0, x1, y1):
        a, b = self._y(y0, y1)
        self.c.rect(layer, self.x + x0, a, self.x + x1, b)

    def cuts(self, via, x0, y0, x1, y1, margin=None):
        a, b = self._y(y0, y1)
        self.c.cuts(via, self.x + x0, a, self.x + x1, b, margin)

    def stack(self, lower, upper, x0, y0, x1, y1):
        a, b = self._y(y0, y1)
        self.c.stack(lower, upper, self.x + x0, a, self.x + x1, b)

    def place(self, name, x, y, height):
        """height is that of the device's diffusion, needed to find its origin in the mirror image.
        All devices used here look the same upside down, except for the resistor's ends."""
        a, _ = self._y(y, y + height)
        self.lib.place(self.c, name, self.x + x, a)


def tie(h: Half, x0, y0, x1, y1) -> None:
    """M1 on the local interconnect of a guard ring, with contacts."""
    h.rect("m1", x0, y0, x1, y1)
    long_x = x1 - x0 > y1 - y0
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    n = int(((x1 - x0) if long_x else (y1 - y0)) / 0.38) - 1
    for i in range(max(n, 1)):
        d = 0.38 * (i - (max(n, 1) - 1) / 2)
        x, y = (cx + d, cy) if long_x else (cx, cy + d)
        h.rect("mcon", x - 0.085, y - 0.085, x + 0.085, y + 0.085)


def main_diode(h: Half, model: str, x: float, y: float, strips: int, rail_top: float) -> None:
    """A pad diode with M2 and M3 stripes across its strips, in turn from the pad and to the supply."""
    p = model == esd.P_DIODE
    pitch, ring, w = (3.03, 0.515, 2.0) if p else (3.07, 0.535, 2.0)
    h.place(h.lib.diode(model, esd.STRIP_W, esd.STRIP_L, strips), x, y, (strips - 1) * pitch + w)
    top = y + (strips - 1) * pitch + w
    lines = [y - ring + pitch * k for k in range(strips + 1)]
    for q in lines:
        tie(h, x - 0.3, q - 0.2, x + esd.STRIP_L + 0.3, q + 0.2)
    for i in range(8):
        x0, x1 = _stripe(x, i)
        if i in SUPPLY_STRIPES:
            lo, hi, rows = lines[0] - 0.3, rail_top, [(q - 0.2, q + 0.2) for q in lines]
        else:
            lo, hi, rows = -0.5, top, [(y + pitch * k + 0.1, y + pitch * k + w - 0.1) for k in range(strips)]
        h.rect("m2", x0, lo, x1, min(hi, 30.0))     # the clamp's bars begin above
        h.rect("m3", x0, lo, x1, hi)
        for a, b in rows:
            h.cuts("via1", x0, a, x1, b)
        h.cuts("via2", x0, max(lo, lines[0] - 0.3), x1, min(hi, top))


def small_diode(h: Half, model: str, x: float, y: float) -> None:
    h.place(h.lib.diode(model, esd.STRIP_W, esd.SMALL_L, 1), x, y, esd.STRIP_W)


def input_filter(h: Half, up_vdd: bool, length: float, lane: str) -> None:
    """Series resistor and small diodes between y 27 and 51, left of the clamp."""
    rx, ry = 6.8, 27.6                       # resistor: poly body with its ends inside
    h.place(h.lib.res(esd.R_MODEL, length), rx, ry, length + 5.71)
    low = (ry + 0.85, ry + 2.85)
    top = (ry + length + 2.85, ry + length + 4.85)      # M1 on the two ends
    x0, x1 = _stripe(N_X, 0)
    h.rect("m2", x0, 20.0, x1, low[1])                 # from the pad stripe to the lower end
    h.cuts("via1", rx + 0.8, low[0], x1, low[1])
    h.rect("m2", rx + 0.8, top[0], 22.0, top[1])
    h.cuts("via1", rx + 0.8, top[0], rx + 6.4, top[1])
    # Filtered signal: M3 to the lane at the tile's edge
    a, b = LANES[lane]
    h.rect("m3", a, top[0], rx + 6.4, top[1])
    h.cuts("via2", rx + 0.8, top[0], rx + 6.4, top[1])
    h.stack("m3", "m4", a, top[0], b, top[1])
    h.rect("m4", a, top[0], b, top[1] if h.up else DEPTH)
    # Small diodes
    nx, ny, px, py = 17.5, 29.4, 17.5, 35.2
    small_diode(h, esd.N_DIODE, nx, ny)
    small_diode(h, esd.P_DIODE, px, py)
    h.rect("m2", 19.0, ny + 0.1, 22.0, top[1])
    for y in (ny, py):
        h.cuts("via1", 19.0, y + 0.1, 22.0, y + 1.9)
    # n-well ring of the upper diode to its supply
    tie(h, px + 10.515 - 0.2, py - 0.3, px + 10.515 + 0.2, py + 2.3)
    vx = px + 10.515 - 0.2, px + 10.515 + 1.4
    h.rect("m1", vx[0], py + 0.2, vx[1], py + 1.8)
    h.stack("m1", "m3", vx[0], py + 0.2, vx[1], py + 1.8)
    to = (VDD[0], DEPTH / 2 + 0.2) if up_vdd else (40.0, 49.0)
    h.rect("m3", vx[0], py + 0.2, vx[1], to[1] - 0.6)
    h.stack("m3", "m5", vx[0], to[0] + 0.6, vx[0] + 3.0, to[1] - 0.6)
    # Substrate rings to vss
    rail = 27.9, 28.45
    tie(h, nx - 0.735, ny - 0.3, nx - 0.335, ny + 2.3)
    tie(h, rx + 6.87, ry + 0.4, rx + 7.27, ry + 5.0)
    h.rect("m1", rx + 6.87, rail[0] + 0.1, nx - 0.335, rail[1] + 0.25)
    h.rect("m1", nx - 0.735, rail[0] + 0.1, nx - 0.335, ny)
    tie(h, px - 1.565 - 0.2, py - 1.4, px - 1.565 + 0.2, py + 3.4)
    h.rect("m1", px - 1.765, rail[0] + 0.1, px - 1.365, py)
    h.rect("m2", rx + 7.4, rail[0], 50.6, rail[1] + 0.6)
    h.cuts("via1", rx + 7.4, rail[0] + 0.1, nx - 0.4, rail[1] + 0.25, 0.085)
    h.stack("m2", "m4", 47.5, rail[0], 50.6, rail[1] + 1.2)


def pad(c: Canvas, x: float, y: float, side: float) -> None:
    """Probe pad: M5 plate on frames of M4 and M3 with cross bars, open to 77 % density at most."""
    c.rect("m5", x, y, x + side, y + side)
    c.rect("glass", x + FRAME, y + FRAME, x + side - FRAME, y + side - FRAME)
    w = 7.0
    for m in ("m3", "m4"):
        for a in (0.0, side - w):
            c.rect(m, x + a, y, x + a + w, y + side)
            c.rect(m, x, y + a, x + side, y + a + w)
        for k in range(1, 3):
            b = (side - w) * k / 3 + (w - 4.0) / 2
            c.rect(m, x + b, y, x + b + 4.0, y + side)
            c.rect(m, x, y + b, x + side, y + b + 4.0)
    for via in ("via3", "via4"):
        for a in (0.0, side - w):
            c.cuts(via, x + a, y + w, x + a + w, y + side - w, 0.4)
            c.cuts(via, x, y + a, x + side, y + a + w, 0.4)


def clamp(c: Canvas, lib: Library, x: float, y: float, fingers: int, vdd: bool) -> None:
    """Supply clamp under the buses, right half of a tile. Bars on M2, in turn vss and supply."""
    h = Half(c, lib, x, y, False)
    # The big transistor and the capacitor are split in two, so that no diffusion is more than
    # 6 um from a tap. The rings between the halves merge.
    half = fingers // 2
    big = lib.fet_ringed("nfet_g5v0d10v5", esd.FINGER, 0.5, half, both=True)
    bx, by, w = 48.7, 31.0, 0.29 + 0.79 * half
    step = w + 2 * RING + 0.34                          # 0.34: their contacts sit side by side
    width = step + w
    bars = [(BAR0 + BAR_PITCH * k, BAR0 + BAR_PITCH * k + BAR) for k in range(10)]
    vss, sup = bars[0::2], bars[1::2]
    cx0, cy0, cw = bx + width + 2.3, 31.7, 10.58
    cstep = cw + 2 * RING + 0.34
    r0 = cx0 + cstep + cw + 3.1                         # first half of the timing resistor
    for a, b in bars:
        h.rect("m2", 47.3, a, r0 + 1.3, b)

    def strip(x0, x1, lo, hi, rows):
        """M1 with vias to every bar of a kind that it crosses."""
        h.rect("m1", x0, lo, x1, hi)
        for a, b in rows:
            a, b = max(a, lo), min(b, hi)
            if b - a > 0.5:
                h.cuts("via1", x0, a, x1, b, 0.075)

    def ring(cx, lo, hi):
        tie(h, cx - 0.15, lo, cx + 0.15, hi)
        strip(cx - 0.15, cx + 0.15, lo, hi, vss)
    for q in range(2):
        h.place(big, bx + step * q, by, esd.FINGER)
        for k in range(half + 1):
            cx = bx + step * q + 0.145 + 0.79 * k
            strip(cx - 0.15, cx + 0.15, by + 0.05, by + 49.95, sup if k % 2 else vss)
    def merge(x0, y0, y1):                              # close the slit between two rings
        for m in ("tap", "psdm"):
            h.rect(m, x0 + RING, y0, x0 + RING + 0.34, y1)
    merge(bx + w, by - 1.11, by + 51.11)
    for cx in (bx - RING, bx + w + RING, bx + width + RING):
        ring(cx, by + 0.05, by + 49.95)
    gates = (by - 0.41, by - 0.16), (by + 50.16, by + 50.41)

    # Timing: resistor from the supply, MOS capacitor, inverter
    for q in range(2):
        h.place(lib.fet_ringed("nfet_g5v0d10v5", 20.0, 10.0, 1), cx0 + cstep * q, cy0, 20.0)
        for sx in (0.145, 10.435):
            x0 = cx0 + cstep * q + sx
            strip(x0 - 0.15, x0 + 0.15, cy0 + 0.05, cy0 + 19.95, vss)
    merge(cx0 + cw, cy0 - 0.8, cy0 + 21.11)
    for cx in (cx0 - RING, cx0 + cw + RING, cx0 + cstep + cw + RING):
        ring(cx, cy0, cy0 + 19.9)
    h.rect("hvi", bx, by - 1.29, cx0 + 10.0, cy0 + 21.295)        # one high voltage region
    rc = cy0 + 20.15, cy0 + 20.45                       # M1 line over the capacitor's gate contacts
    px, py = cx0 + 1.2, cy0 + 24.0
    nx, ny = px + 6.2, py + 5.0
    h.place(lib.fet_ringed("pfet_g5v0d10v5", 10.0, 0.5, 4), px, py, 10.0)
    h.place(lib.fet_ringed("nfet_g5v0d10v5", 5.0, 0.5, 1), nx, ny, 5.0)
    gate = py + 10.15, py + 10.45
    for k in range(5):
        cx = px + 0.145 + 0.79 * k
        if k % 2:
            h.rect("m1", cx - 0.115, py - 0.6, cx + 0.115, py + 9.95)
        else:
            strip(cx - 0.15, cx + 0.15, py + 0.05, py + 9.95, sup)
    tie(h, px - 0.525 - 0.15, py, px - 0.525 + 0.15, py + 10)
    strip(px - 0.675, px - 0.375, py, py + 10, sup)
    strip(nx - 0.005, nx + 0.295, ny + 0.05, ny + 4.95, vss)
    tie(h, nx - 0.675, ny, nx - 0.375, ny + 5)
    strip(nx - 0.675, nx - 0.375, ny, ny + 5, vss)
    h.rect("m1", nx + 0.82, py - 0.6, nx + 1.05, ny + 4.95)
    trig = py - 0.9, py - 0.6
    h.rect("m1", px + 0.8, trig[0], nx + 1.05, trig[1])
    h.rect("m1", px + 0.5, gate[0], nx + 0.8, gate[1])
    # trig to the gates of the big transistor: around the capacitor's left side
    gx = bx + width + 1.15
    h.rect("m1", gx - 0.15, gates[0][0], gx + 0.15, gates[1][1])
    for a, b in gates:
        h.rect("m1", bx + 0.3, a, gx + 0.15, b)
    h.rect("m1", gx - 0.15, trig[0], px + 0.8, trig[1])
    # rc: capacitor gate, inverter gates, second resistor half
    r1 = r0 + 2.6
    ry, rl = 32.0, 40.0 + 5.71
    for r in (r0, r1):
        h.place(lib.res("res_xhigh_po_0p35", 40.0), r, ry, rl)
    ends = (ry + 0.85, ry + 2.85), (ry + 42.85, ry + 44.85)
    strip(r0 + 0.8, r0 + 1.1, ends[0][0], sup[0][1], sup[:1])
    h.rect("m1", r0 + 0.8, ends[1][0] + 0.5, r1 + 1.1, ends[1][0] + 1.0)
    h.rect("m1", r1 + 0.8, ends[0][0], r1 + 1.1, rc[1])
    h.rect("m1", cx0 + 0.5, rc[0], r1 + 1.1, rc[1])
    tie(h, r0 + 0.06, 36.0, r0 + 0.36, 50.0)
    strip(r0 + 0.06, r0 + 0.36, 36.0, 50.0, vss)
    tie(h, r0 + 0.3, ry + 0.06, r0 + 1.6, ry + 0.36)
    tie(h, r1 + 0.1, ry + 0.06, r1 + 0.6, ry + 0.36)
    h.rect("m1", r0 + 0.3, ry + 0.06, r1 + 0.6, ry + 0.36)
    h.rect("m1", r0 + 0.06, ry + 0.06, r0 + 0.36, 36.0)
    vx = nx + 2.6
    h.rect("m1", vx, rc[0], vx + 0.3, gate[1])
    h.rect("m1", nx + 0.5, gate[0], vx + 0.3, gate[1])

    # Bars to the buses: M3 and M4 stripes. The vss ones on M4 come with every tile.
    lo, hi = 34.2, 77.8
    for i in (*VSS_STRIPES, *SUPPLY_STRIPES):
        a, b = _stripe(P_X, i)
        rows = sup if i in SUPPLY_STRIPES else vss
        h.rect("m3", a, lo, b, hi)
        for q in rows:
            y0, y1 = max(q[0], lo), min(q[1], hi)
            if y1 - y0 > 0.8:
                h.cuts("via2", a, y0, b, y1)
        h.cuts("via3", a, lo, b, hi)
        if rows is sup:
            y0, y1 = (lo, hi) if vdd else (VSW[0] + 0.6, DEPTH - VSW[0] - 0.6)
            h.rect("m4", a, y0, b, y1)
            for y0, y1 in ((VDD,) if vdd else ((34.0, VSW[1]), (DEPTH - VSW[1], DEPTH - 34.0))):
                h.cuts("via4", a, y0 + 0.3, b, y1 - 0.3)


def half_tile(c: Canvas, lib: Library, cfg: Config, x: float, y: float, net: str, upper: bool, side: float) -> None:
    """Pad connection and protection of one pad."""
    h, p = Half(c, lib, x, y, upper), cfg.pads
    edge = (100.0 - side) / 2
    if net == "vss":
        h.rect("m5", edge, -0.5, edge + side, VSS[0] + 0.5)
        return
    for m in ("m3", "m4"):                          # the diodes are wider than the pad
        h.rect(m, N_X, -7.0, P_X + 40.0, 0.0)
    main_diode(h, esd.N_DIODE, N_X, 4.2, p.diode_strips, VSS[1] - 0.2)
    for i in SUPPLY_STRIPES:                       # vss side of the lower diode, straight up to its bus
        a, b = _stripe(N_X, i)
        h.stack("m3", "m5", a, VSS[0] + 0.4, b, VSS[1] - 0.4)
    if net == "vsw":
        for i in SUPPLY_STRIPES:
            a, b = _stripe(P_X, i)
            h.rect("m3", a, -0.5, b, 32.8)
            h.rect("m2", a, -0.5, b, 30.0)
    else:
        main_diode(h, esd.P_DIODE, P_X, 5.4, p.diode_strips, 32.8)
        tie(h, P_X - 1.565 - 0.2, 6.0, P_X - 1.565 + 0.2, 22.0)
        h.rect("m1", 47.5, 8.0, P_X - 1.4, 12.0)
        h.stack("m1", "m4", 47.5, 8.0, 50.4, 12.0)
    for i in SUPPLY_STRIPES:
        a, b = _stripe(P_X, i)
        h.stack("m3", "m5", a, VSW[0] + 0.6, b, 32.8)
    if net == "vdd":
        for i in PAD_STRIPES:
            a, b = _stripe(N_X, i)
            h.rect("m3", a, 20.0, b, DEPTH / 2 - 0.4)
            h.stack("m3", "m5", a, VDD[0] + 0.6, b, DEPTH / 2 - 0.4)
    if esd.filtered(net):
        input_filter(h, net not in esd.SENSE, p.r_input, "upper" if upper else "lower")


def build(cfg: Config, c: Canvas, lib: Library, y: float, x_left: float = 0.0) -> dict[str, tuple[float, float, float]]:
    """Draw the block with the upper edge of the lower pads at y and the first column at x_left.
    Returns where each net is offered to the core: x range and the y from which it is free,
    on M4 for filtered signals, as the pad itself (M3 to M5) for the others."""
    p = cfg.pads
    side = p.opening + 2 * FRAME
    edge = (100.0 - side) / 2
    top = y + DEPTH + side
    out = {}
    upper, lower = esd.pad_rows(cfg)
    width = p.pitch * esd.COLUMNS
    for a, b in (VSS, VSW, VDD, (DEPTH - VSW[1], DEPTH - VSW[0]), (DEPTH - VSS[1], DEPTH - VSS[0])):
        c.rect("m5", x_left, y + a, x_left + width - 4.0, y + b)
    for k in range(esd.COLUMNS):
        x = x_left + p.pitch * k
        for net, up in ((lower[k], False), (upper[k], True)):
            py = y + DEPTH if up else y - side
            pad(c, x + edge, py, side)
            c.text("m5", net, x + 50.0, py + side / 2)
            half_tile(c, lib, cfg, x, y, net, up, side)
            if esd.filtered(net):
                a, b = LANES["upper" if up else "lower"]
                c.rect("m4", x + a, y + DEPTH - 41.5, x + b, top)
                out[net] = (x + a, x + b, top)
            elif up and net not in out:
                out[net] = (x + edge, x + edge + side, top)
        for i in VSS_STRIPES:                      # vss from both buses to the clamp
            a, b = _stripe(P_X, i)
            c.rect("m4", x + a, y + VSS[0] + 0.4, x + b, y + DEPTH - VSS[0] - 0.4)
            for y0, y1 in (VSS, (DEPTH - VSS[1], DEPTH - VSS[0])):
                c.cuts("via4", x + a, y + y0 + 0.4, x + b, y + y1 - 0.4)
        if k in esd.CLAMPS:
            clamp(c, lib, x, y, p.clamp_fingers, esd.CLAMPS[k] == "vdd")
    return out

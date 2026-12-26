"""The whole core, assembled from the configuration.

Bottom to top: level shifters and address buffers, the band with address lines (M3) and
trunks (M5), column decoders, column switches, then the slot rows. Row decoders sit left
of the slots. All rows share one frame, so supply rails and gate lanes line up."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import klayout.db as kdb

from .. import array, cells
from ..config import Config
from ..decoder import bits_for, decoder
from ..spice import Subckt
from . import LayoutError, dut, logic
from .devices import Library
from .geom import Canvas, DBU, FILL_BLOCK, PAD
from .switch import (Frame, frame_for, join, mid, overlap, rails, substrate_tap, tgate,
                     tgate_width, well)

BUS, BUS_GAP = 4.3, 0.4        # M4 force bus
TRUNK, QUIET, M5_GAP = 6.0, 1.7, 1.6
SUPPLY_TRUNK = 4.0
LINE = 0.9                     # pitch of address lines and their risers
TRUNKS = ("df", "sfn", "sfp", "ds", "ss", "g", "vss", "vsw")


@dataclass(frozen=True)
class Tile:
    """x positions shared by every column. Spans are M4 buses unless noted."""
    vss = (0.3, 2.4)
    vsw = (2.8, 4.9)
    col = 5.6                  # column select line
    row_tap = 6.6              # where a slot picks up its row line
    sel_x, selb_x = 8.4, 9.0   # M2 drops from the select logic to the gate rails
    clamp = 10.6
    small: float               # width of a one-slice gate
    force: float               # width of the slot's force switch

    @property
    def g(self): return self.clamp + self.small + 0.7
    @property
    def ss(self): return self.g + self.small + 0.7
    @property
    def ds(self): return self.ss + self.small + 0.7
    @property
    def df(self): return self.ds + self.small + 0.7
    def quiet(self, x): return x - 0.1, x + self.small + 0.1
    def bus(self, i):
        x = self.df - 0.1 + i * (BUS + BUS_GAP)
        return x, x + BUS
    @property
    def right(self):
        """Right edge of the switch block's n-well."""
        return max(self.df + self.force, self.bus(2)[1]) + 0.5
    def lanes(self):
        return {"vss": self.vss, "vsw": self.vsw, "g": self.quiet(self.g),
                "ss": self.quiet(self.ss), "ds": self.quiet(self.ds),
                "df": self.bus(0), "sfn": self.bus(1), "sfp": self.bus(2)}


def tile_for(cfg: Config) -> Tile:
    return Tile(tgate_width(cfg.slice, 1), tgate_width(cfg.slice, cfg.switch.force))


def leaf(sub: Subckt, prefixes: tuple[str, ...]) -> Subckt:
    """The part of a subcircuit whose instance names start with a prefix."""
    s = Subckt(sub.name, sub.ports)
    s.instances = [i for i in sub.instances if i.name[1:].startswith(prefixes)]
    return s


def same(sub: Subckt) -> dict[str, str]:
    """Net map that keeps every net name."""
    return {n: n for i in sub.instances for n in i.nets}


def _supply(c: Canvas, fr: Frame, t: Tile) -> None:
    join(c, t.vss, fr.vss, "m1", "m4")
    join(c, t.vsw, fr.vsw, "m1", "m4")


def _drop(c: Canvas, ys, net: str, x: float, rail: tuple[float, float]) -> None:
    c.rect("m2", x - 0.16, ys[net], x + 0.16, mid(rail))
    c.pad("m1", "m2", x, mid(rail))


def slot(layout, lib: Library, cfg: Config, unit, name: str) -> tuple[Canvas, float]:
    """One slot. Returns the cell and its width up to the DUT's right edge."""
    fr, t, sw = frame_for(cfg.slice), tile_for(cfg), cfg.switch
    c = Canvas(layout, name)
    well(c, fr, 0, t.right)
    sel = cells.select_logic()
    ys = logic.row(c, lib, fr, 0.6, logic.columns(sel, same(sel)),
                   [("col", t.col), ("row", t.row_tap), ("sel", t.sel_x), ("selb", t.selb_x)],
                   order=(("sel", "selb"),))
    c.pad("m2", "m4", t.col, ys["col"])
    c.pad("m2", "m3", t.row_tap, ys["row"])
    c.rect("m3", t.row_tap - 0.15, ys["row"], t.row_tap + 0.15, fr.line[1])
    _drop(c, ys, "sel", t.sel_x, fr.sel)
    _drop(c, ys, "selb", t.selb_x, fr.selb)
    _supply(c, fr, t)

    end = t.right + 0.2
    lanes = {"src": fr.src, "gi": fr.gi, "d": fr.d, "ds": fr.d_sense, "ss": fr.src_sense}
    src = t.bus(1 if unit.source == "sfn" else 2)

    def gate(x, m, bus, b, swap=False):
        g = tgate(c, lib, fr, cfg.slice, x, m, swap)
        for bar in (g.a_n, g.a_p):
            join(c, overlap(bus, (g.x0 - 0.1, g.x1 + 0.1)), bar, "m2", "m4")
        join(c, g.b_x, lanes[b], "m2", "m3")
        return g
    if unit.has_gate:
        x = t.quiet(t.clamp)
        g = gate(t.clamp, 1, x, "src", swap=True)
        c.rect("m4", x[0], g.a_n[0], x[1], g.a_p[1])
        join(c, x, fr.gi, "m3", "m4")
        gate(t.g, sw.gate, t.quiet(t.g), "gi")
        c.rect("m3", x[0], *_y(fr.gi, end))
    gate(t.ss, sw.sense, t.quiet(t.ss), "ss")
    gate(t.ds, sw.sense, t.quiet(t.ds), "ds")
    gate(t.df, sw.force, t.bus(0), "d")
    c.rect("m3", (t.clamp if unit.has_gate else t.df) - 0.1, *_y(fr.src, end))
    c.rect("m3", t.df - 0.1, *_y(fr.d, end))
    # The sense switches meet the force path only at the device.
    c.rect("m3", t.ss - 0.1, *_y(fr.src_sense, end))
    c.rect("m3", t.ds - 0.1, *_y(fr.d_sense, end))
    join(c, src, fr.src, "m3", "m4")
    last = t.df + t.force
    for net, rail in ((t.sel_x, fr.sel), (t.selb_x, fr.selb)):
        c.rect("m1", net - 0.16, rail[0], last, rail[1])
    right = dut.place(c, lib, fr, unit.spec, end)
    if cfg.pads.enabled:                    # the chip is filled for density, but not at the devices
        for key in FILL_BLOCK:
            c.cell.shapes(layout.layer(*key)).insert(kdb.DBox(end - 0.2, 0.0, right + 0.5, fr.height))
    return c, right


def _y(lane, x1):
    """Rest of a rect call: y0, x1, y1."""
    return lane[0], x1, lane[1]


def _logic_tile(c, lib, fr, x, sub, prefixes, ext, order=()):
    part = leaf(sub, prefixes)
    cols = logic.columns(part, same(part))
    ys = logic.row(c, lib, fr, x, cols, ext, order)
    return ys, x + logic.width(cols)


@dataclass
class Core:
    layout: kdb.Layout
    cell: kdb.Cell
    width: float
    height: float
    pitches: list[float]
    x0: float
    y0: float
    row_height: float


def build(cfg: Config, workdir: Path, only: list[int] | None = None) -> Core:
    """The whole core. With `only`, slots outside those columns are left out. That
    keeps extracted netlists small; such a core is for simulation, not for use."""
    layout = kdb.Layout()
    layout.dbu = DBU
    lib = Library(layout, Path(workdir) / "devices")
    fr, t = frame_for(cfg.slice), tile_for(cfg)
    rows, ncols = cfg.array.rows, cfg.array.cols
    H = fr.height
    if max(cfg.switch.sense, cfg.switch.gate) != 1:
        raise LayoutError("sense and gate switches are drawn with one slice only")
    if cfg.switch.force < 8:
        raise LayoutError("switch.force below 8 slices is not drawn")

    ss = array.slots(cfg)
    for s in ss:
        dut.request(lib, s.unit.spec)
    lib.generate()

    # Slots
    slot_cells, right = {}, {}
    for s in ss:
        key = s.unit.dut_name()
        if key not in slot_cells:
            slot_cells[key], right[key] = slot(layout, lib, cfg, s.unit, "slot_" + key)
    cs_w = tgate_width(cfg.slice, cfg.switch.column)
    riser = (t.right + 0.4, t.right + 0.4 + 5.0)       # trunk side of the column switch
    cs_x = riser[1] - cs_w
    if cs_x < t.clamp:
        cs_x = t.clamp
    foot = max(riser[1], cs_x + cs_w + 0.6)
    pitch = [max([foot] + [right[ss[c * rows + r].unit.dut_name()] for r in range(rows)])
             + dut.WELL_GAP for c in range(ncols)]

    dec = decoder(rows, ncols)
    rb, cb = bits_for(rows), bits_for(ncols)
    lits = [f"a{i}{k}" for i in range(rb + cb) for k in "bt"] + ["en"]
    row_lits = [f"a{i}{k}" for i in range(rb) for k in "bt"] + ["en"]
    row_x = {n: 5.6 + LINE * i for i, n in enumerate(row_lits)}
    top = Canvas(layout, cfg.name)

    # Vertical plan
    y_lines = {n: H + 1.0 + LINE * i for i, n in enumerate(lits)}
    y = y_lines[lits[-1]] + 1.6
    trunk = {}
    for n in TRUNKS:
        h = TRUNK if n in ("df", "sfn", "sfp") else SUPPLY_TRUNK if n in ("vss", "vsw") else QUIET
        trunk[n] = (y, y + h)
        y += h + M5_GAP
    y_dec, y_sw = y, y + H
    y_rows = [y_sw + H * (r + 1) for r in range(rows)]
    y_top = y_rows[-1] + H

    # Row decoders
    decs, dec_w = [], 0.0
    for r in range(rows):
        c = Canvas(layout, f"rowdec{r}")
        part = leaf(dec, (f"row{r}_",))
        cols = logic.columns(part, same(part))
        w = max(0.6 + logic.width(cols), max(row_x.values()) + 0.6) + 0.6
        used = [n for n in row_lits if n in same(part)]
        out = w - 0.5
        ys = logic.row(c, lib, fr, 0.6, cols, [(n, row_x[n]) for n in used] + [(f"row{r}", out)])
        for n in used:
            c.pad("m2", "m4", row_x[n], ys[n])
        c.pad("m2", "m3", out, ys[f"row{r}"])
        c.rect("m3", out - 0.15, ys[f"row{r}"], out + 0.15, fr.line[1])
        _supply(c, fr, t)
        dec_w = max(dec_w, w + 0.6)
        decs.append(c)
    for r, c in enumerate(decs):
        well(c, fr, 0, dec_w)
        top.place(c.cell, 0, y_rows[r])
    x_cols = [dec_w + sum(pitch[:c]) for c in range(ncols)]
    x_end = x_cols[-1] + pitch[-1]

    # Column decoders and column switches
    dfc = t.bus(0)
    for k in range(ncols):
        x0 = x_cols[k]
        c = Canvas(layout, f"coldec{k}")
        part = leaf(dec, (f"col{k}_",))
        cols = logic.columns(part, same(part))
        w = 0.6 + logic.width(cols) + 0.4
        used = [n for n in lits if n in same(part)]
        free = [t.row_tap + LINE * i for i in range(len(used))]
        if used and free[-1] + 0.6 > t.quiet(t.g)[0]:
            raise LayoutError("too many column address bits for the column decoder's risers")
        ext = list(zip(used, free))
        ys = logic.row(c, lib, fr, 0.6, cols, ext + [(f"col{k}", t.col)])
        well(c, fr, 0, max(w, t.selb_x))
        _supply(c, fr, t)
        c.pad("m2", "m4", t.col, ys[f"col{k}"])
        for n, x in ext:
            c.pad("m2", "m4", x, ys[n])
            top.rect("m4", x0 + x - 0.25, y_lines[n] - 0.25, x0 + x + 0.25, y_dec + ys[n])
            top.pad("m3", "m4", x0 + x, y_lines[n])
        top.place(c.cell, x0, y_dec)
        top.rect("m4", x0 + t.col - 0.25, y_dec + ys[f"col{k}"], x0 + t.col + 0.25, y_top)

    c = Canvas(layout, "colswitch")
    cs = cells.column_switch(cfg.slice, cfg.switch.column)
    part = leaf(cs, ("n", "p"))
    ys = logic.row(c, lib, fr, 0.6, logic.columns(part, same(part)),
                   [("col", t.col), ("colt", t.sel_x), ("colb", t.selb_x)], (("colt", "colb"),))
    well(c, fr, 0, cs_x + cs_w + 0.5)
    _supply(c, fr, t)
    c.pad("m2", "m4", t.col, ys["col"])
    _drop(c, ys, "colt", t.sel_x, fr.sel)
    _drop(c, ys, "colb", t.selb_x, fr.selb)
    g = tgate(c, lib, fr, cfg.slice, cs_x, cfg.switch.column)
    for bar in (g.a_n, g.a_p):
        join(c, overlap(riser, (g.x0 - 0.1, g.x1 + 0.1)), bar, "m2", "m4")
    lane = (fr.src[0], fr.gi[0])
    join(c, g.b_x, lane, "m2", "m3")
    join(c, overlap(dfc, g.b_x), lane, "m3", "m4")
    for x, rail in ((t.sel_x, fr.sel), (t.selb_x, fr.selb)):
        c.rect("m1", x - 0.16, rail[0], cs_x + cs_w, rail[1])
    for x0 in x_cols:
        top.place(c.cell, x0, y_sw)

    # Slots, select lines and rails
    for s in ss:
        k, r = divmod(s.index, rows)
        if only is not None and k not in only:
            continue
        top.place(slot_cells[s.unit.dut_name()].cell, x_cols[k], y_rows[r])
        # Net names for probing. They carry no pin shape, so they are not ports.
        for n, rail in (("sel", fr.sel), ("selb", fr.selb)):
            top.text("m1", f"{n}{s.index}", x_cols[k] + t.selb_x + 0.6, y_rows[r] + mid(rail))
    for r in range(rows):
        yl = tuple(y_rows[r] + v for v in fr.line)
        top.rect("m3", dec_w - 1.7, yl[0], x_cols[-1] + t.row_tap + 0.3, yl[1])
    for y in y_rows:
        for y0, y1 in (fr.vss, fr.vsw):
            top.rect("m1", 0, y + y0, x_end, y + y1)
    for y in (y_dec, y_sw):
        for y0, y1 in (fr.vss, fr.vsw):
            top.rect("m1", x_cols[0], y + y0, x_end, y + y1)

    # Buses and trunks
    def to_trunk(x0, x1, n):   # metal 5 needs more margin (0.31) than metal 4 (0.19)
        top.cuts("via4", x0, trunk[n][0] + 0.1, x1, trunk[n][1] - 0.1, 0.23)

    lanes = t.lanes()
    for x0 in x_cols:
        for n, (a, b) in lanes.items():
            lo = y_sw + lane[0] if n == "df" else trunk[n][0]
            top.rect("m4", x0 + a, lo, x0 + b, y_top)
            if n != "df":
                to_trunk(x0 + a, x0 + b, n)
        top.rect("m4", x0 + riser[0], trunk["df"][0], x0 + riser[1], y_sw + g.a_p[1])
        to_trunk(x0 + riser[0], x0 + riser[1], "df")
    for n in ("vss", "vsw"):
        a, b = lanes[n]
        top.rect("m4", a, (fr.vss if n == "vss" else fr.vsw)[0], b, y_top)
        to_trunk(a, b, n)
    for n in TRUNKS:
        top.rect("m5", 0, trunk[n][0], x_end, trunk[n][1])
        top.label("m5", n, 1.5, mid(trunk[n]))
    for n in row_lits:
        x = row_x[n]
        top.rect("m4", x - 0.25, y_lines[n] - 0.25, x + 0.25, y_top)
        top.pad("m3", "m4", x, y_lines[n])

    # Level shifters and address buffers
    x = 6.0
    ends = {n: [x_cols[-1] + 11.0] for n in lits}
    for i, a in enumerate([f"a{i}" for i in range(rb + cb)] + ["en"]):
        c = Canvas(layout, f"input_{a}")
        w = _input(c, lib, fr, a, dec)
        for net, (px, py) in c.outs.items():
            top.rect("m2", x + px - 0.16, py, x + px + 0.16, y_lines[net] + 0.185)
            top.pad("m2", "m3", x + px, y_lines[net])
            ends[net].append(x + px + 0.3)
        top.place(c.cell, x, 0)
        top.label("m3", a, x + c.pin, -0.6)
        x += w
    if x > x_end:
        x_end = x
    for y0, y1 in (fr.vss, fr.vsw):
        top.rect("m1", 0.3, y0, x, y1)
    top.stack("m1", "m4", *_box(lanes["vss"], fr.vss))
    top.stack("m1", "m4", *_box(lanes["vsw"], fr.vsw))
    top.rect("m3", 6.0, fr.line[0], x, fr.line[1])
    top.label("m3", "vdd", 6.3, mid(fr.line))
    for n in lits:
        lo = row_x[n] - 0.25 if n in row_x else min(ends[n][1] - 0.6, x_cols[0] + t.row_tap)
        top.rect("m3", lo, y_lines[n] - 0.25, max(ends[n]), y_lines[n] + 0.25)

    lib.generate()
    b = top.cell.dbbox()
    top.rect("boundary", b.left, b.bottom, b.right, b.top)
    return Core(layout, top.cell, b.width(), b.height(), pitch, dec_w, y_rows[0], H)


def _box(x, y):
    return x[0], y[0], x[1], y[1]


def _input(c: Canvas, lib: Library, fr: Frame, a: str, dec: Subckt) -> float:
    """Level shifter of one input and, for an address bit, its two buffers.
    Sets c.outs (net: M2 riser position) and c.pin (x of the M3 input)."""
    ls = cells.level_shifter()
    inner = f"{a}h" if a != "en" else "en"
    cols = logic.columns(ls, {**same(ls), "y": inner, "a": "in"})
    outs = [inner]
    if a != "en":
        buf = leaf(dec, (f"{a}_",))
        cols += logic.columns(buf, {**same(buf), a: inner})
        outs = [f"{a}b", f"{a}t"]
    # The 1.8 V pair comes first, in its own well.
    starts, x = [2.4], 2.4 + cols[0].width + 1.4 + 2.2 + 0.6
    hv = x - 0.6
    for col in cols[1:]:
        starts.append(x)
        x += col.width + logic.GAP
    pin, vdd = 0.6, 1.3
    ox = [x + 0.4 + 0.8 * i for i in range(len(outs))]
    ys = logic.row(c, lib, fr, 0, cols, [("in", pin), ("vdd", vdd)] + list(zip(outs, ox)),
                   starts=starts)
    right = ox[-1] + 0.6
    well(c, fr, hv, right)
    substrate_tap(c, fr, 0.4, hv - 1.4)
    c.pad("m2", "m3", pin, ys["in"])
    c.rect("m3", pin - 0.15, -0.8, pin + 0.15, ys["in"])
    c.pad("m2", "m3", vdd + 0.2, ys["vdd"])
    c.rect("m3", vdd + 0.05, ys["vdd"], vdd + 0.35, fr.line[1])
    c.outs, c.pin = {}, pin
    for n, px in zip(outs, ox):
        c.pad("m2", "m4", px, ys[n])
        c.rect("m4", px - 0.25, ys[n], px + 0.25, fr.height + 0.25)
        c.pad("m2", "m4", px, fr.height)
        c.outs[n] = (px, fr.height)
    return right + 2.2

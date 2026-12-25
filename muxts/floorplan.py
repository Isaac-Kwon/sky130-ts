"""Floorplan estimate from a configuration. Sizes come from device dimensions and
the PDK spacing rules named below, plus allowances for wiring. This is a planning
aid, not a layout: nothing here has been drawn as polygons or checked by DRC.

All coordinates are in um, origin at the lower left of the core."""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import array, cells
from .config import Config, UnitSpec
from .decoder import decoder
from .primitives import FETS, RESISTORS

# Rules (skywater-pdk docs, "Periphery Rules")
SD = 0.29           # drawn source/drain extension, as in the netlist
HV_DIFF_SPACE = 0.3   # difftap.15a
HV_N_TO_NWELL = 0.43  # difftap.18
HV_NWELL_ENC = 0.33   # difftap.17
HV_NWELL_SPACE = 2.0  # nwell.8, HV n-well to any n-well on another net
MET4_OHM_SQ, MET5_OHM_SQ = 0.047, 0.029  # PDK resistance table
# Allowances (choices, not rules)
RING = 1.5          # guard ring with its spacing, per side
GATE_STRIP = 1.5    # poly contacts and M1 between the N and P rows
RES_HEAD = 2.0      # contact head at each end of a precision resistor
LONG_RES = 18.0     # longest resistor outline drawn upright
CAP_BORDER = 1.5    # M3 plate and via border around a MiM capacitor
LOGIC_FILL = 0.2    # drawn gate area / block area for HV logic
GAP = 3.0           # wiring gap between slots and blocks
ROW_GAP = 7.0       # wiring channel between slot rows
BUS_W, SENSE_W, BUS_SPACE = 4.5, 1.0, 0.5  # M4 bus widths and spacing
TRUNK_W = 6.0       # M5 trunk width
FORCE_BUSES, QUIET_BUSES = ("df", "sfn", "sfp"), ("ds", "ss", "g")


@dataclass(frozen=True)
class Rect:
    kind: str     # switch, logic, dut, ring, bus, trunk
    name: str
    x: float
    y: float
    w: float
    h: float

    def moved(self, dx: float, dy: float) -> "Rect":
        return Rect(self.kind, self.name, self.x + dx, self.y + dy, self.w, self.h)


def _fingers(m: int, l: float) -> float:
    """Width of m gates sharing source and drain, plus space to the neighbour."""
    return m * l + (m + 1) * SD + HV_DIFF_SPACE


def row_height(cfg: Config) -> float:
    return (cfg.slice.wn + cfg.slice.wp + GATE_STRIP + HV_N_TO_NWELL + HV_NWELL_ENC + 2 * RING)


def _gate_area(sub, names=None) -> float:
    """Drawn gate area of everything below a subcircuit."""
    total = 0.0
    for i in sub.instances:
        if names is not None and not i.name.startswith(names):
            continue
        p = dict(i.params)
        if isinstance(i.ref, str):
            total += p["w"] * p["l"] * p.get("m", 1) if "ad" in p else 0.0
        else:
            total += _gate_area(i.ref)
    return total


def dut_size(u: UnitSpec) -> tuple[float, float]:
    """Outline including its guard ring."""
    if u.type == "fet":
        n = u.nf * u.m
        w, h = n * u.l + (n + 1) * SD, u.w / u.nf + 1.0
        if FETS[u.model].polarity == "p":
            w, h = w + 2 * HV_NWELL_ENC, h + 2 * HV_NWELL_ENC
    elif u.type == "res":
        w = u.m * (RESISTORS[u.model].width + 1.0) + 1.0
        h = u.l + 2 * RES_HEAD
        if h > LONG_RES:  # lay long resistors flat so they do not stretch the row
            w, h = h, w
    elif u.type == "cap":
        nx = math.ceil(math.sqrt(u.m))
        ny = math.ceil(u.m / nx)
        w, h = nx * (u.w + CAP_BORDER), ny * (u.l + CAP_BORDER)
    else:
        return 0.0, 0.0
    return w + 2 * RING, h + 2 * RING


def slot_blocks(cfg: Config, u: UnitSpec) -> list[Rect]:
    """One slot at its natural size: switches, select logic, DUT."""
    h = row_height(cfg)
    out, x = [], RING
    sw = cfg.switch
    for name, m in (("DF", sw.force), ("DS", sw.sense), ("SS", sw.sense),
                    ("G", sw.gate), ("clamp", 1)):
        w = _fingers(m, cfg.slice.l)
        out.append(Rect("switch", name, x, RING, w, h - 2 * RING))
        x += w
    sel = _gate_area(cells.select_logic()) / LOGIC_FILL / (h - 2 * RING)
    out.append(Rect("logic", "sel", x, RING, sel, h - 2 * RING))
    x += sel + RING
    out.insert(0, Rect("ring", "switch block", 0, 0, x, h))
    w, dh = dut_size(u)
    if w:
        out.append(Rect("dut", u.type, x + HV_NWELL_SPACE, 0, w, dh))
    return out


def extent(rects: list[Rect]) -> tuple[float, float]:
    return max(r.x + r.w for r in rects), max(r.y + r.h for r in rects)


def bus_width() -> float:
    n = len(FORCE_BUSES) + len(QUIET_BUSES)
    return len(FORCE_BUSES) * BUS_W + len(QUIET_BUSES) * SENSE_W + (n - 1) * BUS_SPACE


@dataclass
class Plan:
    rects: list[Rect]
    slots: list[tuple[array.Slot, Rect]]
    width: float
    height: float
    r_path: float      # ohm, worst force bus resistance from the core edge to a slot
    r_modelled: float  # ohm, worst value the netlist assumes


def plan(cfg: Config) -> Plan:
    """Rows and columns follow the address map: slot = col * rows + row."""
    rows, cols = cfg.array.rows, cfg.array.cols
    ss = array.slots(cfg)
    blocks = [slot_blocks(cfg, s.unit.spec) for s in ss]
    size = [extent(b) for b in blocks]
    foot = _fingers(cfg.switch.column, cfg.slice.l) + 2 * RING
    cw = [max([foot] + [size[c * rows + r][0] for r in range(rows)]) for c in range(cols)]
    rh = [max(size[c * rows + r][1] for c in range(cols)) for r in range(rows)]

    dec = decoder(rows, cols)
    row_h = row_height(cfg)
    area = lambda *p: _gate_area(dec, tuple("X" + x for x in p)) / LOGIC_FILL
    row_w = max(area("row") / rows / row_h, 4.0) + 2 * RING
    trunks = len(FORCE_BUSES) * TRUNK_W + len(QUIET_BUSES) * 1.6 + 5 * 1.6
    x0, y0 = row_w + GAP, row_h + GAP + trunks + GAP

    rects, placed = [], []
    top = array.array(cfg)
    ls = _gate_area(top, ("Xls_",)) / LOGIC_FILL
    x = 0.0
    for name, a in (("level shifters", ls), ("address buffers", area("a")), ("column decode", area("col"))):
        w = a / (row_h - 2 * RING) + 2 * RING
        rects.append(Rect("logic", name, x, 0, w, row_h))
        x += w + GAP
    logic_w = x - GAP

    y = row_h + GAP
    for b in FORCE_BUSES + QUIET_BUSES:
        w = TRUNK_W if b in FORCE_BUSES else 1.6
        rects.append(Rect("trunk", b, x0, y, sum(cw) + GAP * (cols - 1), w))
        y += w + 1.6
    # Column switches sit at the foot of each column, between trunks and row 0.
    cs_h = (cfg.slice.wn + cfg.slice.wp + GATE_STRIP + HV_N_TO_NWELL + HV_NWELL_ENC + 2 * RING)
    y0 += cs_h + GAP
    ys = [y0 + sum(rh[:r]) + ROW_GAP * r for r in range(rows)]
    xs = [x0 + sum(cw[:c]) + GAP * c for c in range(cols)]
    for c in range(cols):
        rects.append(Rect("switch", f"column {c}", xs[c], y0 - cs_h - GAP, foot, cs_h))
    for r in range(rows):
        rects.append(Rect("logic", f"row {r}", 0, ys[r], row_w, row_h))
    for s, b in zip(ss, blocks):
        c, r = divmod(s.index, rows)
        rects += [q.moved(xs[c], ys[r]) for q in b]
        placed.append((s, Rect("slot", s.label, xs[c], ys[r], cw[c], rh[r])))
    height = ys[-1] + rh[-1]
    for c in range(cols):
        x = xs[c] + 0.4
        for b in FORCE_BUSES + QUIET_BUSES:
            w = BUS_W if b in FORCE_BUSES else SENSE_W
            rects.append(Rect("bus", b, x, row_h + GAP, w, height - row_h - GAP))
            x += w + BUS_SPACE
    width = max(xs[-1] + cw[-1], logic_w)
    r_path = (MET5_OHM_SQ * (xs[-1] + cw[-1] - x0) / TRUNK_W
              + MET4_OHM_SQ * (height - row_h - GAP) / BUS_W)
    return Plan(rects, placed, width, height, r_path, cfg.r_bus_max)

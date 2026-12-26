"""The core with its pad block: placement and the wires between them.

The bus trunks leave the core on its left side on M5, run down beside it and then to the right under
it, where M4 joins each to its pad. Input signals come up between the upper pads on M4 and
reach the core's input cells over tracks on M3."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .. import array, esd
from ..config import Config
from . import LayoutError, core, pads
from .devices import Library
from .geom import LABEL, PIN, Canvas

WIDTH = {"df": 14.0, "sfn": 14.0, "sfp": 14.0, "ds": 3.0, "ss": 3.0, "g": 3.0, "vss": 8.0, "vsw": 8.0}
GAP = 2.0                     # between trunks
TRACK, TRACK_PITCH = 1.0, 1.6 # M3 tracks of the input signals
MARGIN = 4.0
PAD_X = 40.0                  # the pads start here, so that every trunk comes down left of its pad


def _pins(built: core.Core, names) -> dict[str, tuple[float, float]]:
    """Position of the core's port labels, which are removed: in the chip those nets belong to pads."""
    out, cell, ly = {}, built.cell, built.layout
    for metal, key in LABEL.items():
        shapes = cell.shapes(ly.layer(*key))
        for s in [s for s in shapes.each() if s.is_text() and s.text_string in names]:
            out[s.text_string] = (s.dtext.trans.disp.x, s.dtext.trans.disp.y)
            shapes.erase(s)
        cell.shapes(ly.layer(*PIN[metal])).clear()
    if set(names) - set(out):
        raise LayoutError(f"core pins not found: {sorted(set(names) - set(out))}")
    return out


def build(cfg: Config, workdir: Path, only: list[int] | None = None) -> core.Core:
    """Like core.build, for the whole chip."""
    cfg = replace(cfg, pads=replace(cfg.pads, enabled=True))
    built = core.build(cfg, workdir, only)
    ly = built.layout
    pins = _pins(built, array.array(cfg).ports)
    trunk = {n: _trunk(built, pins[n]) for n in core.TRUNKS}
    lib = Library(ly, Path(workdir) / "devices")
    top = Canvas(ly, f"{cfg.name}_chip")
    side = cfg.pads.opening + 2 * pads.FRAME
    offer = pads.build(cfg, top, lib, side, PAD_X)            # lower pads start at y = 0
    y = max(v[2] for v in offer.values()) + 3.0        # above the upper pads

    # Trunks: horizontal parts from the bottom up in the reverse order of the pins, so that the
    # vertical parts beside the core nest without crossing.
    left, row = {}, {}
    x = MARGIN
    for n in reversed(core.TRUNKS):
        left[n], row[n] = (x, x + WIDTH[n]), (y, y + WIDTH[n])
        x += WIDTH[n] + GAP
        y += WIDTH[n] + GAP
    inputs = [n for n in array.array(cfg).ports if n[0] == "a" and n[1:].isdigit()] + ["en"]
    cx = _core_x(x + 6.0, inputs, pins, offer)
    tracks = {n: y + TRACK_PITCH * i for i, n in enumerate(inputs)}
    y += TRACK_PITCH * len(inputs) + 1.0
    vdd = (y, y + 3.0)
    cy = vdd[1] + 3.0 - built.cell.dbbox().bottom
    top.place(built.cell, cx, cy)
    for n in core.TRUNKS:
        a, b = left[n]
        t0, t1 = cy + trunk[n][0], cy + trunk[n][1]
        x0, x1, _ = offer[n]
        px = (x0, x1) if n in ("ds", "ss", "g") else (max(x0 + 12.0, a), x1 - 12.0)
        top.rect("m5", a, row[n][0], b, t1)
        top.rect("m5", a, row[n][0], max(px[1], b), row[n][1])
        top.rect("m5", a, t0, cx + 1.0, t1)
        if n in ("ds", "ss", "g"):
            top.rect("m4", x0, offer[n][2] - 1.0, x1, row[n][1])
            top.stack("m4", "m5", x0, row[n][0], x0 + 3.0, row[n][1])
        else:
            top.rect("m4", px[0], offer[n][2] - 1.0, px[1], row[n][1])
            top.cuts("via4", px[0], row[n][0], px[1], row[n][1], 0.4)
    for n in inputs:
        x0, x1, y0 = offer[n]
        px, py = cx + pins[n][0], cy + pins[n][1]
        t = tracks[n]
        top.rect("m4", x0, y0 - 1.0, x1, t + TRACK)
        top.rect("m3", min(x0, px - 0.5), t, max(x1, px + 0.5), t + TRACK)
        top.cuts("via3", x0, t, x1, t + TRACK)
        top.rect("m4", px - 0.5, t, px + 0.5, py + 0.4)
        top.cuts("via3", px - 0.5, t, px + 0.5, t + TRACK)
        top.pad("m3", "m4", px, py + 0.1)
    # 1.8 V supply: under the trunks to the left edge of the input cells
    x0, x1, y0 = offer["vdd"]
    top.rect("m4", x0 + 20, y0 - 1.0, x1 - 20, vdd[1])
    top.rect("m3", cx - 4.0, vdd[0], x1 - 20, vdd[1])
    top.cuts("via3", x0 + 20, vdd[0], x1 - 20, vdd[1], 0.4)
    line = cy + pins["vdd"][1]
    top.rect("m3", cx - 4.0, vdd[0], cx - 1.0, line + 0.2)
    top.rect("m3", cx - 4.0, line - 0.2, cx + pins["vdd"][0] + 0.2, line + 0.2)

    done = set()
    upper, lower = esd.pad_rows(cfg)
    for r, nets in enumerate((lower, upper)):
        for k, n in enumerate(nets):
            if n not in done:
                done.add(n)
                top.label("m5", n, PAD_X + cfg.pads.pitch * k + 50.0, side / 2 + 5 + r * (pads.DEPTH + side))
    lib.generate()
    b = top.cell.dbbox()
    top.rect("boundary", b.left, b.bottom, b.right, b.top)
    return core.Core(ly, top.cell, b.width(), b.height(), built.pitches, cx + built.x0, cy + built.y0, built.row_height)


def _core_x(start: float, inputs, pins, offer) -> float:
    """The leftmost position of the core at which no riser to an input cell (M4) touches one that comes
    up from the pads."""
    lanes = [(offer[n][0] - 0.9, offer[n][1] + 0.9, n) for n in inputs]
    lanes.append((offer["vdd"][0] + 19, offer["vdd"][1] - 19, "vdd"))
    for k in range(100):
        cx = start + 0.2 * k
        if not any(a < cx + pins[n][0] < b and n != m for n in inputs for a, b, m in lanes):
            return cx
    raise LayoutError("no place for the core without touching risers")


def _trunk(built: core.Core, pin: tuple[float, float]) -> tuple[float, float]:
    """y range of the trunk at the core's left edge that holds a pin."""
    from .geom import LAYERS
    for s in built.cell.shapes(built.layout.layer(*LAYERS["m5"])).each():
        b = s.dbbox()
        if b.left < 0.1 and b.bottom < pin[1] < b.top:
            return b.bottom, b.top
    raise LayoutError("trunk not found")

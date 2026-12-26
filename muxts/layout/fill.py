"""Density fill with the PDK's own scripts, run on a finished chip.

generate_fill.py (Magic) puts small squares on the fill layers wherever nothing else is drawn, and
leaves out the markers that core.slot() draws over every device. check_density.py measures the
density of 700 um windows, stepped by 70 um.

Between the switches of the core the PDK's squares leave local interconnect, metal 5 and, in the
large arrays, metal 1 below the limit. _dense() fills these layers again with larger, closer
pieces and the PDK's own clearances to drawn shapes."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import klayout.db as kdb
import numpy as np

from . import LayoutError, latchup
from .devices import MAGIC, PDK_ROOT, RCFILE, run_magic
from .geom import FILL_BLOCK
from .geom import LAYERS as DRAWN

PATTERN = "chipflat_fill_pattern.gds"
SCRIPTS = PDK_ROOT / "sky130A/libs.tech/magic"
LAYERS = {"diff": (23, 28), "poly": (28, 28), "li": (56, 28), "m1": (36, 28), "m2": (41, 28), "m3": (34, 28),
          "m4": (51, 28), "m5": (59, 28)}

# Settings of _dense() to try in turn: piece, gap, least width, distance to drawn shapes. None is the
# PDK's own fill. The first with enough metal in every window is used.
DENSE = {"li": ((1.0, 0.3, 0.3, 0.3), (1.2, 0.3, 0.3, 0.3), (1.6, 0.3, 0.3, 0.3)),
         "m1": (None, (1.0, 0.3, 0.3, 0.3), (1.6, 0.25, 0.3, 0.3)),
         "m5": ((8.0, 1.6, 2.0, 3.0),)}
SPACE = {"li": 0.17, "m1": 0.14, "m5": 1.6}                           # the process rules
ENOUGH = {"li": 0.36, "m1": 0.36, "m5": 0.46}                          # the limits are 1 % lower


def _script(name: str, args: list[str], work: Path) -> str:
    """Run a PDK script in a folder that holds the Magic start file it looks for."""
    shutil.copy(RCFILE, work / ".magicrc")
    env = {**os.environ, "PDK_ROOT": str(PDK_ROOT), "PATH": f"{Path(MAGIC).parent}:{os.environ['PATH']}"}
    p = subprocess.run([sys.executable, str(SCRIPTS / name), *args], cwd=work, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True)
    log = p.stdout + p.stderr
    if p.returncode or "ERROR:" in log:
        raise LayoutError(f"{name} failed:\n{log[-3000:]}")
    return log


def generate(gds: Path, top: str, work: Path) -> Path:
    """GDS with the fill only."""
    work.mkdir(parents=True, exist_ok=True)
    run_magic(f"""drc off
gds read {Path(gds).resolve()}
load {top}
flatten -nolabels chipflat
load chipflat
save chipflat
""", work)
    _script("generate_fill.py", ["chipflat.mag", "-dist"], work)
    out = work / PATTERN
    if not out.exists():
        raise LayoutError("generate_fill.py wrote no GDS")
    return out


def _dense(ly: kdb.Layout, cell: kdb.Cell, layer: str, piece: float, gap: float, least: float,
           away: float, clear: float = 0.2) -> kdb.Region:
    """Pieces of up to piece x piece um, gap apart, at least `least` um wide, `away` from drawn
    shapes of the layer and, for local interconnect, `clear` from diffusion and poly."""
    def get(*key):
        return kdb.Region(cell.begin_shapes_rec(ly.layer(*key)))

    def um(v):
        return round(v / ly.dbu)
    box = cell.bbox()
    keep = get(*DRAWN[layer]).merged().sized(um(away)) + get(*FILL_BLOCK[-1 if layer == "m5" else 1])
    if layer == "m5":
        keep += get(*DRAWN["glass"]).sized(um(away))
    else:
        for n in ("diff", "tap", "poly"):
            keep += get(*DRAWN[n]).merged().sized(um(clear))
    p, g = um(piece + gap), um(gap)
    edge = um(1.5)
    tiles = kdb.Region()
    inner = box.enlarged(-edge, -edge)
    unit = ly.create_cell("fill_unit")
    unit.shapes(ly.layer(0, 0)).insert(kdb.Box(0, 0, p - g, p - g))
    grid = ly.create_cell("fill_grid")
    grid.insert(kdb.CellInstArray(unit.cell_index(), kdb.Trans(inner.left, inner.bottom), kdb.Vector(p, 0), kdb.Vector(0, p),
                                  inner.width() // p, inner.height() // p))
    tiles = kdb.Region(grid.begin_shapes_rec(ly.layer(0, 0)))
    free = tiles - keep.merged()
    grid.delete()
    unit.delete()
    half = um(least / 2)
    pieces = free.sized(-half).sized(half)                  # only parts that are wide enough
    return apart(pieces.merged().with_area(um(least) ** 2, None, False).rectilinear(), um(SPACE[layer]))


def apart(pieces: kdb.Region, space: int) -> kdb.Region:
    """Drop one piece of every pair that is too close, on both sides of a narrow keep-out. Magic does
    not check fill against fill on metal 5."""
    while True:
        near = pieces.space_check(space)
        if not near.count():
            return pieces
        pieces = pieces.not_interacting(near.first_edges())


def _lowest(ly: kdb.Layout, top: kdb.Cell, name: str, pieces: kdb.Region) -> float:
    """Lowest density of any 700 um window, stepped by 70 um, as in check_density.py."""
    box, s = top.bbox(), round(70 / ly.dbu)
    nx, ny = -(-box.width() // s), -(-box.height() // s)

    def grid(region):
        return np.array(region.rasterize(kdb.Point(box.left, box.bottom), kdb.Vector(s, s), nx, ny), float)
    metal = grid((kdb.Region(top.begin_shapes_rec(ly.layer(*DRAWN[name]))) + pieces).merged())
    area = grid(kdb.Region(box))
    return min(metal[y:y + 10, x:x + 10].sum() / area[y:y + 10, x:x + 10].sum()
               for y in range(max(ny - 9, 1)) for x in range(max(nx - 9, 1)))


def thin(ly: kdb.Layout, top: kdb.Cell) -> int:
    """Take the fill out of every 50 um window in which drawn metal and fill together exceed the
    highest density allowed (latchup.MAX_DENSITY). Returns the number of such windows."""
    s, box, count = round(latchup.STEP / ly.dbu), top.bbox(), 0
    nx, ny = -(-box.width() // s), -(-box.height() // s)
    for name, key in latchup.METALS.items():
        layer = ly.layer(*LAYERS[name])
        all_metal = (kdb.Region(top.begin_shapes_rec(ly.layer(*key))) + kdb.Region(top.begin_shapes_rec(layer))).merged()
        a = np.array(all_metal.rasterize(kdb.Point(box.left, box.bottom), kdb.Vector(s, s), nx, ny), float) / s ** 2
        full = (a[:-1, :-1] + a[1:, :-1] + a[:-1, 1:] + a[1:, 1:]) / 4 > latchup.MAX_DENSITY - 0.01
        windows = kdb.Region([kdb.Box(0, 0, 2 * s, 2 * s).moved(box.left + int(x) * s, box.bottom + int(y) * s)
                              for y, x in np.argwhere(full)])
        if not windows.is_empty():
            for cell in ly.each_cell():
                shapes = cell.shapes(layer)
                if not shapes.is_empty():         # the fill sits in one cell at the origin
                    keep = kdb.Region(shapes).not_interacting(windows)
                    shapes.clear()
                    shapes.insert(keep)
            count += int(full.sum())
    return count


def add(gds: Path, fill: Path, top: str, out: Path) -> dict[str, int]:
    """Chip and fill in one GDS. Returns the number of fill shapes per layer."""
    ly = kdb.Layout()
    ly.read(str(gds))
    src = kdb.Layout()
    src.read(str(fill))
    cell = ly.create_cell(f"{top}_fill")
    count = {}
    scale = kdb.CplxTrans(src.dbu / ly.dbu)
    for name, key in LAYERS.items():
        shapes = cell.shapes(ly.layer(*key))
        found = kdb.Region(src.top_cell().begin_shapes_rec(src.layer(*key))).merged()
        found.transform(kdb.ICplxTrans(scale))
        for level in DENSE.get(name, ()):
            pieces = _dense(ly, ly.cell(top), name, *level) if level else found
            if _lowest(ly, ly.cell(top), name, pieces) >= ENOUGH[name]:
                break
        else:
            pieces = pieces if name in DENSE else found
        found = pieces
        shapes.insert(found)
        count[name] = found.count()
    if not all(count.values()):
        raise LayoutError(f"no fill on some layers: {count}")
    ly.cell(top).insert(kdb.DCellInstArray(cell.cell_index(), kdb.DTrans()))
    thin(ly, ly.cell(top))
    ly.write(str(out))
    return count


def density(gds: Path, top: str, work: Path) -> dict[str, dict]:
    """Lowest and highest density per layer and the number of windows out of range, as
    reported by the PDK's script."""
    work.mkdir(parents=True, exist_ok=True)
    ly = kdb.Layout()                                 # the script reads grids of 1 nm only,
    ly.read(str(gds))                                 # and takes the cell name from the file's
    fine = round(ly.dbu / 0.001)
    ly.transform(kdb.ICplxTrans(fine))
    ly.dbu = 0.001
    ly.write(str(work / f"{top}.gds"))
    log = _script("check_density.py", [f"{top}.gds"], work)
    (work / "density.log").write_text(log)
    res = {}
    for part in re.split(r"\n(?=\w+ Density:)", log)[1:]:
        name = part.split()[0].lower().replace("met", "m").replace("fom", "diff")
        v = [float(m) for m in re.findall(r"^Tile \(.*?\):\s+([\d.eE+-]+)", part, re.M)]
        if v:
            res[name] = {"lowest": round(min(v), 3), "highest": round(max(v), 3), "windows": len(v),
                         "out": len(re.findall(r"^\*\*\*Error", part, re.M))}
    if len(res) != len(LAYERS):
        raise LayoutError(f"density report incomplete: {sorted(res)}\n{log[-1500:]}")
    return res


def as_metal(gds: Path, out: Path) -> None:
    """Copy for capacitance extraction, in which the fill is drawn metal. Magic gives its fill
    layers no capacitance at all. Neighbouring pieces are joined to plates, which keeps the number of nets
    small and gives a little more capacitance than the pieces have."""
    ly = kdb.Layout()
    ly.read(str(gds))
    top = max(ly.top_cells(), key=lambda c: c.dbbox().area())
    plates = ly.create_cell("fill_plates")
    for name, key in LAYERS.items():
        layer = ly.layer(*key)
        if name in ("diff", "poly"):
            ly.clear_layer(layer)
            continue
        half, away = (round(v / ly.dbu) for v in ((0.85, 1.6) if name == "m5" else (0.41, 0.3)))
        drawn = kdb.Region(top.begin_shapes_rec(ly.layer(*DRAWN[name]))).merged()
        fill = kdb.Region(top.begin_shapes_rec(layer)).merged().sized(half).sized(-half) - drawn.sized(away)
        ly.clear_layer(layer)
        plates.shapes(ly.layer(*DRAWN[name])).insert(fill)
    top.insert(kdb.CellInstArray(plates.cell_index(), kdb.Trans()))
    ly.write(str(out))

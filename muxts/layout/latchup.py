"""Two checks that the rule decks leave out: distance from every source or drain to a well
tap (latch-up), and metal density in small windows.

SkyWater's latch-up rules ask for a tap contact within 15 um, and within 6 um where the
diffusion lies less than 50 um from diffusion wired to a signal pad. The metal rules
allow at most 77 % metal in any 50 um window, stepped by 25 um."""
from __future__ import annotations

from pathlib import Path

import klayout.db as kdb

FAR, NEAR = 15.0, 6.0
HALF_CONTACT = 0.085     # the rule counts from the centre of the contact
WINDOW, STEP, MAX_DENSITY = 50.0, 25.0, 0.77
FILL = {"m1": (36, 28), "m2": (41, 28), "m3": (34, 28), "m4": (51, 28)}
METALS = {"m1": (68, 20), "m2": (69, 20), "m3": (70, 20), "m4": (71, 20)}


def _load(gds: Path):
    ly = kdb.Layout()
    ly.read(str(gds))
    top = ly.top_cell()
    return ly, top, lambda *k: kdb.Region(top.begin_shapes_rec(ly.layer(*k))).merged()


def untapped(gds: Path, reach: float = FAR) -> int:
    """Number of source or drain areas that reach beyond `reach` um from a tap contact
    in the same kind of well (n-wells: in the same well)."""
    ly, _, get = _load(gds)
    active = get(65, 20) + get(65, 44)
    nwell, nsdm, psdm, licon = get(64, 20), get(93, 44), get(94, 20), get(66, 44)
    n, p = (active & nsdm) - get(66, 20), (active & psdm) - get(66, 20)
    size = round((reach - HALF_CONTACT) / ly.dbu)
    bad = (n - nwell) - (licon & (p - nwell)).sized(size, 1)
    in_well = p & nwell
    contacts = licon & (n & nwell)
    for well in nwell.interacting(in_well).each():
        w = kdb.Region(well)
        bad += (in_well & w) - (contacts & w).sized(size, 1)
    return bad.merged().count()


def dense_windows(gds: Path) -> dict[str, dict]:
    """Highest metal density of any window and the number of windows above the limit.
    Density fill counts, if the file has any."""
    ly, top, get = _load(gds)
    box = top.bbox()
    s, per = round(STEP / ly.dbu), round(WINDOW / STEP)
    nx, ny = max(per, -(-box.width() // s)), max(per, -(-box.height() // s))
    res = {}
    for name, layer in METALS.items():
        area = [[0] * ny for _ in range(nx)]
        for poly in (get(*layer) + get(*FILL[name])).merged().decompose_trapezoids_to_region().each():
            b = poly.bbox()
            for i in range((b.left - box.left) // s, (b.right - 1 - box.left) // s + 1):
                for j in range((b.bottom - box.bottom) // s, (b.top - 1 - box.bottom) // s + 1):
                    x, y = box.left + i * s, box.bottom + j * s
                    area[i][j] += (b & kdb.Box(x, y, x + s, y + s)).area()
        dens = [sum(area[i + k][j + m] for k in range(per) for m in range(per)) / (per * s) ** 2
                for i in range(nx - per + 1) for j in range(ny - per + 1)]
        res[name] = {"highest": round(max(dens), 3), "above": sum(d > MAX_DENSITY for d in dens)}
    return res

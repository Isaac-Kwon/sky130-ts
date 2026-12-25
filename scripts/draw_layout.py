"""Picture of a finished GDS: the whole core and one slot, drawn from the real shapes.

usage: python scripts/draw_layout.py CONFIG GDS OUT.png [--slot N]"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import klayout.db as kdb  # noqa: E402
import klayout.lay as klay  # noqa: E402
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

from muxts import array, config  # noqa: E402
from muxts.layout.geom import LAYERS  # noqa: E402
from muxts.layout.switch import frame_for  # noqa: E402

plt.rcParams["font.family"] = ["NanumGothic", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
STYLE = [("nwell", "#e3ddd0", "N-well"), ("diff", "#4f9d5d", "Diffusion"), ("poly", "#c8413b", "Poly"),
         ("m1", "#4a7fd6", "M1"), ("m2", "#b45fc4", "M2"), ("m3", "#2aa7a0", "M3"),
         ("capm", "#5b3f8c", "MiM"), ("m4", "#e8a33d", "M4"), ("m5", "#8c8a3a", "M5")]


def render(gds: str, box: kdb.DBox, width: int, solid: bool, hide=()) -> "plt.Array":
    v = klay.LayoutView()
    v.load_layout(gds, True)
    v.max_hier()
    v.clear_layers()
    for name, color, _ in STYLE:
        if name in hide:
            continue
        p = klay.LayerProperties()
        p.source = "{}/{}".format(*LAYERS[name])
        p.fill_color = p.frame_color = int(color[1:], 16)
        p.dither_pattern = 0 if solid or name in ("nwell", "diff", "poly", "capm") else 5
        p.transparent = not solid
        v.insert_layer(v.end_layers(), p)
    for k, val in (("background-color", "#ffffff"), ("grid-visible", "false"), ("text-visible", "false")):
        v.set_config(k, val)
    v.zoom_box(box)
    with tempfile.TemporaryDirectory() as d:
        f = f"{d}/a.png"
        v.save_image(f, width, round(width * box.height() / box.width()))
        return plt.imread(f)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config"), ap.add_argument("gds"), ap.add_argument("out")
    ap.add_argument("--slot", type=int, default=0)
    a = ap.parse_args()
    cfg = config.load(a.config)
    lay = kdb.Layout()
    lay.read(a.gds)
    top = lay.top_cell()
    full = top.dbbox()
    s = array.slots(cfg)[a.slot]
    text = f"sel{s.index}"
    at = next(sh.dtext.trans.disp for sh in top.shapes(lay.layer(68, 5)).each()
              if sh.is_text() and sh.dtext.string == text)
    h = frame_for(cfg.slice).height
    inst = min((i for i in top.each_inst() if i.cell.name.startswith("slot_")
                and i.dbbox().contains(kdb.DPoint(at.x, at.y))), key=lambda i: i.dbbox().width())
    b = inst.dbbox()
    zoom = kdb.DBox(b.left - 1, inst.dtrans.disp.y - 1, b.right + 2, inst.dtrans.disp.y + h)

    ratio = full.height() / full.width() + zoom.height() / zoom.width()
    fig, (ax, bx) = plt.subplots(2, 1, figsize=(11, 11 * ratio + 1.3), height_ratios=[
        full.height() / full.width(), zoom.height() / zoom.width()], layout="constrained")
    for q, box, solid in ((ax, full, True), (bx, zoom, False)):
        q.imshow(render(a.gds, box, 2200, solid, hide=("m4", "m5") if q is bx else ()),
                 extent=(box.left, box.right, box.bottom, box.top), interpolation="antialiased")
        q.set(xlabel="µm", ylabel="µm")
        q.tick_params(labelsize=8)
    ax.add_patch(Rectangle((zoom.left, zoom.bottom), zoom.width(), zoom.height(), fill=False,
                           ec="#c8413b", lw=1.6))
    ax.set_title(f"{cfg.name} core: {cfg.slots} slots, {full.width():.0f} × {full.height():.0f} µm "
                 "(drawn from the GDS, red slot enlarged below)", loc="left", fontsize=11)
    bx.set_title(f"Slot {s.index} ({s.label}). Left to right: select logic, switches, device. M4 and M5 hidden",
                 loc="left", fontsize=11)
    fig.legend(handles=[Patch(color=c, label=n) for _, c, n in STYLE], loc="outside lower center",
               ncols=len(STYLE), frameon=False, fontsize=9)
    fig.savefig(a.out, dpi=170)
    return 0


if __name__ == "__main__":
    sys.exit(main())

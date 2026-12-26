"""Picture of a chip with its pads: the whole die and one pad column, drawn from the real shapes.

usage: python scripts/draw_chip.py CONFIG GDS OUT.png"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from draw_layout import STYLE, render  # noqa: E402  (sets the import path)
import klayout.db as kdb  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

from muxts import config, esd  # noqa: E402
from muxts.layout import chip, pads  # noqa: E402

KINDS = {"force": "#c8413b", "sense": "#2a6fc9", "supply": "#4b4b4b", "input": "#7a4fb5"}


def kind(net: str) -> str:
    return ("force" if net in esd.FORCE else "sense" if net in esd.SENSE else
            "supply" if net in ("vss", "vsw", "vdd") else "input")


def main() -> int:
    cfg, gds, out = config.load(sys.argv[1]), sys.argv[2], sys.argv[3]
    ly = kdb.Layout()
    ly.read(gds)
    die = ly.top_cell().dbbox()
    side = cfg.pads.opening + 2 * pads.FRAME
    k = 4                                                    # column shown in detail
    x = chip.PAD_X + cfg.pads.pitch * k
    zoom = kdb.DBox(x - 4, -2, x + 104, 2 * side + pads.DEPTH + 4)
    ratio = die.width() / die.height()
    fig = plt.figure(figsize=(17, 9.4), dpi=130)
    h = 0.80
    w = h * 9.4 * ratio / 17
    ax = [fig.add_axes([0.035, 0.1, w, h]), fig.add_axes([0.06 + w, 0.1, h * 9.4 * zoom.width() / zoom.height() / 17, h])]
    for a, box, px, solid in ((ax[0], die, 2600, True), (ax[1], zoom, 1300, False)):
        a.imshow(render(gds, box, px, solid), extent=(box.left, box.right, box.bottom, box.top), interpolation="antialiased")
        a.set_xlabel("µm")
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
    upper, lower = esd.pad_rows(cfg)
    for r, nets in enumerate((lower, upper)):
        for c, n in enumerate(nets):
            cx, cy = chip.PAD_X + cfg.pads.pitch * c + 50, side / 2 + r * (side + pads.DEPTH)
            for a in ax if c == k else ax[:1]:
                a.text(cx, cy, n, ha="center", va="center", fontsize=9 if a is ax[0] else 15, color="white", weight="bold",
                       bbox=dict(boxstyle="round,pad=0.25", fc=KINDS[kind(n)], ec="none"))
    ax[0].add_patch(Rectangle((zoom.left, zoom.bottom), zoom.width(), zoom.height(), fill=False, ec="black", lw=1.6))
    ax[0].set_title(f"{cfg.slots} slots with pads: {die.width() / 1000:.2f} × {die.height() / 1000:.2f} mm", loc="left", fontsize=13)
    ax[1].set_title("One pad column with its ESD protection", loc="left", fontsize=13)
    y0 = side
    for y, text in ((y0 + 13, "pad diodes"), (y0 + 40, "filter | clamp"), (y0 + pads.DEPTH - 40, "filter | clamp"),
                    (y0 + pads.DEPTH - 13, "pad diodes")):
        ax[1].annotate(text, (zoom.right, y), xytext=(6, 0), textcoords="offset points", va="center", fontsize=11, annotation_clip=False)
    fig.legend(handles=[Patch(fc=c, label=n) for _, c, n in STYLE] + [Patch(fc=v, label=f"{n} pad") for n, v in KINDS.items()],
               loc="lower center", ncol=13, frameon=False, fontsize=10)
    fig.savefig(out, bbox_inches="tight", pad_inches=0.2)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Draw which device sits in which slot.
usage: python scripts/draw_slots.py CONFIG OUT.png"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch, Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from muxts import array, config  # noqa: E402
from muxts.arrange import open_row  # noqa: E402

KIND = {"NMOS": "#cfe2f8", "PMOS": "#fbd9c8", "Resistor": "#c9efe5", "MiM": "#f6e7a8", "Short": "#d9d9d9",
        "Open": "#ffffff"}


def main() -> int:
    cfg = config.load(sys.argv[1])
    rows, cols = cfg.array.rows, cfg.array.cols
    fig, ax = plt.subplots(figsize=(0.72 * cols + 1, 0.52 * rows + 1.4))
    for s in array.slots(cfg):
        c, r = divmod(s.index, rows)
        u = s.unit.spec
        if u.type == "fet":
            kind, text = ("NMOS" if u.model[0] == "n" else "PMOS"), f"{u.w:g}/{u.l:g}"
        elif u.type == "res":
            kind, text = "Resistor", f"{'xhigh' if 'xhigh' in u.model else 'high'}\n{u.l:g}"
        elif u.type == "cap":
            kind, text = "MiM", f"{u.w:g}×{u.l:g}"
        else:
            kind, text = u.type.capitalize(), u.type
        std = bool(cfg.monitors) and u.type == "fet" and r == open_row(cfg, c)
        ax.add_patch(Rectangle((c + .03, r + .03), .94, .94, fc=KIND[kind], ec="#191919" if std else "#b9b9b9",
                               lw=2 if std else .6))
        ax.text(c + .5, r + .5, text, ha="center", va="center", fontsize=8, color="#191919",
                weight="bold" if std else "normal", linespacing=1.0)
    ax.set(xlim=(0, cols), ylim=(0, rows), xlabel="Column", ylabel="Row")
    ax.set_xticks([k + .5 for k in range(cols)], range(cols))
    ax.set_yticks([k + .5 for k in range(rows)], range(rows))
    ax.tick_params(length=0, colors="#666666")
    for x in ax.spines.values():
        x.set_visible(False)
    keys = [Patch(fc=v, ec="#b9b9b9", label=k) for k, v in KIND.items()]
    if cfg.monitors:
        keys.append(Patch(fc="white", ec="#191919", lw=2, label="Standard MOS, baseline when off"))
    ax.legend(handles=keys, loc="lower center", bbox_to_anchor=(.5, 1.0), ncol=len(keys), frameon=False, fontsize=8)
    fig.savefig(sys.argv[2], dpi=140, bbox_inches="tight")
    return 0


if __name__ == "__main__":
    sys.exit(main())

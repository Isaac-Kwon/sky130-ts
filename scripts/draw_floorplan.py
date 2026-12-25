"""Draw the floorplan estimate of a configuration.
usage: python scripts/draw_floorplan.py CONFIG OUT.png"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from muxts import array, config, floorplan as fp  # noqa: E402

INK, INK2 = "#191919", "#666666"
FILL = {"switch": "#257de0", "logic": "#00b894", "dut": "#f47230", "trunk": "#b9b9b9", "pad": "#e4e4e4"}
NAMES = {"switch": "T-gate switches", "logic": "Decoder, level shifters", "dut": "Device under test (DUT)",
         "trunk": "Shared buses (M5 across, M4 down)", "pad": "Pads"}
PAD, PITCH = 60, 100  # um, placeholder for a bench-probed pad row


def box(ax, r, **kw):
    ax.add_patch(Rectangle((r.x, r.y), r.w, r.h, **{"lw": 0, "fc": FILL.get(r.kind, "none"), **kw}))


def short(s) -> str:
    u = s.unit.spec
    if s.spare:
        return "spare"
    text = u.type
    if u.type == "fet":
        text = f"{'PMOS' if u.model.startswith('p') else 'NMOS'} {u.w:g}/{u.l:g}"
    elif u.type == "res":
        _, kind, _, width = u.model.split("_")
        text = f"{kind} poly {width.replace('p', '.')}/{u.l:g}"
    elif u.type == "cap":
        text = f"MiM {u.w:g}×{u.l:g}"
    return text + (f" ×{u.m}" if u.m > 1 else "")


def families(cfg, p):
    """(name, x start, x end) for each run of columns with mostly the same kind of unit."""
    label = {"n": "NMOS", "p": "PMOS", "res": "R", "cap": "MiM", "cal": "open"}
    rows, out = cfg.array.rows, []
    for c in range(cfg.array.cols):
        kinds = []
        for s, _ in p.slots[c * rows:(c + 1) * rows]:
            u = s.unit.spec
            kinds.append(u.model[0] if u.type == "fet" else u.type if u.type in label else "cal")
        name, r = label[max(label, key=kinds.count)], p.slots[c * rows][1]
        if out and out[-1][0] == name:
            out[-1][2] = r.x + r.w
        else:
            out.append([name, r.x, r.x + r.w])
    return out


def frame(ax, title, w, h, pad):
    ax.set(xlim=(-pad, w + pad), ylim=(-pad, h + pad), aspect="equal")
    ax.set_title(title, loc="left", fontsize=11, color=INK)
    ax.tick_params(labelsize=8, colors=INK2)
    for s in ax.spines.values():
        s.set_visible(False)


def draw(cfg, out):
    p = fp.plan(cfg)
    dense = cfg.slots > 32
    fig = plt.figure(figsize=(14 if dense else 13, 8))
    gs = fig.add_gridspec(2, 2, width_ratios=(2.3 if dense else 1.75, 1), height_ratios=(1.25, 1), wspace=0.12, hspace=0.25)

    ax = fig.add_subplot(gs[:, 0])
    frame(ax, f"Core {p.width:.0f} × {p.height:.0f} µm (estimate)", p.width, p.height + (22 if dense else 5), 4)
    for s, r in p.slots:
        box(ax, r, fc="#f6f6f6", ec="#cfcfcf", lw=0.6)
    for r in p.rects:
        if r.kind == "bus":
            box(ax, r, fc=FILL["trunk"], alpha=0.55)
    for r in p.rects:
        if r.kind in ("switch", "logic", "dut", "trunk"):
            box(ax, r, alpha=0.8 if r.kind in ("switch",) else 1)
    for r in p.rects:
        if r.kind == "logic" and r.name != "sel":
            row = r.name.startswith("row")
            name = {"level shifters": "level\nshifters", "address buffers": "address\nbuffers", "column decode": "column\ndecode"}.get(
                r.name, r.name.replace("row ", "" if dense else "row "))
            size = 5.5 if dense else 8
            ax.text(r.x + r.w / 2, r.y + r.h / 2, name, ha="center", va="center", fontsize=size,
                    color=INK, rotation=90 if row and not dense else 0)
        elif r.kind == "trunk":
            ax.text(r.x - 1.5, r.y + r.h / 2, r.name, ha="right", va="center", fontsize=5.5 if dense else 7, color=INK)
    for r in (r for r in p.rects if r.kind == "switch" and r.name.startswith("column ") and not dense):
        ax.text(r.x + r.w / 2, r.y + r.h / 2, "col. switch", ha="center", va="center", fontsize=7, color="white")
    if dense:
        for name, x0, x1 in families(cfg, p):
            y = p.height + 6
            ax.plot([x0, x1], [y, y], color=INK2, lw=1)
            ax.text((x0 + x1) / 2, y + 4, name, ha="center", va="bottom", fontsize=9, color=INK)
        for i in (0, cfg.array.rows - 1, cfg.slots - cfg.array.rows, cfg.slots - 1):
            r = p.slots[i][1]
            ax.text(r.x + r.w / 2, r.y + r.h / 2, str(i), ha="center", va="center", fontsize=8, color=INK,
                    bbox=dict(fc="white", ec=INK2, lw=0.5, pad=1.5))
    for s, r in () if dense else p.slots:
        ax.text(r.x, r.y + r.h + 0.8, f"{s.index}  {short(s)}", va="bottom", fontsize=6.5, color=INK,
                bbox=dict(fc="white", ec="none", pad=0.6))
    ax.set_xlabel("µm", fontsize=8, color=INK2)

    ax = fig.add_subplot(gs[0, 1])
    slot, cell = next(x for x in p.slots if x[0].unit.has_gate)
    blocks = fp.slot_blocks(cfg, slot.unit.spec)
    w, h = fp.extent(blocks)
    frame(ax, f"One slot: {short(slot)} ({w:.0f} × {h:.0f} µm)", w, h, 1.5)
    for r in blocks:
        if r.kind == "ring":
            box(ax, r, fc="#ffffff", ec=INK2, lw=1)
        else:
            box(ax, r, ec="white", lw=1)
        if r.kind in ("switch", "logic"):
            ax.text(r.x + r.w / 2, r.y + r.h / 2, {"DF": "drain force", "DS": "drain sense", "SS": "source sense",
                    "G": "gate", "clamp": "clamp", "sel": "select logic"}[r.name], ha="center", va="center",
                    rotation=90, fontsize=8, color="white" if r.kind == "switch" else INK)
        elif r.kind == "dut":
            ax.text(r.x + r.w / 2, r.y + r.h / 2, "DUT", ha="center", va="center", rotation=90, fontsize=9, color=INK)
    ax.set_xlabel("µm", fontsize=8, color=INK2)

    ax = fig.add_subplot(gs[1, 1])
    pads = list(array.array(cfg).ports)
    analog = [x for x in pads if x in array.PADS]
    rows = [[x for x in pads if x not in analog and x[0] != "v"], analog + ["vsw"]]
    for x in ("vdd", "vss"):
        min(rows, key=len).append(x)
    n = max(map(len, rows))
    W, H = n * PITCH, max(p.height + 2 * 40, 0) + 2 * PAD
    frame(ax, f"With pads {W:.0f} × {H:.0f} µm (probe pads assumed)", W, H, 12)
    for k, names in enumerate(rows):
        for i, name in enumerate(names):
            x, y = i * PITCH + (PITCH - PAD) / 2, 0 if k == 0 else H - PAD
            ax.add_patch(Rectangle((x, y), PAD, PAD, fc=FILL["pad"], ec="#9c9c9c", lw=0.7))
            ax.text(x + PAD / 2, y + PAD / 2, name, ha="center", va="center", fontsize=8, color=INK)
    ax.add_patch(Rectangle(((W - p.width) / 2, PAD + 40), p.width, p.height, fc="#d9e8fb", ec=FILL["switch"], lw=1))
    ax.text(W / 2, H / 2, "Core", ha="center", va="center", fontsize=9, color=INK)
    ax.set_xlabel("µm", fontsize=8, color=INK2)

    keys = [k for k in FILL]
    fig.legend([Rectangle((0, 0), 1, 1, fc=FILL[k]) for k in keys], [NAMES[k] for k in keys], ncol=5,
               loc="lower center", frameon=False, fontsize=9, bbox_to_anchor=(0.5, 0.0))
    fig.suptitle(f"{cfg.name} floorplan estimate from device sizes and PDK spacing rules. Not the GDS.",
                 x=0.08, ha="left", fontsize=12, color=INK, y=0.955)
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    print(f"{out}: core {p.width:.0f} x {p.height:.0f} um, bus {p.r_path:.1f} of {p.r_modelled:.1f} ohm")


if __name__ == "__main__":
    have = {f.name for f in font_manager.fontManager.ttflist}
    for f in ("NanumGothic", "Noto Sans CJK KR", "Malgun Gothic", "AppleGothic"):
        if f in have:
            plt.rcParams["font.family"] = [f, "DejaVu Sans"]
            break
    draw(config.load(sys.argv[1]), sys.argv[2])

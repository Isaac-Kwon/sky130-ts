"""Build the core GDS of a configuration, run DRC (Magic and KLayout), the antenna, latch-up and
metal density checks and LVS, and save the result.

usage: python scripts/check_layout.py CONFIG [--out DIR] [--self-test]
--self-test also feeds broken inputs to the checks and requires them to fail."""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from muxts import array, config, spice  # noqa: E402
from muxts.layout import antenna, core, latchup, verify  # noqa: E402
from muxts.layout.geom import LABEL, LAYERS  # noqa: E402


def self_test(cfg, built, gds: Path, layout_net: Path, sch: Path, out: Path) -> dict[str, bool]:
    """Each check must notice a fault that was put in on purpose."""
    import klayout.db as kdb
    bad = kdb.Layout()
    bad.read(str(gds))
    b = bad.top_cell().dbbox()
    m1 = bad.top_cell().shapes(bad.layer(*LAYERS["m1"]))
    x, y = b.right - 5, b.bottom + 3
    m1.insert(kdb.DBox(x, y, x + 0.3, y + 1))
    m1.insert(kdb.DBox(x + 0.4, y, x + 0.7, y + 1))   # 0.10 um gap, the rule is 0.14
    bad.write(str(out / "bad.gds"))
    rules = verify.drc(out / "bad.gds", cfg.name, built.width, out / "self_drc")
    res = {"DRC finds a metal 1 spacing fault": any("Metal1 spacing" in r for r in rules),
           "KLayout DRC finds the same fault": "m1.2" in verify.klayout_drc(
               out / "bad.gds", cfg.name, out / "self_klayout")}
    # A 0.4 um implant gap and an input wire with far too much metal.
    bad = kdb.Layout()
    bad.read(str(gds))
    top = bad.top_cell()
    hv = top.shapes(bad.layer(*LAYERS["hvntm"]))
    for k in (0, 1.4):
        hv.insert(kdb.DBox(b.right + 5 + k, 0, b.right + 6 + k, 1))
    pin = next(s.shape().dtext.trans.disp for s in top.begin_shapes_rec(bad.layer(*LABEL["m3"]))
               if s.shape().text.string == "a0")
    m3 = top.shapes(bad.layer(*LAYERS["m3"]))
    for k in range(40):
        m3.insert(kdb.DBox(-1500, pin.y - 2 * k - 0.1, -20, pin.y - 2 * k + 0.3))
    m3.insert(kdb.DBox(-1501, pin.y - 80, -1499, pin.y + 0.3))
    m3.insert(kdb.DBox(-1500, pin.y - 0.1, pin.x, pin.y + 0.1))
    bad.write(str(out / "bad2.gds"))
    res["KLayout DRC finds an implant gap"] = "hvntm.2" in verify.klayout_drc(
        out / "bad2.gds", cfg.name, out / "self_klayout")
    res["Antenna check finds an overlong input wire"] = "m3" in antenna.check(out / "bad2.gds")
    text = sch.read_text()
    wrong_w = text.replace("w=0.42 l=0.15", "w=0.5 l=0.15", 1)
    head, tail = text.rsplit("Xu0 ", 1)      # swap the sense buses of one slot
    line, rest = tail.split("\n", 1)
    nets = line.split()
    i, j = nets.index("ds"), nets.index("ss")
    nets[i], nets[j] = nets[j], nets[i]
    swapped = f"{head}Xu0 {' '.join(nets)}\n{rest}"
    work = out / "self_lvs"
    work.mkdir(exist_ok=True)
    for name, broken in (("LVS finds a wrong device width", wrong_w),
                         ("LVS finds two swapped buses", swapped)):
        if broken == text:
            raise SystemExit(f"the fault for {name!r} did not change the netlist")
        (out / "bad.spice").write_text(broken)
        res[name] = not verify.lvs(layout_net, out / "bad.spice", cfg.name, work)[0]
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config")
    ap.add_argument("--out", default="")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    cfg = config.load(a.config)
    out = Path(a.out or f"out/{cfg.name}/layout")
    out.mkdir(parents=True, exist_ok=True)
    built = core.build(cfg, out)
    gds, sch = out / f"{cfg.name}.gds", out / f"{cfg.name}.lvs_ref.spice"
    built.layout.write(str(gds))
    sch.write_text(spice.render(array.array(cfg, drawn=True)))
    with ThreadPoolExecutor(3) as ex:
        d = ex.submit(verify.drc, gds, cfg.name, built.width, out / "drc")
        n = ex.submit(verify.extract, gds, cfg.name, out / "lvs")
        k = ex.submit(verify.klayout_drc, gds, cfg.name, out / "klayout")
        rules, net, krules = d.result(), n.result(), k.result()
    ant = antenna.check(gds)
    taps, near, dense = latchup.untapped(gds), latchup.untapped(gds, latchup.NEAR), latchup.dense_windows(gds)
    ok, text = verify.lvs(net, sch, cfg.name, out / "lvs")
    res = {"name": cfg.name, "slots": cfg.slots, "width_um": round(built.width, 2),
           "height_um": round(built.height, 2), "drc_errors": sum(rules.values()),
           "drc_rules": rules, "klayout_errors": sum(krules.values()), "klayout_rules": krules,
           "antenna_errors": sum(ant.values()), "antenna_layers": ant,
           "beyond_15um_from_tap": taps, "beyond_6um_from_tap": near, "metal_windows": dense,
           "lvs_match": ok, "lvs_result": text}
    if a.self_test:
        res["self_test"] = self_test(cfg, built, gds, net, sch, out)
    (out / "result.json").write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    good = ok and not (rules or krules or ant or near or any(d["above"] for d in dense.values())) and all(res.get("self_test", {}).values())
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())

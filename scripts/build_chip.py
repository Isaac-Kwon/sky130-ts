"""Build the core with probe pads, ESD protection and density fill, check it and extract it.

usage: python scripts/build_chip.py CONFIG [--out DIR]
Writes NAME_chip.gds, result.json and two netlists for sim/chip.py: NAME_chip.filled.spice counts
every piece of fill as grounded, NAME_chip.unfilled.spice has no fill."""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from muxts import config, esd, spice  # noqa: E402
from muxts.layout import antenna, chip, fill, latchup, verify  # noqa: E402
from muxts.layout.wires import Wires  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config")
    ap.add_argument("--out", default="")
    ap.add_argument("--reuse", action="store_true", help="take the output of generate_fill.py from an earlier run")
    a = ap.parse_args()
    cfg = config.load(a.config)
    start, top = time.time(), f"{cfg.name}_chip"
    out = Path(a.out or f"out/{cfg.name}/chip")
    out.mkdir(parents=True, exist_ok=True)

    def done(what):
        print(f"{what}: {time.time() - start:.0f} s", flush=True)
    built = chip.build(cfg, out)
    bare, gds, sch = out / "unfilled.gds", out / f"{top}.gds", out / f"{top}.lvs_ref.spice"
    built.layout.write(str(bare))
    sch.write_text(spice.render(esd.chip(cfg, drawn=True)))
    done("drawn")
    pattern = out / "fill" / fill.PATTERN
    if not (a.reuse and pattern.exists()):
        fill.generate(bare, top, out / "fill")
    pieces = fill.add(bare, pattern, top, gds)
    done("filled")

    def extract(src, name, **kw):
        net = verify.extract(src, top, out / name, caps=True)
        Wires(net).simulation_netlist(out / f"{top}.{name}.spice", **kw)
        done(f"extracted {name}")
        return net.with_name(f"{top}.lvs.spice")

    def plates():
        fill.as_metal(gds, out / "plates.gds")
        return extract(out / "plates.gds", "filled", fill=True)

    def step(what, run):
        r = run()
        done(what)
        return r
    jobs = {"klayout": lambda: verify.klayout_drc(gds, top, out / "klayout"),
            "density": lambda: fill.density(gds, top, out / "density"),
            "bare": lambda: extract(bare, "unfilled"), "plates": plates,
            "antenna": lambda: antenna.check(gds), "taps": lambda: latchup.untapped(gds, latchup.NEAR),
            "windows": lambda: latchup.dense_windows(gds)}
    rules = verify.drc_tiled(gds, top, out / "drc")            # keeps every core busy by itself
    done("Magic DRC")
    with ThreadPoolExecutor(4) as ex:
        r = {k: ex.submit(step, k, run) for k, run in jobs.items()}
        r = {k: v.result() for k, v in r.items()}
    ok, text = verify.lvs(r["bare"], sch, top, out / "unfilled")
    res = {"name": top, "slots": cfg.slots, "width_um": round(built.width, 2), "height_um": round(built.height, 2),
           "fill_pieces": pieces, "drc_rules": rules, "klayout_rules": r["klayout"], "antenna_layers": r["antenna"],
           "beyond_6um_from_tap": r["taps"], "metal_windows": r["windows"], "density": r["density"],
           "lvs_match": ok, "lvs_result": text}
    good = ok and not (rules or r["klayout"] or r["antenna"] or r["taps"]
                       or any(d["above"] for d in r["windows"].values()) or any(d["out"] for d in r["density"].values()))
    (out / "result.json").write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())

"""Extract parasitic resistance and capacitance for sim/postlayout.py.

usage: python scripts/extract_layout.py CONFIG [--columns 5 11 15] [--out DIR]
Writes NAME.sim.spice (extracted circuit, ideal wires, all wire capacitance) and
NAME.wires.json (wire resistances of every DC slot: "all" from the device's local interconnect
upwards, "metal" from metal 1 upwards; "supply" has the resistance of the supply nets)."""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from muxts import array, config  # noqa: E402
from muxts.layout import core, verify  # noqa: E402
from muxts.layout.wires import Wires  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config")
    ap.add_argument("--columns", type=int, nargs="*", help="fill only these columns with slots")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    cfg = config.load(a.config)
    out = Path(a.out or f"out/{cfg.name}/extract")
    out.mkdir(parents=True, exist_ok=True)
    built = core.build(cfg, out, only=a.columns)
    gds = out / f"{cfg.name}.gds"
    built.layout.write(str(gds))
    with ThreadPoolExecutor() as ex:
        nets = {net: ex.submit(verify.extract, gds, cfg.name, out / net, True, supply=net)
                for net in verify.SUPPLIES}
        full, metal = (Wires(p) for p in ex.map(
            lambda local: verify.extract(gds, cfg.name, out / ("all" if local else "metal"), True, local=local),
            (True, False)))
    Wires(out / "all" / f"{cfg.name}.c.spice").simulation_netlist(out / f"{cfg.name}.sim.spice")
    sources = {s.index: s.unit.source for s in array.slots(cfg)
               if s.unit.spec.type in ("fet", "res")
               and (a.columns is None or s.index // cfg.array.rows in a.columns)}
    res = {name: {i: w.slot(i, bus) for i, bus in sources.items()}
           for name, w in (("all", full), ("metal", metal))}
    res["supply"] = {net: Wires(f.result()).supply(net) for net, f in nets.items()}
    (out / f"{cfg.name}.wires.json").write_text(json.dumps(res, indent=1) + "\n")
    print(out / f"{cfg.name}.sim.spice", len(sources), "slots with wire resistance")
    return 0


if __name__ == "__main__":
    sys.exit(main())

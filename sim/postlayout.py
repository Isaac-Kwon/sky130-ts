"""Repeat the main checks on netlists extracted from the layout, with parasitic
resistance and capacitance. Results go to reports/data/postlayout.json.

usage: python sim/postlayout.py NETLIST16 NETLIST256

NETLIST16 is the whole 16-slot core. NETLIST256 is the 256-slot core with only columns 11
and 15 filled (see scripts/extract_layout.py), which holds the farthest strong PMOS and
the open slots. All other wiring, decoders and column switches are in it."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import run_all  # noqa: F401  (sets the import path)
import bench
from muxts import array, sim
from run_all import CASES, DATA, _t3, cfg, far_slots

TT, SS = CASES[0], CASES[1]


def main() -> int:
    start = time.time()
    small, big = cfg("default"), cfg("array256")
    bench.EXTRACTED.update({small.name: Path(sys.argv[1]), big.name: Path(sys.argv[2])})
    duts = [s for s in array.slots(small) if s.unit.spec.type in ("fet", "res")]
    strong = [s for s in duts if s.unit.spec.type == "fet" and s.unit.spec.w / s.unit.spec.l > 40]
    far = [s for s in far_slots(big) if s.unit.source == "sfp"]
    out = {}
    for name, job in (
            ("small", lambda: _t3(small, duts, 2, (TT,), caps=True)),
            ("small_hot", lambda: _t3(small, strong, 2, (SS,), caps=False)),
            ("big", lambda: _t3(big, far, 2, (TT, SS), caps=False)),
            ("decoder", lambda: [
                dict(case=c, **bench.decoder_check(small, r["dec"], c[2])) for c, r in zip(
                    CASES, sim.run_many([bench.decoder_job(small, v, vdd, k, t, True)
                                         for k, t, v, vdd in CASES]))])):
        out[name] = job()
        (DATA / "postlayout.json").write_text(json.dumps(out, indent=1) + "\n")
        print(f"{name}: {time.time() - start:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

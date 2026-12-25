"""Repeat the main checks with the wiring extracted from the layout. Results go to
reports/data/postlayout.json.

usage: python sim/postlayout.py DIR20 DIR256 [step ...]
The folders are outputs of scripts/extract_layout.py. Steps are decoder, cap, dc20_metal,
dc20_all, dc256_metal and dc256_all (default: all); others keep their saved results.

Capacitance and decoder checks run on the extracted circuit itself. DC checks run on the
generated circuit, which already has more bus resistance than the layout, with the extracted
resistance between the sense taps and the device added to every DC slot. That is done twice:
"metal" counts metal 1 and up, "all" also counts the local interconnect and contacts inside
the PDK's device cells, which the bare reference model does not have."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import run_all  # noqa: F401  (sets the import path)
import bench
from muxts import array, sim
from run_all import CASES, DATA, _t3, cfg, far_slots

# Contact resistance matters most where the device carries the most current.
DC = (CASES[0], CASES[2])


def main() -> int:
    start = time.time()
    small, big = cfg("default"), cfg("array256")
    dirs = {small.name: Path(sys.argv[1]), big.name: Path(sys.argv[2])}
    wires = {n: json.loads((d / f"{n}.wires.json").read_text()) for n, d in dirs.items()}
    duts = {small.name: [s for s in array.slots(small) if s.unit.spec.type in ("fet", "res")],
            big.name: far_slots(big)}
    path = DATA / "postlayout.json"
    out = json.loads(path.read_text()) if path.exists() else {}
    out["wires"] = wires

    def dc(c, plane):
        bench.CONTACTS = {c.name: {int(i): (r["k_drain"], r["k_source"])
                                   for i, r in wires[c.name][plane].items()}}
        rows = _t3(c, duts[c.name], 2, DC if c is small else DC[:1], caps=False)["dc"]
        bench.CONTACTS = {}
        return [{k: v for k, v in r.items() if k != "curves"} for r in rows]

    def extracted(job, *args):
        bench.EXTRACTED = {n: d / f"{n}.sim.spice" for n, d in dirs.items()}
        jobs = [job(*a) for a in args]
        bench.EXTRACTED = {}
        return sim.run_many(jobs)

    def caps():
        runs = [(c, case) for c in (small, big) for case in (CASES if c is small else CASES[:1])]
        res = extracted(bench.cap_job, *[(c, v, k, t) for c, (k, t, v, _) in runs])
        return [dict(slots=c.slots, case=case, open=o, rows=x) for (c, case), r in zip(runs, res)
                for o, x in [bench.cap_compare(c, r)]]

    def decoder():
        res = extracted(bench.decoder_job, *[(small, v, vdd, k, t, True) for k, t, v, vdd in CASES])
        return [dict(case=c, **bench.decoder_check(small, r["dec"], c[2])) for c, r in zip(CASES, res)]

    steps = [("decoder", decoder), ("cap", caps)]
    steps += [(f"dc{c.slots}_{p}", lambda c=c, p=p: dc(c, p)) for c in (small, big) for p in ("metal", "all")]
    for name, job in steps:
        if sys.argv[3:] and name not in sys.argv[3:]:
            continue
        out[name] = job()
        path.write_text(json.dumps(out, indent=1) + "\n")
        print(f"{name}: {time.time() - start:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

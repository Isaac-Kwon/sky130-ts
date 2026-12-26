"""Check the ready-made arrays of every size in SPICE: decoder, current error of the hardest
devices and capacitor error. Results go to reports/data/sizes.json, one entry per size.

usage: python sim/sizes.py [SLOTS ...]     (default: 64 128 512 1024; 256 has its own, fuller runs)"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from run_all import CASES, DATA, DC_CASES, _t3, decoder_path, far_slots  # also sets the import path
import bench
from muxts import array, config, sim


def hard_slots(c) -> list:
    """far_slots, and the devices with the smallest currents, which suffer most from leakage."""
    ss = array.slots(c)
    weak = [max((s for s in ss if s.unit.spec.type == "res"), key=lambda s: ("xhigh" in s.unit.spec.model, s.unit.spec.l, s.index)),
            max((s for s in ss if s.unit.source == "sfp"), key=lambda s: (s.unit.spec.l / s.unit.spec.w, s.index))]
    return list({s.index: s for s in far_slots(c) + weak}.values())


def decoder(c) -> list[dict]:
    """Large arrays go in pieces of eight slots, because a run keeps all its waveforms in memory."""
    path = decoder_path(c)
    n = 8 if c.slots > 512 else len(path)
    parts = [(case, path[k:k + n]) for case in CASES for k in range(0, len(path), n)]

    def run(part) -> dict:
        (corner, temp, vsw, vdd), p = part
        for visit in (p, path[:1] + p):      # some addresses do not converge as the starting point
            try:
                r = sim.run(**bench.decoder_job(c, vsw, vdd, corner, temp, visit=visit))
                return bench.decoder_check(c, r["dec"], vsw, visit)
            except sim.SimError as e:
                error = e
        raise error

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        res = list(pool.map(run, parts))
    out = {}
    for (case, _), got in zip(parts, res):
        sofar = out.setdefault(case, dict(case=case, visited=len(path), max_on=0, errors=[]))
        sofar["max_on"] = max(sofar["max_on"], got["max_on"])
        sofar["errors"] += got["errors"]
    return list(out.values())


def currents(c) -> dict:
    """The cold cases leave out the units of the other columns, whose leakage is negligible there.
    When hot it is not: their column switches and sense switches still leak."""
    out = {"dc": [], "unsettled": 0, "points": 0}
    for alone in (False, True):
        r = _t3(c, hard_slots(c), coarse=2, cases=[x for x in DC_CASES if (x[1] < 0) == alone], caps=False, alone=alone)
        for row in r["dc"]:
            row.pop("curves", None)
        for k in out:
            out[k] += r[k]
    return out


def capacitors(c, options: str = bench.OPTIONS) -> list[dict]:
    """The farthest copy of each size, at 1 MHz as recommended for high temperature."""
    far = {s.label: s.index for s in array.slots(c) if s.unit.spec.type == "cap"}
    res = sim.run_many([bench.cap_job(c, vsw, corner, temp, 1e6, list(far.values()), options) for corner, temp, vsw, _ in DC_CASES])
    return [dict(case=case, freq=1e6, open=o, rows=x) for case, r in zip(DC_CASES, res) for o, x in [bench.cap_compare(c, r)]]


def offsets(c) -> list[dict]:
    """The strongest PMOS in the corner with the most leakage again, with the error of the sense pads
    measured at zero current and taken out."""
    s, (corner, temp, vsw, _) = hard_slots(c)[2], DC_CASES[-1]
    vs = c.supplies.vsp
    base = sim.run(**bench.open_job(c, vsw, array.column_open(c, s), True, corner, temp, sense=True))["open"]
    line = bench.sense_offsets(base, vs)
    r = sim.run(**bench.compare_job(c, vsw, s, corner, temp, coarse=2, offsets=line))
    got = bench.compare(c, s, r, bench.settled(base[:, :2])[0], step=0.1)
    at = vs - 0.1
    return [dict(got, case=DC_CASES[-1], drain_mv=1e3 * float(np.polyval(line[0], at)), source_mv=1e3 * float(np.polyval(line[1], at)))]


def main() -> int:
    f = DATA / "sizes.json"
    out = json.loads(f.read_text()) if f.exists() else {}
    for n in sys.argv[1:] or ("64", "128", "512", "1024"):
        c = config.load(n)
        out[n] = {}
        for step in (decoder, currents, offsets, capacitors):
            t = time.time()
            out[n][step.__name__] = r = step(c)
            f.write_text(json.dumps(out) + "\n")
            worst = (max(x["max_on"] for x in r), sum(len(x["errors"]) for x in r)) if step is decoder else \
                [(k, max(x["err"] for x in r["dc"] if x["kind"] == k)) for k in ("fet", "res")] if step is currents else \
                r[0]["err"] if step is offsets else max(y["err"] for x in r for y in x["rows"])
            print(n, step.__name__, worst, f"{time.time() - t:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

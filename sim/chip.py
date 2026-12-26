"""Repeat the checks of an array with its pads, ESD protection and density fill. Results go to
reports/data/chip.json, one entry per size.

usage: python sim/chip.py SLOTS DIR [step ...]
DIR is the output of scripts/build_chip.py. Steps (default: all) are
  currents    the hardest FETs and resistors, generated circuit with pads and ESD protection
  offsets     the strongest PMOS at SF, 125 C with the error of the sense pads taken out
  capacitors  the farthest copy of each size at 1 MHz, circuit extracted from the filled chip
  floating    the same without the capacitance of the fill, the other limit of its effect
  decoder     every row and column once, circuit extracted from the filled chip
  health      the self check: a healthy array in every corner and two broken ones"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import sizes  # noqa: F401  (sets the import path)
import bench
import health as hsim
from muxts import array, config, health, sim
from run_all import ALL_CASES, CASES, DATA, ROOT, decoder_path

R_FORCE = 2.0      # ohm, above the drawn wire between any force pad and the core


def main() -> int:
    c, folder = config.load(sys.argv[1]), Path(sys.argv[2])
    f = DATA / "chip.json"

    def extracted(name, run):
        bench.EXTRACTED = {c.name: folder / f"{c.name}_chip.{name}.spice"}
        try:
            return run()
        finally:
            bench.EXTRACTED = {}

    def pads(run):
        bench.PADS = R_FORCE
        try:
            return run(c)
        finally:
            bench.PADS = None

    def decoder():
        path = decoder_path(c)
        parts = [(case, path[k:k + 4]) for case in CASES for k in range(0, len(path), 4)]    # short pieces, side by side
        res = sim.run_many([bench.decoder_job(c, vsw, vdd, k, t, visit=p, options=bench.LOOSE) for (k, t, vsw, vdd), p in parts])
        return [dict(case=case, visited=len(p), **bench.decoder_check(c, r["dec"], case[2], p)) for (case, p), r in zip(parts, res)]

    def self_check():
        p = health.plan(c, health.reference(c, ROOT / "data" / "health.json"))
        every = {x.name: x for x in p.shows}
        runs = [(None, k) for k in ALL_CASES] + [(every[n], ALL_CASES[0]) for n in (
            "address line a0 stuck low", "PMOS source path open")]
        out = []
        for (x, case), r in zip(runs, sim.run_many([hsim.readings_job(c, x, p.locate, k, R_FORCE) for x, k in runs])):
            wrong, guess = health.diagnose(p, {q: abs(r[f"r{k}"]) for k, q in enumerate(p.locate)})
            out.append(dict(case=case, fault=x.name if x else None, wrong=len(wrong), guess=[g.name for g, _ in guess]))
        return out

    def currents(c):
        """Above 512 slots, only the FET and the resistor that had the largest error without pads."""
        if c.slots > 512:
            known = [x for x in json.loads((DATA / "sizes.json").read_text())[str(c.slots)]["currents"]["dc"] if x["case"][0] != "sf"]
            worst = {max((x for x in known if x["kind"] == k), key=lambda x: x["err"])["slot"] for k in ("fet", "res")}
            pick = [s for s in array.slots(c) if s.index in worst]
            sizes.hard_slots = lambda _: pick
        return sizes.currents(c)

    tolerance = bench.LOOSE if c.slots > 512 else bench.OPTIONS
    steps = {"currents": lambda: pads(currents), "offsets": lambda: pads(sizes.offsets),
             "capacitors": lambda: extracted("filled", lambda: sizes.capacitors(c, tolerance)),
             "floating": lambda: extracted("unfilled", lambda: sizes.capacitors(c, tolerance)),
             "decoder": lambda: extracted("filled", decoder), "health": self_check}

    def short(name, r):
        if name == "currents":
            return {(*x["case"][:2], k): f"{max(y['err'] for y in r['dc'] if y['kind'] == k and y['case'] == x['case']):.3%}"
                    for x in r["dc"] for k in ("fet", "res")}
        if name in ("capacitors", "floating"):
            return {(*x["case"][:2],): (f"{max(y['err'] for y in x['rows']):.3%}", f"open {x['open']:.3g}") for x in r}
        if name == "offsets":
            return f"{r[0]['err']:.3%}"
        if name == "decoder":
            return max(x["max_on"] for x in r), sum(len(x["errors"]) for x in r)
        return [(x["case"][0], x["fault"], x["wrong"], x["guess"]) for x in r]
    for name in sys.argv[3:] or steps:
        t = time.time()
        r = steps[name]()
        out = json.loads(f.read_text()) if f.exists() else {}      # steps may run side by side
        out.setdefault(str(c.slots), {})[name] = r
        f.write_text(json.dumps(out) + "\n")
        print(c.slots, name, short(name, r), f"{time.time() - t:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Repeat the main checks with the wiring extracted from the layout. Results go to
reports/data/postlayout.json.

usage: python sim/postlayout.py DIR20 DIR256 [step ...]
The folders are outputs of scripts/extract_layout.py. Steps (default: all) are
  decoder20 decoder256  every slot, or every row and column once, on the extracted circuit
  decoder20_supply decoder256_supply  the same with the highest extracted resistance of
                        each supply net in series with the whole circuit, which is pessimistic
  cap20 cap256          capacitors on the extracted circuit, 100 kHz and 1 MHz
  dc20                  every DC slot of the small array, five corners
  dc256_CORNER          every different FET and resistor of the large array, one corner
Steps that are not named keep their saved results.

DC checks run on the generated circuit, which already has more bus resistance than the
layout, with the extracted resistance between the sense taps and the device added. "all"
counts the local interconnect and contacts inside the PDK's device cells, which the bare
reference model does not have. "metal" counts metal 1 and up only. For the large array it
is simulated without the units of the other columns, which adds no leakage of theirs but
shows the effect of the wiring, and only done in the TT and FF conditions. At -40 C, where
the other columns leak next to nothing and the full circuit takes hours, "all" leaves them
out too; the step "check_alone" compares that with the full array for a few devices."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import run_all  # noqa: F401  (sets the import path)
import bench
from muxts import array, sim
from run_all import ALL_CASES, CASES, DATA, _t3, cfg, decoder_path, distinct


CHECKED = ("nfet_01v8_w0p42_l0p15", "nfet_01v8_w0p42_l2", "nfet_01v8_w1_l0p15", "nfet_01v8_w2_l0p15",
           "nfet_01v8_w5_l0p15", "pfet_01v8_w5_l0p15", "res_high_po_0p35_l10", "res_xhigh_po_0p35_l80")

CURVES = DATA.parent / "curves"


def main() -> int:
    start = time.time()
    small, big = cfg("default"), cfg("array256")
    dirs = {small.name: Path(sys.argv[1]), big.name: Path(sys.argv[2])}
    wires = {n: json.loads((d / f"{n}.wires.json").read_text()) for n, d in dirs.items()}
    path = DATA / "postlayout.json"
    out = json.loads(path.read_text()) if path.exists() else {}
    out["wires"] = wires

    def dc(c, plane, cases, coarse, alone, duts=None):
        bench.CONTACTS = {c.name: {int(i): (r["k_drain"], r["k_source"])
                                   for i, r in wires[c.name][plane].items()}}
        res = _t3(c, duts or distinct(c), coarse, cases, caps=False, alone=alone, curves=True)
        bench.CONTACTS = {}
        if plane == "all" and not duts:      # raw sweeps: gate or drain pad, i(df), i(bare), v(df), v(ds), v(ss)
            CURVES.mkdir(parents=True, exist_ok=True)
            CURVES.joinpath(f"{c.name}_{'_'.join(k[0] for k in cases)}.json").write_text(json.dumps(res["dc"]))
        return {"unsettled": res["unsettled"], "points": res["points"],
                "dc": [{k: v for k, v in r.items() if k != "curves"} for r in res["dc"]]}

    def extracted(job, *args):
        bench.EXTRACTED = {n: d / f"{n}.sim.spice" for n, d in dirs.items()}
        jobs = [job(*a) for a in args]
        bench.EXTRACTED = {}
        return sim.run_many(jobs)

    def caps(c):
        runs = [(case, f) for f in (1e5, 1e6) for case in ALL_CASES[:4]]
        res = extracted(bench.cap_job, *[(c, v, k, t, f) for (k, t, v, _), f in runs])
        return [dict(slots=c.slots, case=case, freq=f, open=o, rows=x) for (case, f), r in zip(runs, res)
                for o, x in [bench.cap_compare(c, r)]]

    def decoder(c, visit, r=None):
        res = extracted(bench.decoder_job, *[(c, v, vdd, k, t, True, False, visit, r) for k, t, v, vdd in CASES])
        return [dict(slots=c.slots, case=case, visited=len(visit or range(c.slots)),
                     peak=dict(zip(("vdd", "vsw", "vss"), abs(r["pads"][:, 1:]).max(axis=0).tolist())),
                     standing=dict(zip(("vdd", "vsw", "vss"), abs(r["pads"][0, 1:]).tolist())),
                     **bench.decoder_check(c, r["dec"], case[2], visit)) for case, r in zip(CASES, res)]

    def highest(c):
        return {n: r["highest"] for n, r in wires[c.name]["supply"].items()}

    steps = {"decoder20": lambda: decoder(small, None),
             "decoder256": lambda: decoder(big, decoder_path(big)),
             "decoder20_supply": lambda: decoder(small, None, highest(small)),
             "decoder256_supply": lambda: decoder(big, decoder_path(big), highest(big)),
             "cap20": lambda: caps(small), "cap256": lambda: caps(big),
             "dc20": lambda: {p: dc(small, p, ALL_CASES, 2, False) for p in ("metal", "all")}}
    for case in ALL_CASES:
        steps[f"dc256_{case[0]}"] = lambda case=case: {
            **({"metal": dc(big, "metal", (case,), 4, True)} if case[0] in ("tt", "ff") else {}),
            "all": dc(big, "all", (case,), 4, case[1] < 0)}

    def check_alone():
        case, picked = ALL_CASES[2], [s for s in distinct(big) if s.label in CHECKED]
        return [{"slot": a["slot"], "label": a["label"], "case": case, "alone": a["err"], "full": f["err"],
                 "drop_alone": a["drop"], "drop_full": f["drop"]}
                for a, f in zip(*(dc(big, "all", (case,), 4, x, picked)["dc"] for x in (True, False)))]

    steps["check_alone"] = check_alone
    for name in sys.argv[3:] or steps:
        out[name] = steps[name]()
        path.write_text(json.dumps(out, indent=1) + "\n")
        print(f"{name}: {time.time() - start:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

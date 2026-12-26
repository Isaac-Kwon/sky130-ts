"""Run the testbenches and save raw results as JSON in reports/data.

usage: python sim/run_all.py [t1] [t2] [t3] [t3big] [t3bigcap] [t4]     (default: all)
Then:  python sim/report.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bench  # noqa: E402
from muxts import array, config, sim  # noqa: E402
from muxts.characterize import CONDITIONS, ron_curves  # noqa: E402
from muxts.config import SwitchSlice  # noqa: E402

DATA = ROOT / "reports" / "data"
# corner, temperature, switch supply, logic supply
CASES = (("tt", 27, 5.0, 1.8), ("ss", 125, 4.5, 1.62), ("ff", -40, 5.5, 1.98))
# Hardest case for the 1.8 V to 5 V level shifter: weak 1.8 V drive, strong pull-up supply.
SHIFT_CASES = (("ss", -40, 5.5, 1.62), ("sf", -40, 5.5, 1.62), ("fs", -40, 5.5, 1.62))
# At high temperature the leakage is largest with fast PMOS and slow NMOS.
DC_CASES = CASES + (("sf", 125, 4.5, 1.62),)
LV = SwitchSlice(5.0, 10.0, 0.15, "nfet_01v8", "pfet_01v8")


# All five process corners, for the runs with extracted wiring.
ALL_CASES = DC_CASES + (("fs", -40, 5.5, 1.98),)


def distinct(c) -> list:
    """The last (farthest) copy of every different FET and resistor of an array."""
    return list({s.label: s for s in array.slots(c) if s.unit.spec.type in ("fet", "res")}.values())


def cfg(name: str):
    return config.load(ROOT / "configs" / f"{name}.yaml")


def t1() -> dict:
    points = [(SwitchSlice(), v) for v in (4.5, 5.0, 5.5, 3.0, 3.3)] + [(LV, 1.62), (LV, 1.8)]
    volts, rons = ron_curves(points)
    return {"conditions": CONDITIONS, "curves": [
        dict(device="1.8 V" if sl is LV else "5 V", vsw=v, v=x.tolist(), ron=r.tolist())
        for (sl, v), x, r in zip(points, volts, rons)]}


def decoder_path(c) -> list[int]:
    """Slots that together use every row line and every column line."""
    rows, cols = c.array.rows, c.array.cols
    return [k % cols * rows + (5 * k + 3) % rows for k in range(max(rows, cols))]


def t2() -> dict:
    d, s, l = cfg("default"), cfg("small12"), cfg("large64")
    runs = [(l, CASES[0], False, False), (d, CASES[0], True, False)]
    runs += [(d, c, False, False) for c in CASES]
    runs += [(s, c, False, False) for c in CASES + SHIFT_CASES]
    runs += [(s, CASES[0], False, True)]
    big = cfg("array256")
    path = decoder_path(big)
    runs += [(big, c, False, False) for c in CASES]
    visits = [path if c is big else None for c, *_ in runs]
    res = sim.run_many([bench.decoder_job(c, vsw, vdd, corner, temp, full, hold, v)
                        for (c, (corner, temp, vsw, vdd), full, hold), v in zip(runs, visits)])
    return {"runs": [dict(slots=c.slots, case=case, full=full, hold_en=hold,
                          visited=len(v or range(c.slots)),
                          **bench.decoder_check(c, r["dec"], case[2], v))
                     for (c, case, full, hold), v, r in zip(runs, visits, res)]}


def far_slots(c) -> list:
    """The hardest slots of a large array: the strongest FET of each polarity and the
    lowest resistor, each in its last (farthest) copy, plus the first device."""
    ss = array.slots(c)
    fets = [s for s in ss if s.unit.spec.type == "fet"]
    out = [next(s for s in ss if s.unit.has_gate)]
    for bus in ("sfn", "sfp"):
        out.append(max((s for s in fets if s.unit.source == bus),
                       key=lambda s: (s.unit.spec.w / s.unit.spec.l, s.index)))
    out.append(min((s for s in ss if s.unit.spec.type == "res" and "xhigh" not in s.unit.spec.model),
                   key=lambda s: (s.unit.spec.l, -s.index)))
    return out


def t3() -> dict:
    d = cfg("default")
    return _t3(d, [s for s in array.slots(d) if s.unit.spec.type in ("fet", "res")])


def t3big() -> dict:
    big = cfg("array256")
    return _t3(big, far_slots(big), coarse=2, caps=False)


def t3bigcap() -> dict:
    """At 125 °C leakage couples the off capacitors to the bus, less so at 1 MHz."""
    big = cfg("array256")
    runs = [(case, f) for f in (1e5, 1e6) for case in CASES]
    res = sim.run_many([bench.cap_job(big, vsw, c, t, f) for (c, t, vsw, _), f in runs])
    return {"cap": [dict(case=case, freq=f, open=o, rows=x) for (case, f), r in zip(runs, res)
                    for o, x in [bench.cap_compare(big, r)]]}


def _t3(d, duts, coarse: int = 1, cases=DC_CASES, caps: bool = True,
        alone: bool = False, curves: bool = False) -> dict:
    runs = [(case, s) for case in cases for s in duts]
    # Fine sweeps run as separate jobs. Coarse ones share a job, since loading the models takes longer.
    split = (("lin",), ("sat",), ("out",)) if coarse == 1 else (("lin", "sat", "out"),)
    jobs = [(k, names) for k, (_, s) in enumerate(runs) for names in (split if s.unit.has_gate else (("out",),))]
    res = [{} for _ in runs]
    done = sim.run_many([bench.compare_job(d, runs[k][0][2], runs[k][1], *runs[k][0][:2], names, coarse,
                                           alone) for k, names in jobs])
    dropped = points = base_points = 0
    for (k, _), r in zip(jobs, done):
        for name in r:
            points += len(r[name])
            r[name], n = bench.possible(r[name], runs[k][0][2])
            dropped += n
        res[k].update(r)
    ref = {s.index: array.column_open(d, s) for s in duts}
    col = {k: o.index for k, o in ref.items()}
    base = {(case, s.unit.source, col[s.index]): ref[s.index] for case in cases for s in duts}
    opens = dict(zip(base, sim.run_many(
        [bench.open_job(d, vsw, o, bus == "sfp", c, t, alone) for ((c, t, vsw, _), bus, _), o in base.items()])))
    for k, r in opens.items():
        base_points += len(r["open"])
        opens[k]["open"], n = bench.settled(r["open"])
        dropped += n
    rows = []
    for (case, s), r in zip(runs, res):
        row = dict(case=case, **bench.compare(d, s, r, opens[case, s.unit.source, col[s.index]]["open"],
                                              step=0.05 * coarse))
        if "lin" in r:
            row["vt_mux"], row["vt_bare"] = (bench.vt_extrapolated(r["lin"], k) for k in (1, 2))
        if curves or case == CASES[0]:
            row["curves"] = {k: r[k].tolist() for k in ("lin", "sat", "out") if k in r}
        rows.append(row)
    ac = sim.run_many([bench.cap_job(d, vsw, c, t) for c, t, vsw, _ in cases]) if caps else []
    return {"dc": rows, "unsettled": dropped, "points": points + base_points, "cap": [dict(case=case, open=o, rows=x) for case, r in zip(cases, ac)
                                for o, x in [bench.cap_compare(d, r)]]}


def t4() -> dict:
    runs = [(c, case) for c in (cfg("default"), cfg("large64"), cfg("array256"))
            for case in (("tt", 27, 5.0), ("tt", 125, 5.0), ("ff", 125, 5.5))]
    res = sim.run_many([bench.leakage_job(c, vsw, corner, t) for c, (corner, t, vsw) in runs])
    return {"runs": [dict(slots=c.slots, case=case, **bench.leakage(r))
                     for (c, case), r in zip(runs, res)]}


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[1:] or ("t1", "t2", "t3", "t3big", "t3bigcap", "t4"):
        start = time.time()
        (DATA / f"{name}.json").write_text(json.dumps(globals()[name](), indent=1) + "\n")
        print(f"{name}: {time.time() - start:.0f} s", flush=True)

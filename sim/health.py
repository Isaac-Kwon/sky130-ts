"""Check the self check: put faults into the full circuit, take the readings of the short
list and see whether the diagnosis names the fault. Results go to reports/data/health.json.

usage: python sim/health.py [CONFIG]"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace

import run_all  # noqa: F401  (sets the import path)
from muxts import array, config, esd, health, sim
from muxts.spice import Subckt, num, render
from run_all import ALL_CASES, DATA, ROOT


def inject(top: Subckt, f: health.Fault | None) -> None:
    """Break one line of the circuit."""
    def swap(match, old: str, new: str) -> None:
        hit = [i for i, x in enumerate(top.instances) if match(x.name) and old in x.nets]
        if not hit:
            raise ValueError(f"nothing to break on {old}")
        for i in hit:
            x = top.instances[i]
            top.instances[i] = replace(x, nets=tuple(new if n == old else n for n in x.nets))
    if f is None:
        return
    level = ("vss", "vsw")[max(f.value, 0)]
    if f.kind == "addr":
        swap(lambda n: n == "Xdec", f"a{f.where}_h", level)
    elif f.kind == "bridge":                 # the stronger low side of the buffers wins
        top.resistor("fault", f"a{f.where}_h", f"a{f.where + 1}_h", 1.0)
    elif f.kind == "row":
        swap(lambda n: n.startswith("Xu"), f"row{f.where}", level)
    elif f.kind == "col":
        swap(lambda n: n.startswith(("Xu", "Xcs")), f"col{f.where}", level)
    elif f.where == 1:
        swap(lambda n: n.startswith("Xu"), "g", "g_open")
        top.resistor("fault", "g_open", "vss", 1e9)
    else:
        bus = {0: "df", 2: "sfn", 3: "sfp"}[f.where]
        swap(lambda n: n == f"R{bus}t0", bus, f"{bus}_open")


def readings_job(cfg, fault, todo, case, r_force: float | None = None) -> dict:
    """r_force: with pads and ESD protection, and this much wire at the force pads."""
    corner, temp, vsw, vdd = case
    top = array.array(cfg)
    inject(top, fault)
    if r_force is not None:
        top = esd.chip(cfg, core=top, r_force=r_force)
    n = array.address_bits(cfg)
    deck = [sim.plain_diodes(render(top)), f"Vvsw vsw 0 {vsw}\nVvdd vdd 0 {vdd}\nVvss vss 0 0\nVen en 0 {vdd}",
            f"Xdut {' '.join(top.ports)} {top.name}",
            "Vsfn sfn 0 0\nVsfp sfp 0 0\nVg g 0 0\nVdf src 0 0",
            f"Bl src df i = {health.LIMIT}*tanh(v(src,df)*100)",
            ".option gmin=1e-14 abstol=1e-13 rshunt=1e12 itl1=400 klu"]
    deck += [f"Va{b} a{b} 0 0" for b in range(n)]
    slots, ctl = array.slots(cfg), []
    for k, (i, on) in enumerate(todo):
        b = health.bias(cfg, slots[i].unit.source, on)
        ctl += [f"alter Va{j} dc = {vdd * (slots[i].address >> j & 1)}" for j in range(n)]
        ctl += [f"alter Vdf dc = {b['df']}", f"alter Vg dc = {b['g']}", f"alter Vsfp dc = {b['sfp']}",
                "op", f"let r{k} = i(Vdf)", f"print r{k}"]
    return dict(deck="\n".join(deck), control="\n".join(ctl), corner=corner, temp=temp)


def main() -> int:
    start = time.time()
    cfg = config.load(sys.argv[1] if len(sys.argv) > 1 else ROOT / "configs" / "array256.yaml")
    p = health.plan(cfg, health.reference(cfg, ROOT / "data" / "health.json"))
    every = {f.name: f for f in p.shows}
    top_bit = array.address_bits(cfg) - 1
    names = ["address line a0 stuck low", "address line a2 stuck high", f"address line a{top_bit} stuck low",
             "address lines a1 and a2 shorted, low wins", "row 0 never selected", "row 5 always selected",
             "column 3 never selected", "column 9 always selected", "gate path open or stuck off",
             "PMOS source path open"]
    runs = [(None, c) for c in ALL_CASES] + [(every[n], ALL_CASES[0]) for n in names]
    res = sim.run_many([readings_job(cfg, f, p.locate, c) for f, c in runs])
    out = []
    for (f, case), r in zip(runs, res):
        got = {q: abs(r[f"r{k}"]) for k, q in enumerate(p.locate)}
        wrong, guess = health.diagnose(p, got)
        out.append({"fault": f.name if f else None, "case": case, "wrong": len(wrong),
                    "guess": [g.name for g, _ in guess], "match": guess[0][1] if guess else None,
                    "readings": [[*q, i] for q, i in got.items()]})
        print(f"{f.name if f else 'healthy'} | {case[0]} {case[1]} | {len(wrong)} wrong | "
              f"{', '.join(g.name for g, _ in guess) or 'no fault'}", flush=True)
    DATA.joinpath("health.json").write_text(json.dumps(
        {"slots": cfg.slots, "faults": len(p.shows), "missed": [f.name for f in p.missed],
         "twins": [[a.name, b.name] for a, b in p.twins], "least": min(len(v) for v in p.shows.values()),
         "quick": len(p.quick), "locate": len(p.locate), "all": len(p.expected), "runs": out}, indent=1) + "\n")
    print(f"{time.time() - start:.0f} s")
    # A short is found when its lines are named; a real one follows neither "wins" rule exactly
    line = lambda name: name.split(",")[0]
    good = all({line(g) for g in x["guess"]} == {line(x["fault"])} if x["fault"] else not x["wrong"] for x in out)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())

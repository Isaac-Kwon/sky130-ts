"""Simulate the switch slice and each DUT alone, over corners and temperature.

Results are cached in one JSON file. The build step reads only that file, so
generating a netlist never needs a simulator once the data exists.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from . import cells, sim, units
from .config import Config, SwitchSlice, UnitSpec
from .spice import Subckt, render

TEMPS = (-40, 27, 125)
CONDITIONS = tuple((c, t) for c in sim.CORNERS for t in TEMPS)
STEPS = 100


def vsw_points(cfg: Config) -> list[float]:
    s = cfg.supplies
    return [round(s.vsw * k, 4) for k in (1 - s.vsw_tol, 1.0, 1 + s.vsw_tol)]


def switch_key(sl: SwitchSlice, vsw: float) -> str:
    return f"{sl.key}@{vsw:g}"


def dut_key(u: UnitSpec, vdd: float) -> str:
    return f"{u.key}@{vdd:g}"


def ron_deck(points: list[tuple[SwitchSlice, float]]) -> tuple[str, str]:
    """Small-signal Ron of one slice (10 mV across it) against the pass voltage."""
    subs, deck, ctl = [], [], []
    for i, (sl, v) in enumerate(points):
        tg = cells.tgate(sl, 1)
        tg.name += f"_{i}"
        subs.append(tg)
        deck += [f"Vs{i} s{i} 0 {v}", f"Va{i} a{i} 0 0", f"Vb{i} b{i} a{i} -0.01",
                 f"X{i} a{i} b{i} s{i} 0 s{i} 0 {tg.name}"]
        ctl += [f"dc Va{i} 0 {v} {v / STEPS}", f"wrdata ron{i}.data i(Vb{i})"]
    return render(*subs) + "\n".join(deck), "\n".join(ctl)


def ron_curves(points, conditions=CONDITIONS) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """For each point: the voltage grid, and Ron[condition, voltage]."""
    deck, ctl = ron_deck(points)
    res = sim.run_many([dict(deck=deck, control=ctl, corner=c, temp=t) for c, t in conditions])
    volts = [res[0][f"ron{i}"][:, 0] for i in range(len(points))]
    rons = [np.array([0.01 / np.abs(r[f"ron{i}"][:, 1]) for r in res]) for i in range(len(points))]
    return volts, rons


def _dut_currents(specs: list[UnitSpec], vdd: float) -> dict[str, float]:
    """Largest DC current of each DUT at full bias over all conditions."""
    subs, deck, names = [], [], []
    for i, u in enumerate(specs):
        unit = units.make(u)
        s = Subckt(f"dut{i}", ("d", "gi", unit.source, "vss"))
        unit.dut(s)
        subs.append(s)
        pmos = unit.source == "sfp"
        vd, vg, vs = (0, 0, vdd) if pmos else (vdd, vdd, 0)
        deck += [f"Vd{i} d{i} 0 {vd}", f"Vg{i} g{i} 0 {vg}", f"Vs{i} s{i} 0 {vs}",
                 f"X{i} d{i} g{i} s{i} 0 dut{i}"]
        names.append(f"i(vd{i})")
    jobs = [dict(deck=render(*subs) + "\n".join(deck),
                 control="op\n" + "\n".join(f"print {n}" for n in names), corner=c, temp=t)
            for c, t in CONDITIONS]
    res = sim.run_many(jobs)
    return {dut_key(u, vdd): max(abs(r[n]) for r in res) for u, n in zip(specs, names)}


def load(path: str | Path) -> dict:
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else {"switch": {}, "dut_imax": {}}


def characterize(cfg: Config, path: str | Path) -> dict:
    """Add whatever this configuration needs and the cache does not have yet."""
    data = load(path)
    need = [(cfg.slice, v) for v in vsw_points(cfg)
            if switch_key(cfg.slice, v) not in data["switch"]]
    if need:
        for (sl, v), volts, ron in zip(need, *ron_curves(need)):
            i = np.unravel_index(ron.argmax(), ron.shape)
            data["switch"][switch_key(sl, v)] = {
                "v": [round(float(x), 4) for x in volts],
                "ron_worst": [round(float(x), 2) for x in ron.max(axis=0)],
                "ron_tt27": [round(float(x), 2) for x in ron[CONDITIONS.index(("tt", 27))]],
                "worst_at": list(CONDITIONS[i[0]]),
            }
    vdd = cfg.supplies.vdd
    # Names and layout flags do not change the current.
    specs = {u.key: replace(u, name="", waiver="") for u in cfg.units if u.type in ("fet", "res")}
    todo = [u for u in specs.values() if dut_key(u, vdd) not in data["dut_imax"]]
    if todo:
        data["dut_imax"].update(_dut_currents(todo, vdd))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data

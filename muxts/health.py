"""Self check of an array with DC readings: what a healthy array reads, which line is
broken when it does not, and how few readings are enough to tell.

One reading is the drain pad current of one slot at a fixed bias, with the gate on or off:
  NMOS, R, C, short, open   df and g at vdd, sfn and sfp at 0 V   (gate off: g at 0 V)
  PMOS                      sfp at vsp, df and g vdd below it, sfn at 0 V (gate off: g at vsp)
with the instrument's current limit at LIMIT. No sense loop is needed. The expected
currents come from SPICE of one slot of each kind (reference). Faults are modelled as a wrong
set of selected rows and columns; the current of every selected slot adds up. sim/health.py checks that
model against the full circuit with faults put in."""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from . import array, cells, sim, units
from .characterize import switch_key
from .config import Config
from .spice import Subckt, render

LIMIT = 5e-3     # A, current limit of the instrument during the check
FLOOR = 1e-6     # A, smaller currents count as none: leakage at 125 C stays below it
FACTOR = 2.0     # a reading this far from the expected one counts as wrong. The process
                 # corners stay well within it.
MODES = ("sfn", "sfp")
Reading = tuple[int, bool]       # slot, gate on


@dataclass(frozen=True)
class Fault:
    name: str
    kind: str                    # addr, bridge, row, col or bus
    where: int = -1
    value: int = -1


def bias(cfg: Config, mode: str, on: bool) -> dict[str, float]:
    s = cfg.supplies
    if mode == "sfn":
        return {"df": s.vdd, "g": s.vdd if on else 0.0, "sfn": 0.0, "sfp": 0.0}
    low = round(s.vsp - s.vdd, 6)
    return {"df": low, "g": low if on else s.vsp, "sfn": 0.0, "sfp": s.vsp}


def _key(cfg: Config, unit: units.Unit) -> str:
    return (f"{unit.spec.key}@{switch_key(cfg.slice, cfg.supplies.vsw)}x{cfg.switch.force}x{cfg.switch.column}"
            f"@{cfg.supplies.vdd:g},{cfg.supplies.vsp:g}")


def simulate(cfg: Config, corner: str = "tt", temp: float = 27) -> dict[str, list[float]]:
    """Current of each kind of slot behind its two switches: [sfn on, off, sfp on, off]."""
    kinds = {_key(cfg, s.unit): s.unit for s in array.slots(cfg)}
    top = Subckt("kinds", ("vsw", "vss", "g", "sfn", "sfp", *(f"df{i}" for i in range(len(kinds)))))
    for i, u in enumerate(kinds.values()):
        top.add(f"cs{i}", cells.column_switch(cfg.slice, cfg.switch.column),
                {"col": "vsw", "df": f"df{i}", "dfc": f"dfc{i}", "vsw": "vsw", "vss": "vss"})
        top.add(f"u{i}", u.subckt(cfg), {
            "row": "vsw", "col": "vsw", "df": f"dfc{i}", "sfn": "sfn", "sfp": "sfp", "ds": f"ds{i}",
            "ss": f"ss{i}", "g": "g", "vsw": "vsw", "vss": "vss"})
    deck = [render(top), f"Vvsw vsw 0 {cfg.supplies.vsw}\nVvss vss 0 0\nVg g 0 0\nVsfn sfn 0 0\nVsfp sfp 0 0",
            f"Xdut {' '.join(top.ports)} kinds", ".option gmin=1e-14 rshunt=1e12 klu"]
    names = [f"Vdf{i}" for i in range(len(kinds))]
    # The current limit is a foldback: 1 mohm up to LIMIT, then the voltage gives way.
    for i in range(len(kinds)):
        deck.append(f"Vdf{i} src{i} 0 0\nBl{i} src{i} df{i} i = {LIMIT}*tanh(v(src{i},df{i})*100)")
    ctl = []
    for mode in MODES:
        for on in (True, False):
            b = bias(cfg, mode, on)
            ctl += [f"alter Vg dc = {b['g']}", f"alter Vsfp dc = {b['sfp']}"]
            ctl += [f"alter {n} dc = {b['df']}" for n in names]
            ctl += ["op", f"wrdata {mode}{int(on)}.data " + " ".join(f"i({n})" for n in names)]
    res = sim.run("\n".join(deck), "\n".join(ctl), corner, temp)
    table = [abs(res[f"{m}{int(on)}"][0, 1:]) for m in MODES for on in (True, False)]
    return {k: [float(f"{t[i]:.4g}") for t in table] for i, k in enumerate(kinds)}


def reference(cfg: Config, path: str | Path) -> dict[str, list[float]]:
    """Expected currents, simulated once and kept in a file."""
    p = Path(path)
    data = json.loads(p.read_text()) if p.exists() else {}
    want = {_key(cfg, s.unit) for s in array.slots(cfg)}
    if want - set(data):
        data.update(simulate(cfg))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data


def faults(cfg: Config) -> list[Fault]:
    """Every single fault the check looks for."""
    n, word = array.address_bits(cfg), ("low", "high")
    out = [Fault(f"address line a{b} stuck {word[v]}", "addr", b, v) for b in range(n) for v in (0, 1)]
    out += [Fault(f"address lines a{b} and a{b + 1} shorted, {('low', 'high')[v]} wins", "bridge", b, v)
            for b in range(n - 1) for v in (0, 1)]
    for kind, count in (("row", cfg.array.rows), ("col", cfg.array.cols)):
        out += [Fault(f"{'row' if kind == 'row' else 'column'} {k} {('never', 'always')[v]} selected", kind, k, v)
                for k in range(count) for v in (0, 1)]
    return out + [Fault("drain force path open", "bus", 0), Fault("gate path open or stuck off", "bus", 1),
                  Fault("NMOS source path open", "bus", 2), Fault("PMOS source path open", "bus", 3)]


class Model:
    """Predicts readings of a healthy or faulty array."""

    def __init__(self, cfg: Config, ref: dict[str, list[float]]):
        self.cfg, self.slots = cfg, array.slots(cfg)
        self.ref = [ref[_key(cfg, s.unit)] for s in self.slots]
        self.at = {s.address: s.index for s in self.slots}
        self.row_bits = (cfg.array.rows - 1).bit_length()

    def readings(self) -> list[Reading]:
        return [(s.index, on) for s in self.slots for on in ((True, False) if s.unit.has_gate else (True,))]

    def current(self, reading: Reading, fault: Fault | None = None) -> float:
        i, on = reading
        s = self.slots[i]
        a, f = s.address, fault or Fault("", "")
        if f.kind == "addr":
            a = a & ~(1 << f.where) | f.value << f.where
        if f.kind == "bridge":
            x, y = a >> f.where & 1, a >> f.where + 1 & 1
            z = x | y if f.value else x & y
            a = a & ~(3 << f.where) | z << f.where | z << f.where + 1
        r, c = a & (1 << self.row_bits) - 1, a >> self.row_bits
        rows = {r} if r < self.cfg.array.rows else set()
        cols = {c} if c < self.cfg.array.cols else set()
        for kind, lines in (("row", rows), ("col", cols)):
            if f.kind == kind:
                lines.discard(f.where)
                if f.value:
                    lines.add(f.where)
        if f.kind == "bus":
            if f.where == 0 or f.where == 2 + MODES.index(s.unit.source):
                return 0.0
            on = on and f.where != 1
        k = 2 * MODES.index(s.unit.source) + (0 if on else 1)
        return min(LIMIT, sum(self.ref[q * self.cfg.array.rows + p][k] for q in cols for p in rows))

    def table(self, fault: Fault | None = None) -> dict[Reading, float]:
        return {q: self.current(q, fault) for q in self.readings()}


def differs(measured: float, expected: float) -> bool:
    a, b = max(abs(measured), FLOOR), max(abs(expected), FLOOR)
    return max(a, b) / min(a, b) > FACTOR


@dataclass
class Plan:
    model: Model
    expected: dict[Reading, float]
    shows: dict[Fault, frozenset]      # readings that go wrong for each fault
    missed: list[Fault]                # faults no reading shows
    twins: list[tuple[Fault, Fault]]   # faults that look the same in every reading
    quick: list[Reading]               # short list: shows every fault at least twice
    locate: list[Reading]              # quick plus what tells the faults apart


def plan(cfg: Config, ref: dict[str, list[float]]) -> Plan:
    m = Model(cfg, ref)
    good, every = m.table(), faults(cfg)
    tables = {f: m.table(f) for f in every}
    shows = {f: frozenset(q for q in good if differs(t[q], good[q])) for f, t in tables.items()}
    missed = [f for f in every if not shows[f]]

    def cover(need: dict, chosen: list[Reading], times: int) -> list[Reading]:
        """Greedy: always the reading that helps most of the open needs."""
        left = {k: min(times, len(v)) - len(v & set(chosen)) for k, v in need.items()}
        while any(n > 0 for n in left.values()):
            gain: dict[Reading, int] = {}
            for k, v in need.items():
                if left[k] > 0:
                    for q in v:
                        if q not in chosen:
                            gain[q] = gain.get(q, 0) + 1
            best = max(sorted(gain), key=gain.get)
            chosen = chosen + [best]
            for k, v in need.items():
                left[k] -= best in v
        return chosen
    quick = cover(shows, [], 2)
    pairs, twins = {}, []
    seen = [f for f in every if shows[f]]
    for i, f in enumerate(seen):
        for g in seen[:i]:
            apart = frozenset(q for q in good if differs(tables[f][q], tables[g][q]))
            if apart:
                pairs[f, g] = apart
            else:
                twins.append((g, f))
    return Plan(m, good, shows, missed, twins, quick, cover(pairs, quick, 1))


def diagnose(p: Plan, measured: dict[Reading, float]) -> tuple[list[Reading], list[tuple[Fault, float]]]:
    """Readings that are wrong, and the faults that explain all readings best, each with
    the share of readings it gets right. Few wrong readings without a fitting fault point to
    the devices or switches of those slots themselves."""
    wrong = [q for q, i in measured.items() if differs(i, p.expected[q])]
    if not wrong:
        return [], []
    score = []
    for f in p.shows:
        hit = sum(not differs(i, p.model.current(q, f)) for q, i in measured.items())
        score.append((f, hit / len(measured)))
    base = 1 - len(wrong) / len(measured)
    best = max(x for _, x in score)
    return wrong, [(f, x) for f, x in score if x == best and x > base]


def write(p: Plan, path: Path) -> None:
    """The measurement list: quick readings first, then those that locate a fault, then the rest."""
    cfg, order = p.model.cfg, list(p.locate)
    order += [q for q in p.expected if q not in set(order)]
    n = array.address_bits(cfg)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["step", "group", "slot", "address_bits", "unit", "df_V", "g_V", "sfn_V", "sfp_V",
                    "limit_A", "expected_A", "low_A", "high_A"])
        for k, (i, on) in enumerate(order):
            s, b = p.model.slots[i], bias(cfg, p.model.slots[i].unit.source, on)
            e = p.expected[i, on]
            low = e / FACTOR if e > FLOOR * FACTOR else 0
            w.writerow([k + 1, "quick" if k < len(p.quick) else "locate" if k < len(p.locate) else "rest", i,
                        format(s.address, f"0{n}b"), s.label, b["df"], b["g"], b["sfn"], b["sfp"], LIMIT,
                        f"{e:.4g}", f"{low:.3g}", f"{min(LIMIT, max(e, FLOOR) * FACTOR):.3g}"])


def summary(p: Plan) -> list[str]:
    least = min((len(v) for f, v in p.shows.items() if v), default=0)
    lines = [f"{len(p.shows)} single faults: {len(p.shows) - len(p.missed)} change at least one reading "
             f"(at least {least} each), {len(p.missed)} stay hidden",
             f"quick check: {len(p.quick)} readings; to name the fault: {len(p.locate)} readings; "
             f"complete: {len(p.expected)} readings"]
    lines += [f"hidden: {f.name}" for f in p.missed]
    return lines + [f"cannot be told apart: {a.name} / {b.name}" for a, b in p.twins]
